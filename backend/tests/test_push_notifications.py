"""Mobile push: the dispatcher's push leg, the adapter family, and the FCM wire
shape (#797 A5, decisions §700).

The dispatch tests drive ``notify_event`` against stand-in recipients and run
its post-commit jobs by hand, like the payment-run locale test in
``test_notification_dispatch.py``; the FCM tests answer Google's token and send
endpoints with an ``httpx.MockTransport``, so nothing leaves the machine.
"""

from __future__ import annotations

import json
import logging
import uuid
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import httpx
import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from sqlalchemy import select

from app.config import settings
from app.models.notification import EVENT_INVOICE_APPROVED
from app.services import notification_dispatch as nd
from app.services.branding import get_brand_context
from app.services.device_session_policy import device_session_policy
from app.services.notification_templates import InvoiceContext
from app.services.post_commit import _JOBS_KEY
from app.services.push_adapters import PushMessage, get_push_adapter, mock_adapter
from app.services.push_adapters import fcm_adapter as fcm

FID = "fid-test-device-0001"
ORG_ID = uuid.uuid4()


@pytest.fixture(autouse=True)
def _clean(monkeypatch):
    mock_adapter.SENT.clear()
    fcm._TOKEN_CACHE.clear()
    monkeypatch.setattr(fcm, "_warned_unconfigured", False)
    monkeypatch.setattr(settings, "notifications_enabled", True)
    yield
    mock_adapter.SENT.clear()


def _user(*, prefs=None, tokens=None, locale=None, email="u@x.test"):
    uid = uuid.uuid4()
    # The preferences and the devices are the MEMBERSHIP's in the workspace
    # the event happened in (#614 Phase 5), which is how recipients arrive.
    return SimpleNamespace(
        id=uid,
        email=email,
        is_active=True,
        locale=locale,
        membership=SimpleNamespace(
            id=uuid.uuid4(), notification_prefs=prefs, device_tokens=tokens or {}
        ),
    )


_PLATFORM = object()


async def _notify(
    monkeypatch, recipients, *, sent_emails=None, session_state="live", device_policy=_PLATFORM
):
    monkeypatch.setattr(nd, "_load_recipients", AsyncMock(return_value=recipients))
    if session_state is not None:
        # The registering session's state (decisions §807); the real check is
        # driven by the tests at the end of this section.
        monkeypatch.setattr(nd, "_push_session_state", AsyncMock(return_value=session_state))
    # The workspace's device-session policy (decisions §818): the platform's
    # unless the test names one (None: it could not be read).
    monkeypatch.setattr(
        nd,
        "_resolve_device_policy",
        AsyncMock(
            return_value=device_session_policy({}) if device_policy is _PLATFORM else device_policy
        ),
    )
    monkeypatch.setattr(nd, "_resolve_org_link_context", AsyncMock(return_value=("acme", {})))
    monkeypatch.setattr(nd, "_resolve_org_brand", AsyncMock(return_value=get_brand_context(None)))
    monkeypatch.setattr(nd, "_send_chat_best_effort", AsyncMock())

    async def _send(to, *_a, **_kw):
        if sent_emails is not None:
            sent_emails.append(to)

    monkeypatch.setattr(nd, "_send_email_best_effort", _send)
    invoice_id = uuid.uuid4()
    session = MagicMock()
    session.info = {}
    await nd.notify_event(
        session,
        correlation_id=uuid.uuid4(),
        organization_id=ORG_ID,
        event_type=EVENT_INVOICE_APPROVED,
        entity_id=invoice_id,
        recipient_user_ids=list(recipients),
        invoice_ctx=InvoiceContext(
            invoice_number="INV-77",
            vendor_name="Globex Corp",
            amount=Decimal("120.00"),
            currency="USD",
        ),
    )
    for _name, factory, _savepoint in session.info.get(_JOBS_KEY, []):
        await factory()
    return invoice_id


async def test_a_registered_phone_gets_the_in_app_notice_as_a_push(monkeypatch):
    """Each registered device gets one push: the bell's title, no body, and
    the invoice id the app's tap handler opens, and the workspace's id it
    compares with its session's (decisions §1029). Nothing else rides along."""
    u = _user(
        tokens={
            "ios": {"token": FID, "updated_at": "2026-12-01T00:00:00+00:00"},
            "android": {"token": "fid-android", "updated_at": "2026-12-01T00:00:00+00:00"},
        }
    )
    invoice_id = await _notify(monkeypatch, {u.id: u})

    assert {(m.platform, m.device_token) for m in mock_adapter.SENT} == {
        ("ios", FID),
        ("android", "fid-android"),
    }
    msg = mock_adapter.SENT[0]
    assert msg.event_type == EVENT_INVOICE_APPROVED
    assert "INV-77" in msg.title
    assert msg.data == {
        "event_type": EVENT_INVOICE_APPROVED,
        "entity_type": "invoice",
        "workspace_id": str(ORG_ID),
        "entity_id": str(invoice_id),
        "invoice_id": str(invoice_id),
    }


def test_a_push_about_no_one_record_still_names_its_workspace():
    """Workflows and Cash flow open without a record id, so nothing but the
    workspace's id could tell the app the notice is another workspace's."""
    assert nd.push_data(ORG_ID, "workflow_definition", None, "approvals_handed_over") == {
        "event_type": "approvals_handed_over",
        "entity_type": "workflow_definition",
        "workspace_id": str(ORG_ID),
    }


async def test_push_follows_the_in_app_preference_not_the_email_one(monkeypatch):
    in_app_off = _user(
        prefs={EVENT_INVOICE_APPROVED: {"in_app": False}},
        tokens={"ios": {"token": "fid-a"}},
    )
    email_off = _user(
        prefs={EVENT_INVOICE_APPROVED: {"email": False}},
        tokens={"ios": {"token": "fid-b"}},
    )
    emails: list[str] = []
    await _notify(
        monkeypatch, {in_app_off.id: in_app_off, email_off.id: email_off}, sent_emails=emails
    )

    assert [m.device_token for m in mock_adapter.SENT] == ["fid-b"]
    assert emails == [in_app_off.email]


async def test_no_registered_phone_means_no_push(monkeypatch):
    u = _user(tokens={"ios": {"updated_at": "x"}})  # a registration with no token
    nobody = _user()  # no phone at all
    await _notify(monkeypatch, {u.id: u, nobody.id: nobody})
    assert list(mock_adapter.SENT) == []


async def test_the_push_title_is_in_the_recipients_language(monkeypatch):
    u = _user(locale="de", tokens={"android": {"token": FID}})
    await _notify(monkeypatch, {u.id: u})
    from app.services.notification_templates import render

    ctx = InvoiceContext(
        invoice_number="INV-77", vendor_name="Globex Corp", amount=Decimal("120.00"), currency="USD"
    )
    assert mock_adapter.SENT[0].title == render(EVENT_INVOICE_APPROVED, ctx, locale="de").title


async def test_a_stale_device_is_dropped_and_a_failing_adapter_is_swallowed(monkeypatch, caplog):
    from app.services.push_adapters.base import PushResult

    dropped = AsyncMock()
    monkeypatch.setattr(nd, "drop_stale_device_token", dropped)

    class _Stale:
        async def send(self, message):
            return PushResult(delivered=False, stale=True)

    monkeypatch.setattr("app.services.push_adapters.get_push_adapter", lambda: _Stale())
    u = _user(tokens={"ios": {"token": FID}})
    await _notify(monkeypatch, {u.id: u})
    # From the membership the push was sent for, not the account.
    dropped.assert_awaited_once_with(u.membership.id, "ios", FID)

    class _Boom:
        async def send(self, message):
            raise httpx.ConnectError(f"refused for {message.device_token}")

    monkeypatch.setattr("app.services.push_adapters.get_push_adapter", lambda: _Boom())
    caplog.set_level(logging.WARNING)
    await _notify(monkeypatch, {u.id: u})
    assert "push send failed" in caplog.text
    assert FID not in caplog.text


async def test_drop_stale_device_token_only_removes_the_id_it_was_told_about(realdb, monkeypatch):
    """Compare-and-swap: a phone that re-registered a new id keeps it."""
    from app.models.membership import Membership

    ctrl_mk = realdb.control_sessionmaker()
    monkeypatch.setattr("app.database.control_session_factory", ctrl_mk)
    uid = realdb.info("a").users["ap_manager"]
    own = select(Membership).where(
        Membership.user_id == uid, Membership.organization_id == realdb.info("a").org_id
    )
    async with ctrl_mk() as s:
        m = (await s.execute(own)).scalar_one()
        m.device_tokens = {"ios": {"token": "fid-new"}, "android": {"token": "fid-old"}}
        mid = m.id
        await s.commit()

    await nd.drop_stale_device_token(mid, "ios", "fid-old")  # ios moved on: kept
    await nd.drop_stale_device_token(mid, "android", "fid-old")  # still stale: dropped

    async with ctrl_mk() as s:
        m = (await s.execute(own)).scalar_one()
        assert m.device_tokens == {"ios": {"token": "fid-new"}}
        m.device_tokens = {}
        await s.commit()


# ── The registering session (decisions §807) ────────────────────────────────


async def test_a_phone_whose_session_ended_is_dropped_not_sent_to(monkeypatch):
    dropped = AsyncMock()
    monkeypatch.setattr(nd, "drop_ended_session_device", dropped)
    u = _user(tokens={"ios": {"token": FID, "jti": "jti-gone"}})
    await _notify(monkeypatch, {u.id: u}, session_state="ended")
    assert list(mock_adapter.SENT) == []
    dropped.assert_awaited_once_with(u.membership.id, "ios", FID, "jti-gone")


async def test_an_unreadable_session_store_sends_nothing_and_drops_nothing(monkeypatch):
    dropped = AsyncMock()
    monkeypatch.setattr(nd, "drop_ended_session_device", dropped)
    u = _user(tokens={"ios": {"token": FID, "jti": "jti-x"}})
    await _notify(monkeypatch, {u.id: u}, session_state="unknown")
    assert list(mock_adapter.SENT) == []
    dropped.assert_not_awaited()


async def test_an_unreadable_device_policy_sends_nothing_and_drops_nothing(monkeypatch):
    """The workspace's device-session policy could not be read (decisions
    §818): no push past a policy that may have ended the session, and no
    registration lost to a transient error."""
    dropped = AsyncMock()
    monkeypatch.setattr(nd, "drop_ended_session_device", dropped)
    u = _user(tokens={"ios": {"token": FID, "jti": "jti-x"}})
    await _notify(monkeypatch, {u.id: u}, device_policy=None)
    assert list(mock_adapter.SENT) == []
    dropped.assert_not_awaited()


async def test_the_session_check_reads_the_recipient_and_the_stamped_jti(monkeypatch):
    """The real `_push_session_state`: asked about THIS recipient's account
    and the JTI on the entry; an entry with no JTI (registered before §807)
    is ended without asking; a store error is unknown."""
    from app.services import session_management

    asked: list[tuple] = []

    async def _live(user_id, jti, _device_policy=None):
        asked.append((user_id, jti))
        return jti == "jti-live"

    monkeypatch.setattr(session_management, "session_is_live", _live)
    uid = uuid.uuid4()
    assert await nd._push_session_state(uid, "jti-live") == "live"
    assert await nd._push_session_state(uid, "jti-dead") == "ended"
    assert await nd._push_session_state(uid, None) == "ended"
    assert asked == [(uid, "jti-live"), (uid, "jti-dead")]

    async def _boom(user_id, jti, _device_policy=None):
        raise ConnectionError("redis down")

    monkeypatch.setattr(session_management, "session_is_live", _boom)
    assert await nd._push_session_state(uid, "jti-live") == "unknown"


async def test_a_legacy_entry_without_a_session_is_dropped_at_dispatch(monkeypatch):
    dropped = AsyncMock()
    monkeypatch.setattr(nd, "drop_ended_session_device", dropped)
    u = _user(tokens={"android": {"token": FID}})
    await _notify(monkeypatch, {u.id: u}, session_state=None)
    assert list(mock_adapter.SENT) == []
    dropped.assert_awaited_once_with(u.membership.id, "android", FID, None)


async def test_dropping_an_ended_sessions_device_is_compare_and_swap(realdb, monkeypatch):
    """Only the entry still holding that id AND that session goes: a phone
    that registered again since (new session or new id) keeps it."""
    from app.models.membership import Membership

    ctrl_mk = realdb.control_sessionmaker()
    monkeypatch.setattr("app.database.control_session_factory", ctrl_mk)
    uid = realdb.info("a").users["ap_manager"]
    own = select(Membership).where(
        Membership.user_id == uid, Membership.organization_id == realdb.info("a").org_id
    )
    async with ctrl_mk() as s:
        m = (await s.execute(own)).scalar_one()
        m.device_tokens = {
            "ios": {"token": "fid-1", "jti": "jti-new"},
            "android": {"token": "fid-2", "jti": "jti-old"},
        }
        mid = m.id
        await s.commit()

    await nd.drop_ended_session_device(mid, "ios", "fid-1", "jti-old")  # re-registered: kept
    await nd.drop_ended_session_device(mid, "android", "fid-x", "jti-old")  # new id: kept
    async with ctrl_mk() as s:
        assert set((await s.execute(own)).scalar_one().device_tokens) == {"ios", "android"}

    await nd.drop_ended_session_device(mid, "android", "fid-2", "jti-old")
    async with ctrl_mk() as s:
        m = (await s.execute(own)).scalar_one()
        assert m.device_tokens == {"ios": {"token": "fid-1", "jti": "jti-new"}}
        m.device_tokens = {}
        await s.commit()


# ── Adapter selection ────────────────────────────────────────────────────────


def test_mock_is_the_default_and_an_unknown_name_fails_closed(monkeypatch):
    assert type(settings).model_fields["push_provider"].default == "mock"
    monkeypatch.setattr(settings, "push_provider", "")
    assert get_push_adapter().provider_name == "mock"
    monkeypatch.setattr(settings, "push_provider", "no-such-provider")
    with pytest.raises(ValueError):
        get_push_adapter()
    monkeypatch.setattr(settings, "push_provider", "FCM")
    assert get_push_adapter().provider_name == "fcm"


# ── FCM HTTP v1 ──────────────────────────────────────────────────────────────


def _service_account(tmp_path) -> str:
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    pem = key.private_bytes(
        serialization.Encoding.PEM,
        serialization.PrivateFormat.PKCS8,
        serialization.NoEncryption(),
    ).decode()
    path = tmp_path / "sa.json"
    path.write_text(
        json.dumps(
            {
                "type": "service_account",
                "project_id": "feoh-test",
                "private_key_id": "kid-1",
                "private_key": pem,
                "client_email": "push@feoh-test.iam.gserviceaccount.com",
                "token_uri": "https://oauth2.googleapis.com/token",
            }
        )
    )
    return str(path)


def _route(monkeypatch, handler):
    real = httpx.AsyncClient

    def _client(**kwargs):
        kwargs.pop("transport", None)
        return real(transport=httpx.MockTransport(handler), **kwargs)

    monkeypatch.setattr(fcm.httpx, "AsyncClient", _client)


def _msg() -> PushMessage:
    return PushMessage(
        device_token=FID,
        platform="android",
        event_type=EVENT_INVOICE_APPROVED,
        title="Invoice INV-77 was approved",
        data={"invoice_id": "abc"},
    )


async def test_fcm_unconfigured_sends_nothing(monkeypatch, caplog):
    def _no_network(request):  # pragma: no cover — the point is it is never called
        raise AssertionError("FCM must not be called without credentials")

    _route(monkeypatch, _no_network)
    caplog.set_level(logging.WARNING)
    adapter = fcm.FcmPushAdapter({"fcm_project_id": "", "fcm_credentials_file": ""})
    assert (await adapter.send(_msg())).delivered is False
    adapter = fcm.FcmPushAdapter({"fcm_credentials_file": "/nonexistent/sa.json"})
    assert (await adapter.send(_msg())).delivered is False
    assert "no push is sent" in caplog.text


async def test_fcm_mints_a_token_and_targets_the_fid(monkeypatch, tmp_path):
    calls: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        if request.url.host == "oauth2.googleapis.com":
            return httpx.Response(200, json={"access_token": "at-1", "expires_in": 3600})
        return httpx.Response(200, json={"name": "projects/feoh-test/messages/1"})

    _route(monkeypatch, handler)
    adapter = fcm.FcmPushAdapter({"fcm_credentials_file": _service_account(tmp_path)})
    assert (await adapter.send(_msg())).delivered is True
    assert (await adapter.send(_msg())).delivered is True

    token_calls = [c for c in calls if c.url.host == "oauth2.googleapis.com"]
    sends = [c for c in calls if c.url.host == "fcm.googleapis.com"]
    assert len(token_calls) == 1, "the access token is cached between sends"
    form = dict(x.split("=", 1) for x in token_calls[0].content.decode().split("&"))
    assert form["grant_type"] == "urn%3Aietf%3Aparams%3Aoauth%3Agrant-type%3Ajwt-bearer"
    assert len(sends) == 2
    assert str(sends[0].url) == "https://fcm.googleapis.com/v1/projects/feoh-test/messages:send"
    assert sends[0].headers["Authorization"] == "Bearer at-1"
    body = json.loads(sends[0].content)
    assert body == {
        "message": {
            "fid": FID,
            "notification": {"title": "Invoice INV-77 was approved"},
            "data": {"invoice_id": "abc"},
        }
    }


async def test_fcm_reports_an_unregistered_device_as_stale(monkeypatch, tmp_path, caplog):
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.host == "oauth2.googleapis.com":
            return httpx.Response(200, json={"access_token": "at-1", "expires_in": 3600})
        return httpx.Response(
            404,
            json={
                "error": {
                    "code": 404,
                    "status": "NOT_FOUND",
                    "details": [
                        {
                            "@type": "type.googleapis.com/google.firebase.fcm.v1.FcmError",
                            "errorCode": "UNREGISTERED",
                        }
                    ],
                }
            },
        )

    _route(monkeypatch, handler)
    caplog.set_level(logging.WARNING)
    adapter = fcm.FcmPushAdapter({"fcm_credentials_file": _service_account(tmp_path)})
    result = await adapter.send(_msg())
    assert result.delivered is False and result.stale is True
    assert FID not in caplog.text and "at-1" not in caplog.text


async def test_fcm_token_refusal_and_server_errors_are_not_stale(monkeypatch, tmp_path):
    def refuse_token(request: httpx.Request) -> httpx.Response:
        return httpx.Response(400, json={"error": "invalid_grant"})

    _route(monkeypatch, refuse_token)
    adapter = fcm.FcmPushAdapter({"fcm_credentials_file": _service_account(tmp_path)})
    assert await adapter.send(_msg()) == fcm.PushResult(delivered=False, stale=False)

    def unavailable(request: httpx.Request) -> httpx.Response:
        if request.url.host == "oauth2.googleapis.com":
            return httpx.Response(200, json={"access_token": "at-2", "expires_in": 3600})
        return httpx.Response(503, json={"error": {"status": "UNAVAILABLE"}})

    _route(monkeypatch, unavailable)
    assert await adapter.send(_msg()) == fcm.PushResult(delivered=False, stale=False)


async def test_fcm_a_bare_not_found_is_not_stale(monkeypatch, tmp_path):
    """A wrong project id answers 404 NOT_FOUND with no FcmError detail. That
    says nothing about the device, so it must not delete the stored id."""

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.host == "oauth2.googleapis.com":
            return httpx.Response(200, json={"access_token": "at-1", "expires_in": 3600})
        return httpx.Response(404, json={"error": {"code": 404, "status": "NOT_FOUND"}})

    _route(monkeypatch, handler)
    adapter = fcm.FcmPushAdapter({"fcm_credentials_file": _service_account(tmp_path)})
    assert await adapter.send(_msg()) == fcm.PushResult(delivered=False, stale=False)


async def test_fcm_a_401_drops_the_cached_token(monkeypatch, tmp_path):
    minted: list[str] = []
    answers = iter([401, 200])

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.host == "oauth2.googleapis.com":
            minted.append("x")
            return httpx.Response(
                200, json={"access_token": f"at-{len(minted)}", "expires_in": 3600}
            )
        return httpx.Response(next(answers), json={})

    _route(monkeypatch, handler)
    adapter = fcm.FcmPushAdapter({"fcm_credentials_file": _service_account(tmp_path)})
    assert (await adapter.send(_msg())).delivered is False
    assert (await adapter.send(_msg())).delivered is True
    assert len(minted) == 2, "the refused token is not reused"

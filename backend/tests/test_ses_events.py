# ruff: noqa: F811 -- shared fixtures imported from the extension tests
"""An extension email that did not reach the person is no longer shown as sent
(``docs/decisions.md`` §880).

SES bounce and complaint events arrive from EventBridge at
``POST /api/email-events/ses``. Pinned: nothing is read without the key, and no
key is off; a permanent bounce or a complaint clears the stamp of exactly the
extension that message told, with one audit row; a transient bounce, an older
email, another message or another workspace clears nothing; a bounce that
arrives before its message id is stored, or that we failed to apply, is asked
for again; and no address reaches a log or the trail.
"""

from __future__ import annotations

import json
import logging
import uuid
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import update

from app.api import email_events
from app.config import Settings, settings
from app.models.data_subject_request import DataSubjectRequest
from app.services import email_delivery_events
from app.services.email_adapters.base import EmailMessage
from app.services.email_adapters.ses_adapter import SesAdapter
from app.services.email_delivery_events import (
    RECORDING_WINDOW,
    erasure_extension_tags,
    parse_ses_event,
)
from app.services.erasure_deferral_notices import answer_due
from tests.test_erasure_extension import (  # noqa: F401
    _ceiling,
    _extend,
    _shown,
    pat,
    session_redis,
)
from tests.test_erasure_extension_email import (  # noqa: F401
    _asked_and_noticed,
    _Outbox,
    outbox,
)
from tests.test_erasure_open_records import _audit, _deferrals

KEY = "k" * 40
URL = "/api/email-events/ses"
UNDELIVERED = "privacy.erasure.extension_email_undelivered"


@pytest.fixture
def ses(outbox, monkeypatch):
    """The outbox answering with an SES-shaped message id per message."""
    outbox.ids = []

    async def send(message):
        await _Outbox.send(outbox, message)
        outbox.ids.append(f"0100-{uuid.uuid4()}-000000")
        return outbox.ids[-1]

    monkeypatch.setattr(outbox, "send", send)
    monkeypatch.setattr(settings, "ses_events_secret", KEY)
    return outbox


def _event(message_id, tags, *, kind="Bounce", bounce="Permanent", to="pat@example.com", **over):
    """An EventBridge event as SES publishes it, whole (no input transformer)."""
    detail = {
        "eventType": kind,
        "mail": {
            "messageId": message_id,
            "destination": [to],
            "commonHeaders": {"to": [to], "subject": "Your request"},
            "tags": {"ses:configuration-set": ["feoh"], **{k: [v] for k, v in tags.items()}},
        },
    }
    if kind == "Bounce":
        detail["bounce"] = {
            "bounceType": bounce,
            "bounceSubType": "General",
            "bouncedRecipients": [{"emailAddress": to, "diagnosticCode": f"550 {to}"}],
        }
    elif kind == "Complaint":
        detail["complaint"] = {"complainedRecipients": [{"emailAddress": to}]}
    return {
        "version": "0",
        "id": str(uuid.uuid4()),
        "detail-type": "Email Bounced",
        "source": "aws.ses",
        "detail": detail,
        **over,
    }


async def _post(realdb, event, *, key=KEY):
    c = realdb.client(key="a", role=None)
    c.headers.pop("X-Tenant-Slug", None)
    body = event if isinstance(event, bytes) else json.dumps(event).encode()
    async with c:
        return await c.post(
            URL, content=body, headers={email_events.KEY_HEADER: key} if key is not None else {}
        )


async def _extended(realdb, person, ses):
    """P asked, an admin extended, SES took the email: (row, message)."""
    _token, asked = await _asked_and_noticed(realdb, person, ses)
    ses.ids.clear()
    r = await _extend(realdb, asked.id, answer_due(asked.created_at) + timedelta(days=10))
    assert r.json()["extension_emailed_at"], r.text
    (row,) = await _deferrals(realdb, person["user_id"])
    assert row.extension_email_message_id == ses.ids[-1]
    return row, ses.sent[-1]


async def _set_row(realdb, row_id, **values) -> None:
    async with realdb.sessionmaker("a")() as s:
        await s.execute(
            update(DataSubjectRequest).where(DataSubjectRequest.id == row_id).values(**values)
        )
        await s.commit()


# ---------------------------------------------------------------------------
# What a report does
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
@pytest.mark.parametrize("kind", ["Bounce", "Complaint"])
async def test_an_email_that_did_not_reach_the_person_is_no_longer_shown_as_sent(
    realdb, pat, session_redis, ses, caplog, kind
):
    row, message = await _extended(realdb, pat, ses)
    caplog.set_level(logging.DEBUG)

    r = await _post(realdb, _event(ses.ids[-1], message.event_tags, kind=kind, to=pat["email"]))

    assert (r.status_code, r.content) == (204, b"")
    shown = await _shown(realdb, row.id)
    assert shown["extension_emailed_at"] is None
    # The extension itself stands.
    assert shown["extended_due"] == row.extended_due.isoformat()
    (audit,) = await _audit(realdb, UNDELIVERED, entity_id=row.id)
    assert audit.actor_id is None
    assert audit.details["reason"] == kind.lower()
    assert audit.details["due"] == row.extended_due.isoformat()
    assert "@" not in str(audit.details)
    assert pat["email"] not in caplog.text


@pytest.mark.asyncio
async def test_only_what_the_input_transformer_keeps_is_needed(realdb, pat, session_redis, ses):
    """The owner's template drops the address and the subject in AWS."""
    row, message = await _extended(realdb, pat, ses)
    full = _event(ses.ids[-1], message.event_tags)
    kept = {
        "id": full["id"],
        "detail": {
            "eventType": "Bounce",
            "bounce": {"bounceType": "Permanent"},
            "mail": {
                "messageId": full["detail"]["mail"]["messageId"],
                "tags": full["detail"]["mail"]["tags"],
            },
        },
    }
    assert (await _post(realdb, kept)).status_code == 204
    assert (await _shown(realdb, row.id))["extension_emailed_at"] is None


@pytest.mark.asyncio
async def test_a_replayed_event_clears_and_audits_once(realdb, pat, session_redis, ses):
    row, message = await _extended(realdb, pat, ses)
    event = _event(ses.ids[-1], message.event_tags)
    assert (await _post(realdb, event)).status_code == 204
    assert (await _post(realdb, event)).status_code == 204
    # A complaint about the same message, and a claim that expired, find
    # nothing left to clear.
    again = _event(ses.ids[-1], message.event_tags, kind="Complaint")
    assert (await _post(realdb, again)).status_code == 204
    assert len(await _audit(realdb, UNDELIVERED, entity_id=row.id)) == 1


@pytest.mark.asyncio
async def test_what_does_not_mean_untold_changes_nothing(realdb, pat, session_redis, ses):
    row, message = await _extended(realdb, pat, ses)
    mid, tags = ses.ids[-1], message.event_tags
    other_org = {**tags, "feohledger_org": str(realdb.info("b").org_id)}
    harmless = {
        "transient bounce": _event(mid, tags, bounce="Transient"),
        "undetermined bounce": _event(mid, tags, bounce="Undetermined"),
        "delivery": _event(mid, tags, kind="Delivery"),
        "delay": _event(mid, tags, kind="DeliveryDelay"),
        "another message": _event(f"0100-{uuid.uuid4()}-000000", tags),
        "another request": _event(mid, {**tags, "feohledger_request": str(uuid.uuid4())}),
        "another workspace": _event(mid, other_org),
        "no such workspace": _event(mid, {**tags, "feohledger_org": str(uuid.uuid4())}),
        "another extension": _event(mid, {**tags, "feohledger_extended_at": "1"}),
        "another kind of email": _event(mid, {**tags, "feohledger_kind": "welcome"}),
        "no tags": _event(mid, {}),
        "no event id": _event(mid, tags, id=""),
        "not JSON": b"{",
        "not an event": b"[1]",
        "nested past the parser": b"[" * 100_000,
    }
    for label, event in harmless.items():
        r = await _post(realdb, event)
        assert (r.status_code, r.content) == (204, b""), label
        assert (await _shown(realdb, row.id))["extension_emailed_at"], label
    assert await _audit(realdb, UNDELIVERED, entity_id=row.id) == []


@pytest.mark.asyncio
async def test_an_older_email_s_bounce_never_clears_a_newer_extension(
    realdb, pat, session_redis, ses
):
    row, first = await _extended(realdb, pat, ses)
    older = ses.ids[-1]
    r = await _extend(realdb, row.id, _ceiling(row.created_at), reason="Still no answer yet.")
    assert r.json()["extension_emailed_at"]
    newer = ses.sent[-1]

    assert (await _post(realdb, _event(older, first.event_tags))).status_code == 204
    assert (await _shown(realdb, row.id))["extension_emailed_at"]

    assert (await _post(realdb, _event(ses.ids[-1], newer.event_tags))).status_code == 204
    assert (await _shown(realdb, row.id))["extension_emailed_at"] is None


@pytest.mark.asyncio
async def test_a_further_extension_whose_email_fails_forgets_the_older_message(
    realdb, pat, session_redis, ses
):
    row, _first = await _extended(realdb, pat, ses)

    async def _fail():
        raise RuntimeError("down")

    ses.before = _fail
    await _extend(realdb, row.id, _ceiling(row.created_at), reason="Still no answer yet.")
    (stored,) = await _deferrals(realdb, pat["user_id"])
    assert (stored.extension_emailed_at, stored.extension_email_message_id) == (None, None)


# ---------------------------------------------------------------------------
# Asked for again
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_a_bounce_that_beats_its_message_id_is_asked_for_again(
    realdb, pat, session_redis, ses
):
    """The event arrives while the send is still being recorded."""
    row, message = await _extended(realdb, pat, ses)
    mid, stamped = ses.ids[-1], row.extension_emailed_at
    await _set_row(realdb, row.id, extension_emailed_at=None, extension_email_message_id=None)
    event = _event(mid, message.event_tags)

    early = await _post(realdb, event)
    assert (early.status_code, early.content) == (503, b"")
    assert early.headers["Retry-After"] == "60"

    await _set_row(realdb, row.id, extension_emailed_at=stamped, extension_email_message_id=mid)
    assert (await _post(realdb, event)).status_code == 204
    assert (await _shown(realdb, row.id))["extension_emailed_at"] is None
    assert len(await _audit(realdb, UNDELIVERED, entity_id=row.id)) == 1


@pytest.mark.asyncio
async def test_a_message_id_that_never_came_is_not_waited_for_for_ever(
    realdb, pat, session_redis, ses
):
    """The send timed out on our side, so the page already says "not sent"."""
    row, message = await _extended(realdb, pat, ses)
    long_ago = datetime.now(UTC) - RECORDING_WINDOW - timedelta(minutes=1)
    await _set_row(
        realdb,
        row.id,
        extended_at=long_ago,
        extension_emailed_at=None,
        extension_email_message_id=None,
    )
    a = realdb.info("a")
    tags = erasure_extension_tags(organization_id=a.org_id, request_id=row.id, extended_at=long_ago)
    assert (await _post(realdb, _event(ses.ids[-1], tags))).status_code == 204


@pytest.mark.asyncio
@pytest.mark.parametrize("how", ["raises", "hangs"])
async def test_a_failure_to_apply_asks_for_a_redelivery_that_then_works(
    realdb, pat, session_redis, ses, monkeypatch, caplog, how
):
    import asyncio

    row, message = await _extended(realdb, pat, ses)
    event = _event(ses.ids[-1], message.event_tags, to=pat["email"])

    async def _broken(*_a, **_kw):
        if how == "hangs":
            await asyncio.Event().wait()
        raise RuntimeError(f"down for {pat['email']}")

    with monkeypatch.context() as m:
        # After the stamp is cleared and before the commit: neither may stay.
        m.setattr("app.services.audit_dispatch.dispatch_audit", _broken)
        m.setattr(email_events, "_APPLY_TIMEOUT_SECONDS", 1)
        r = await _post(realdb, event)
    assert (r.status_code, r.content) == (503, b"")
    assert (await _shown(realdb, row.id))["extension_emailed_at"]
    assert pat["email"] not in caplog.text

    assert (await _post(realdb, event)).status_code == 204
    assert (await _shown(realdb, row.id))["extension_emailed_at"] is None
    assert len(await _audit(realdb, UNDELIVERED, entity_id=row.id)) == 1


# ---------------------------------------------------------------------------
# Who may tell us
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_without_the_key_nothing_is_read_and_no_key_is_off(
    realdb, pat, session_redis, ses, monkeypatch
):
    row, message = await _extended(realdb, pat, ses)
    event = _event(ses.ids[-1], message.event_tags)

    def _never(_body):
        raise AssertionError("parsed an unauthenticated body")

    with monkeypatch.context() as m:
        m.setattr(email_events, "parse_ses_event", _never)
        for key in (None, "", "wrong", KEY + "k", KEY[:-1], "ключ".encode()):
            r = await _post(realdb, event, key=key)
            assert (r.status_code, r.content) == (204, b""), key
        # Off: not even an empty key opens it.
        m.setattr(settings, "ses_events_secret", "")
        for key in (None, "", KEY):
            assert (await _post(realdb, event, key=key)).status_code == 204
    assert (await _shown(realdb, row.id))["extension_emailed_at"]


@pytest.mark.asyncio
@pytest.mark.parametrize(("key", "pulled"), [(None, 0), (KEY, 3)], ids=["no-key", "key"])
async def test_a_body_is_read_only_with_the_key_and_only_to_the_cap(monkeypatch, key, pulled):
    import httpx

    from app.main import app
    from tests.test_request_body_caps import CHUNK, _Body

    monkeypatch.setattr(settings, "ses_events_secret", KEY)
    monkeypatch.setattr(email_events, "_MAX_BODY_BYTES", CHUNK * 2)
    body = _Body(total=1024 * 1024)
    headers = {email_events.KEY_HEADER: key} if key else {}
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as client:
        r = await client.post(URL, content=body, headers=headers)
    assert (r.status_code, body.pulled) == (204, pulled)


def test_a_deployed_env_refuses_a_short_key():
    check = Settings._refuse_weak_ses_events_secret_in_deployed_envs
    deployed = settings.model_copy(update={"environment": "production"})
    assert deployed.is_deployed
    for fine in ("", KEY):
        check(deployed.model_copy(update={"ses_events_secret": fine}))
    with pytest.raises(ValueError, match="FEOH_SES_EVENTS_SECRET"):
        check(deployed.model_copy(update={"ses_events_secret": "short"}))


# ---------------------------------------------------------------------------
# The send
# ---------------------------------------------------------------------------


class _Client:
    def __init__(self):
        self.calls = []

    def send_email(self, **kwargs):
        self.calls.append(kwargs)
        return {"MessageId": "0100-abc-000000"}


def _ses_adapter(configuration_set):
    adapter = SesAdapter.__new__(SesAdapter)
    adapter.config = {
        "from_address": "noreply@example.com",
        "configuration_set": configuration_set,
    }
    adapter._client = _Client()
    return adapter


def _tags():
    return erasure_extension_tags(
        organization_id=uuid.uuid4(),
        request_id=uuid.uuid4(),
        extended_at=datetime(2026, 12, 22, 12, 0, 0, 123457, tzinfo=UTC),
    )


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("configuration_set", "tagged", "named"),
    [("feoh", True, True), ("feoh", False, False), ("", True, False)],
)
async def test_only_a_tagged_message_names_the_configuration_set(configuration_set, tagged, named):
    adapter = _ses_adapter(configuration_set)
    tags = _tags() if tagged else {}
    sent = await adapter.send(
        EmailMessage(to="p@example.com", subject="s", body_text="b", event_tags=tags)
    )
    assert sent == "0100-abc-000000"
    (call,) = adapter._client.calls
    assert ("ConfigurationSetName" in call, "Tags" in call) == (named, named)
    if named:
        assert {t["Name"]: t["Value"] for t in call["Tags"]} == tags


def test_the_tags_are_ones_ses_accepts_and_come_back_whole():
    """SES: ASCII letters, digits, ``_`` and ``-``, at most 256 characters."""
    import re

    tags = _tags()
    for part in (*tags, *tags.values()):
        assert re.fullmatch(r"[A-Za-z0-9_-]{1,256}", part)
    event = parse_ses_event(json.dumps(_event("m1", tags)).encode())
    assert str(event.organization_id) == tags["feohledger_org"]
    assert str(event.request_id) == tags["feohledger_request"]
    assert event.extended_at_us % 1_000_000 == 123457
    assert event.reason == email_delivery_events.REASON_BOUNCE

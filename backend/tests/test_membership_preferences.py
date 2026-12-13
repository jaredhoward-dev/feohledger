"""Notification preferences, push devices and out-of-office are per MEMBERSHIP
(#614 Phase 5, migration 0178, decisions §724 to §727).

The fixture is #614's bookkeeper: one account (the harness's `a` clerk) with a
second, admin membership in `b`. Each test changes something in one workspace
and proves the other is untouched, through the real routes and the real
recipient load of the dispatcher.

Display language is the exception and stays on the account (§726): the
last tests pin that only the person's own profile route writes it.
"""

from __future__ import annotations

import ast
import re
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock

import pytest
from sqlalchemy import delete, select, update

from app.config import settings
from app.models.membership import Membership
from app.models.notification import EVENT_INVOICE_APPROVED
from app.models.user import Role, UserRole
from app.services import notification_dispatch as nd
from app.services.branding import get_brand_context
from app.services.notification_templates import RenderedNotification
from app.services.post_commit import _JOBS_KEY
from app.services.push_adapters import mock_adapter

APP = Path(__file__).resolve().parents[1] / "app"
MUTED = {"email": False, "in_app": False}


@pytest.fixture
async def bookkeeper(realdb):
    """``(account id, membership id in a, membership id in b)``."""
    a, b = realdb.info("a"), realdb.info("b")
    user_id = a.users["ap_clerk"]
    membership_b = uuid.uuid4()
    mk = realdb.control_sessionmaker()
    async with mk() as s:
        admin_role = (
            await s.execute(
                select(Role).where(Role.name == "admin", Role.organization_id.is_(None))
            )
        ).scalar_one()
        s.add(
            Membership(
                id=membership_b,
                user_id=user_id,
                organization_id=b.org_id,
                accepted_at=datetime.now(UTC),
            )
        )
        await s.flush()
        s.add(UserRole(membership_id=membership_b, role_id=admin_role.id))
        membership_a = (
            await s.execute(
                select(Membership.id).where(
                    Membership.user_id == user_id, Membership.organization_id == a.org_id
                )
            )
        ).scalar_one()
        await s.commit()
    yield user_id, membership_a, membership_b
    async with mk() as s:
        await s.execute(delete(Membership).where(Membership.id == membership_b))
        await s.execute(
            update(Membership)
            .where(Membership.organization_id.in_([a.org_id, b.org_id]))
            .values(
                notification_prefs={}, device_tokens={}, delegate_to_id=None, delegate_until=None
            )
        )
        await s.execute(
            update(Membership)
            .where(Membership.id == membership_a)
            .values(is_active=True, ended_at=None)
        )
        await s.commit()


def _in_b(realdb, bookkeeper):
    """A client signed in to `b` as the bookkeeper (the harness client signs
    harness users in to their own workspace only)."""
    from app.api.deps import create_access_token

    user_id, _a, membership_b = bookkeeper
    client = realdb.client(key="b", role=None)
    client.headers["Authorization"] = (
        f"Bearer {create_access_token(user_id, realdb.info('b').org_id, membership_b)}"
    )
    return client


@pytest.fixture
def dispatch(realdb, monkeypatch):
    """Drive ``notify_event`` for one workspace against the REAL recipient
    load, and run its post-commit jobs. Returns ``(in-app rows added, emails
    sent to, pushes sent)`` for that one event."""
    monkeypatch.setattr(settings, "notifications_enabled", True)
    monkeypatch.setattr("app.database.control_session_factory", realdb.control_sessionmaker())
    monkeypatch.setattr(nd, "_resolve_org_brand", AsyncMock(return_value=get_brand_context(None)))
    monkeypatch.setattr(nd, "_resolve_org_link_context", AsyncMock(return_value=("acme", {})))
    emails: list[str] = []

    async def _send(to, *_a, **_kw):
        emails.append(to)

    monkeypatch.setattr(nd, "_send_email_best_effort", _send)
    # Every registration here was made by a live session; the session check
    # itself is pinned in test_push_notifications.py and
    # test_session_management.py (decisions §807).
    monkeypatch.setattr(
        "app.services.session_management.session_is_live",
        AsyncMock(side_effect=lambda _uid, jti, _policy=None: bool(jti)),
    )
    mock_adapter.SENT.clear()

    async def _notify(key: str, recipient: uuid.UUID):
        emails.clear()
        mock_adapter.SENT.clear()
        session = MagicMock()
        session.info = {}
        await nd.notify_event(
            session,
            correlation_id=uuid.uuid4(),
            organization_id=realdb.info(key).org_id,
            event_type=EVENT_INVOICE_APPROVED,
            entity_id=uuid.uuid4(),
            recipient_user_ids=[recipient],
            rendered=RenderedNotification(title="t", body_text="b", body_html=None),
            entity_type="contract",
        )
        for _name, factory, _savepoint in session.info.get(_JOBS_KEY, []):
            await factory()
        return session.add.call_count, list(emails), [m.device_token for m in mock_adapter.SENT]

    yield _notify
    mock_adapter.SENT.clear()


# --- Notification preferences ------------------------------------------------


async def test_preferences_are_set_and_read_per_workspace(realdb, bookkeeper):
    async with _in_b(realdb, bookkeeper) as c:
        r = await c.patch("/api/notifications/preferences", json={"invoice_approved": MUTED})
        assert r.status_code == 200, r.text
        assert (await c.get("/api/notifications/preferences")).json()["invoice_approved"] == MUTED
    # Signed in to `a`, the same person still has the defaults.
    async with realdb.client(key="a", role="ap_clerk") as c:
        assert (await c.get("/api/notifications/preferences")).json()["invoice_approved"] == {
            "email": True,
            "in_app": True,
        }
    _user, membership_a, membership_b = bookkeeper
    async with realdb.control_sessionmaker()() as s:
        assert (await s.get(Membership, membership_a)).notification_prefs == {}
        assert (await s.get(Membership, membership_b)).notification_prefs[
            "invoice_approved"
        ] == MUTED


async def test_the_dispatcher_reads_the_preferences_of_the_events_workspace(
    realdb, bookkeeper, dispatch
):
    """Muted in `b`: an event in `b` reaches nobody, the same event in `a`
    still writes the in-app row and sends the email."""
    user_id, _a, membership_b = bookkeeper
    async with realdb.control_sessionmaker()() as s:
        (await s.get(Membership, membership_b)).notification_prefs = {EVENT_INVOICE_APPROVED: MUTED}
        await s.commit()
    assert await dispatch("b", user_id) == (0, [], [])
    rows, emails, _pushes = await dispatch("a", user_id)
    assert rows == 1
    assert emails == [realdb.email("a", "ap_clerk")]


async def test_a_settings_write_re_reads_the_membership_under_its_lock(realdb, bookkeeper):
    """The auth resolver has already loaded the caller's membership into the
    request's control session. A write merges into the row as it is NOW, not
    into that earlier snapshot, or two partial updates racing each other
    would lose one."""
    from app.models.user import User
    from app.services.memberships import bind_membership, lock_own_membership

    user_id, membership_a, _b = bookkeeper
    mk = realdb.control_sessionmaker()
    async with mk() as request_session:
        snapshot = await request_session.get(Membership, membership_a)
        caller = bind_membership(await request_session.get(User, user_id), snapshot)
        assert snapshot.notification_prefs == {}
        async with mk() as other:
            (await other.get(Membership, membership_a)).notification_prefs = {"invoice_paid": MUTED}
            await other.commit()
        locked = await lock_own_membership(request_session, caller)
        assert locked.notification_prefs == {"invoice_paid": MUTED}


# --- Push devices ------------------------------------------------------------


async def test_a_push_goes_only_to_the_device_registered_for_that_membership(
    realdb, bookkeeper, dispatch
):
    user_id, membership_a, membership_b = bookkeeper
    async with _in_b(realdb, bookkeeper) as c:
        r = await c.post(
            "/api/notifications/device-token", json={"token": "fid-phone-b", "platform": "ios"}
        )
        assert r.status_code == 200, r.text
    async with realdb.control_sessionmaker()() as s:
        assert (await s.get(Membership, membership_a)).device_tokens == {}
        assert set((await s.get(Membership, membership_b)).device_tokens) == {"ios"}
    # The phone is signed in to `b`: a's event writes the bell row and pushes
    # nothing; b's event reaches the phone.
    rows, _emails, pushes = await dispatch("a", user_id)
    assert (rows, pushes) == (1, [])
    assert (await dispatch("b", user_id))[2] == ["fid-phone-b"]


async def test_a_registration_records_the_session_that_made_it(realdb, bookkeeper):
    """The entry carries the registering session's JTI (decisions §807), so
    the dispatcher can stop when that session ends."""
    from app.api.deps import create_access_token_with_jti

    user_id, _a, membership_b = bookkeeper
    token, jti = create_access_token_with_jti(
        user_id, realdb.info("b").org_id, membership_id=membership_b
    )
    client = realdb.client(key="b", role=None)
    client.headers["Authorization"] = f"Bearer {token}"
    async with client as c:
        r = await c.post(
            "/api/notifications/device-token", json={"token": "fid-stamped", "platform": "ios"}
        )
        assert r.status_code == 200, r.text
    async with realdb.control_sessionmaker()() as s:
        stored = (await s.get(Membership, membership_b)).device_tokens["ios"]
        assert (stored["token"], stored["jti"]) == ("fid-stamped", jti)
        (await s.get(Membership, membership_b)).device_tokens = {}
        await s.commit()


async def _devices(realdb, membership_id: uuid.UUID) -> dict:
    """``{platform: token}`` as stored on one membership."""
    async with realdb.control_sessionmaker()() as s:
        stored = (await s.get(Membership, membership_id)).device_tokens
    return {platform: entry["token"] for platform, entry in stored.items()}


async def _membership_of(realdb, key: str, role: str) -> uuid.UUID:
    info = realdb.info(key)
    async with realdb.control_sessionmaker()() as s:
        return (
            await s.execute(
                select(Membership.id).where(
                    Membership.user_id == info.users[role],
                    Membership.organization_id == info.org_id,
                )
            )
        ).scalar_one()


async def test_a_device_registered_again_leaves_the_persons_other_workspace(
    realdb, bookkeeper, dispatch
):
    """One phone, one membership at a time (decisions §755): the
    phone registered in `a`, then signed in to `b` without unregistering.
    `a` no longer holds it, and a's event pushes nothing to it."""
    user_id, membership_a, membership_b = bookkeeper
    body = {"token": "fid-one-phone", "platform": "android"}
    async with realdb.client(key="a", role="ap_clerk") as c:
        assert (await c.post("/api/notifications/device-token", json=body)).status_code == 200
    assert (await dispatch("a", user_id))[2] == ["fid-one-phone"]

    async with _in_b(realdb, bookkeeper) as c:
        assert (await c.post("/api/notifications/device-token", json=body)).status_code == 200
    assert await _devices(realdb, membership_a) == {}
    assert await _devices(realdb, membership_b) == {"android": "fid-one-phone"}
    rows, _emails, pushes = await dispatch("a", user_id)
    assert (rows, pushes) == (1, [])
    assert (await dispatch("b", user_id))[2] == ["fid-one-phone"]


async def test_a_device_registered_by_another_account_leaves_the_first(
    realdb, bookkeeper, dispatch
):
    """The phone changed hands: a's admin had it, then somebody else signed
    in on it in `b`. The first person's membership no longer holds it, and
    an event for them in `a` sends it nothing."""
    admin_a = realdb.info("a").users["admin"]
    admin_a_membership = await _membership_of(realdb, "a", "admin")
    admin_b_membership = await _membership_of(realdb, "b", "admin")
    body = {"token": "fid-handed-on", "platform": "ios"}
    async with realdb.client(key="a", role="admin") as c:
        assert (await c.post("/api/notifications/device-token", json=body)).status_code == 200
    assert (await dispatch("a", admin_a))[2] == ["fid-handed-on"]

    async with realdb.client(key="b", role="admin") as c:
        r = await c.post("/api/notifications/device-token", json=body)
        assert r.status_code == 200, r.text
        # The answer says nothing of where the device was before.
        assert set(r.json()) == {"platform", "updated_at"}
    assert await _devices(realdb, admin_a_membership) == {}
    assert await _devices(realdb, admin_b_membership) == {"ios": "fid-handed-on"}
    rows, _emails, pushes = await dispatch("a", admin_a)
    assert (rows, pushes) == (1, [])


async def test_a_colleague_in_the_same_workspace_takes_the_device_over(realdb, bookkeeper):
    """Another account, same workspace: a shared office phone."""
    clerk = await _membership_of(realdb, "a", "ap_clerk")
    admin = await _membership_of(realdb, "a", "admin")
    body = {"token": "fid-office", "platform": "ios"}
    async with realdb.client(key="a", role="ap_clerk") as c:
        assert (await c.post("/api/notifications/device-token", json=body)).status_code == 200
    async with realdb.client(key="a", role="admin") as c:
        assert (await c.post("/api/notifications/device-token", json=body)).status_code == 200
    assert await _devices(realdb, clerk) == {}
    assert await _devices(realdb, admin) == {"ios": "fid-office"}


async def test_registering_a_device_touches_no_other_device(realdb, bookkeeper):
    """Only the same (platform, id) moves. A colleague's different phone on
    the same platform stays, so does the same person's other platform, and
    so does an id that merely matches on ANOTHER platform."""
    _user, membership_a, membership_b = bookkeeper
    admin_a = await _membership_of(realdb, "a", "admin")
    async with realdb.client(key="a", role="admin") as c:
        for body in (
            {"token": "fid-colleague", "platform": "ios"},
            {"token": "fid-moving", "platform": "android"},
        ):
            assert (await c.post("/api/notifications/device-token", json=body)).status_code == 200
    async with realdb.client(key="a", role="ap_clerk") as c:
        for body in (
            {"token": "fid-moving", "platform": "ios"},
            {"token": "fid-tablet", "platform": "android"},
        ):
            assert (await c.post("/api/notifications/device-token", json=body)).status_code == 200

    async with _in_b(realdb, bookkeeper) as c:
        r = await c.post(
            "/api/notifications/device-token", json={"token": "fid-moving", "platform": "ios"}
        )
        assert r.status_code == 200, r.text
    assert await _devices(realdb, membership_b) == {"ios": "fid-moving"}
    assert await _devices(realdb, membership_a) == {"android": "fid-tablet"}
    assert await _devices(realdb, admin_a) == {"ios": "fid-colleague", "android": "fid-moving"}


async def test_registering_the_same_device_again_where_it_is_keeps_it(realdb, bookkeeper):
    _user, membership_a, _b = bookkeeper
    body = {"token": "fid-again", "platform": "ios"}
    async with realdb.client(key="a", role="ap_clerk") as c:
        assert (await c.post("/api/notifications/device-token", json=body)).status_code == 200
        assert (await c.post("/api/notifications/device-token", json=body)).status_code == 200
    assert await _devices(realdb, membership_a) == {"ios": "fid-again"}


async def test_one_device_registering_in_two_workspaces_at_once_ends_up_in_one(realdb, bookkeeper):
    """Two registrations of one device racing each other: whichever commits
    second removes the first's, so exactly one membership holds it."""
    import asyncio

    _user, membership_a, membership_b = bookkeeper
    body = {"token": "fid-racing", "platform": "ios"}
    for _round in range(5):
        async with realdb.client(key="a", role="ap_clerk") as ca, _in_b(realdb, bookkeeper) as cb:
            ra, rb = await asyncio.gather(
                ca.post("/api/notifications/device-token", json=body),
                cb.post("/api/notifications/device-token", json=body),
            )
        assert (ra.status_code, rb.status_code) == (200, 200), (ra.text, rb.text)
        holders = [
            m
            for m in (membership_a, membership_b)
            if await _devices(realdb, m) == {"ios": "fid-racing"}
        ]
        assert len(holders) == 1


async def test_two_phones_trading_workspaces_at_once_both_register(realdb, bookkeeper):
    """`a` holds phone X and `b` holds phone Y; X registers in `b` while Y
    registers in `a`. Each request needs both rows: they are locked in one
    order, so neither waits on the other for good."""
    import asyncio

    _user, membership_a, membership_b = bookkeeper
    x, y = "fid-phone-x", "fid-phone-y"
    for _round in range(5):
        async with realdb.control_sessionmaker()() as s:
            (await s.get(Membership, membership_a)).device_tokens = {"ios": {"token": x}}
            (await s.get(Membership, membership_b)).device_tokens = {"ios": {"token": y}}
            await s.commit()
        async with realdb.client(key="a", role="ap_clerk") as ca, _in_b(realdb, bookkeeper) as cb:
            ra, rb = await asyncio.gather(
                ca.post("/api/notifications/device-token", json={"token": y, "platform": "ios"}),
                cb.post("/api/notifications/device-token", json={"token": x, "platform": "ios"}),
            )
        assert (ra.status_code, rb.status_code) == (200, 200), (ra.text, rb.text)
        assert await _devices(realdb, membership_a) == {"ios": y}
        assert await _devices(realdb, membership_b) == {"ios": x}


async def test_an_ended_membership_takes_no_device_from_where_it_is(realdb, bookkeeper):
    """The membership ended after the request was authenticated: the
    registration is refused, and the device stays where it was registered."""
    from fastapi import HTTPException

    from app.api.notifications import register_device_token
    from app.models.user import User
    from app.schemas.notification import DeviceTokenRegister
    from app.services.memberships import bind_membership

    user_id, membership_a, membership_b = bookkeeper
    mk = realdb.control_sessionmaker()
    async with mk() as s:
        (await s.get(Membership, membership_b)).device_tokens = {"ios": {"token": "fid-stays"}}
        await s.commit()
    async with mk() as request_session:
        caller = bind_membership(
            await request_session.get(User, user_id),
            await request_session.get(Membership, membership_a),
        )
        async with mk() as other:
            (await other.get(Membership, membership_a)).is_active = False
            await other.commit()
        with pytest.raises(HTTPException) as refused:
            await register_device_token(
                DeviceTokenRegister(token="fid-stays", platform="ios"), request_session, caller
            )
        assert refused.value.status_code == 409
        await request_session.rollback()
    assert await _devices(realdb, membership_b) == {"ios": "fid-stays"}
    assert await _devices(realdb, membership_a) == {}


async def test_registering_a_device_writes_no_audit_row_anywhere(realdb, bookkeeper):
    """Neither workspace's trail is told that a device moved between them."""
    from sqlalchemy import func

    from app.models.workflow import AuditLog

    async def _count(key: str) -> int:
        async with realdb.sessionmaker(key)() as s:
            return (await s.execute(select(func.count()).select_from(AuditLog))).scalar_one()

    body = {"token": "fid-quiet", "platform": "ios"}
    async with realdb.client(key="a", role="ap_clerk") as c:
        assert (await c.post("/api/notifications/device-token", json=body)).status_code == 200
    before = (await _count("a"), await _count("b"))
    async with _in_b(realdb, bookkeeper) as c:
        assert (await c.post("/api/notifications/device-token", json=body)).status_code == 200
    assert (await _count("a"), await _count("b")) == before


async def test_unregistering_in_one_workspace_leaves_the_other_registered(
    realdb, bookkeeper, dispatch
):
    """DELETE names the session's own membership only: the person's tablet,
    registered in the other workspace on the same platform, stays."""
    user_id, _a, _b = bookkeeper
    async with realdb.client(key="a", role="ap_clerk") as c:
        r = await c.post(
            "/api/notifications/device-token", json={"token": "fid-tablet", "platform": "ios"}
        )
        assert r.status_code == 200, r.text
    async with _in_b(realdb, bookkeeper) as c:
        r = await c.post(
            "/api/notifications/device-token", json={"token": "fid-phone", "platform": "ios"}
        )
        assert r.status_code == 200, r.text
        r = await c.delete("/api/notifications/device-token", params={"platform": "ios"})
        assert r.status_code == 204, r.text
    assert (await dispatch("b", user_id))[2] == []
    assert (await dispatch("a", user_id))[2] == ["fid-tablet"]


async def test_a_stale_device_is_dropped_from_the_membership_it_was_sent_for(
    realdb, bookkeeper, monkeypatch
):
    _user, membership_a, membership_b = bookkeeper
    monkeypatch.setattr("app.database.control_session_factory", realdb.control_sessionmaker())
    registration = {"ios": {"token": "fid-gone"}}
    async with realdb.control_sessionmaker()() as s:
        (await s.get(Membership, membership_a)).device_tokens = registration
        (await s.get(Membership, membership_b)).device_tokens = registration
        await s.commit()
    await nd.drop_stale_device_token(membership_b, "ios", "fid-gone")
    async with realdb.control_sessionmaker()() as s:
        assert (await s.get(Membership, membership_b)).device_tokens == {}
        assert (await s.get(Membership, membership_a)).device_tokens == registration


async def test_a_recipient_with_no_membership_bound_gets_defaults_and_no_push():
    """A recipient bound to no workspace (none reaches here since §807) gets
    no workspace's devices."""
    from types import SimpleNamespace

    assert nd.membership_settings(SimpleNamespace(id=uuid.uuid4())) == (None, {}, {})


# --- Ending a membership -----------------------------------------------------


async def test_ending_a_membership_drops_its_devices_and_its_delegation(realdb, bookkeeper):
    """Deactivation by any ORM path (admin, SCIM, partner staff: they all set
    ``is_active``): the membership's phones are unregistered and its
    out-of-office is over, while its preferences wait for a reactivation and
    the person's other workspace is untouched."""
    a = realdb.info("a")
    _user, membership_a, membership_b = bookkeeper
    until = datetime.now(UTC) + timedelta(days=2)
    tokens = {"ios": {"token": "fid-end"}}
    async with realdb.control_sessionmaker()() as s:
        for mid in (membership_a, membership_b):
            m = await s.get(Membership, mid)
            m.device_tokens = tokens
            m.notification_prefs = {EVENT_INVOICE_APPROVED: MUTED}
        (await s.get(Membership, membership_a)).delegate_to_id = a.users["ap_manager"]
        (await s.get(Membership, membership_a)).delegate_until = until
        await s.commit()
    async with realdb.control_sessionmaker()() as s:
        (await s.get(Membership, membership_a)).is_active = False
        await s.commit()
    async with realdb.control_sessionmaker()() as s:
        ended = await s.get(Membership, membership_a)
        assert ended.device_tokens == {}
        assert (ended.delegate_to_id, ended.delegate_until) == (None, None)
        assert ended.notification_prefs == {EVENT_INVOICE_APPROVED: MUTED}
        assert (await s.get(Membership, membership_b)).device_tokens == tokens
        # Reactivated: nothing comes back.
        ended.is_active = True
        await s.commit()
    async with realdb.control_sessionmaker()() as s:
        back = await s.get(Membership, membership_a)
        assert back.device_tokens == {} and back.delegate_to_id is None


async def test_ending_a_membership_clears_what_was_committed_behind_the_sessions_back(
    realdb, bookkeeper
):
    """The ending session loaded the row before the person's own request
    registered a phone and set a delegation. The clear is made in the
    database, not only on the object that session holds."""
    a = realdb.info("a")
    _user, membership_a, _b = bookkeeper
    mk = realdb.control_sessionmaker()
    async with mk() as ending:
        row = await ending.get(Membership, membership_a)
        async with mk() as own_request:
            mine = await own_request.get(Membership, membership_a)
            mine.device_tokens = {"ios": {"token": "fid-late"}}
            mine.delegate_to_id = a.users["ap_manager"]
            mine.delegate_until = datetime.now(UTC) + timedelta(days=1)
            await own_request.commit()
        row.is_active = False
        await ending.commit()
    async with mk() as s:
        ended = await s.get(Membership, membership_a)
        assert ended.device_tokens == {}
        assert (ended.delegate_to_id, ended.delegate_until) == (None, None)


async def test_nothing_is_written_onto_a_membership_ended_since_the_request_began(
    realdb, bookkeeper
):
    from app.models.user import User
    from app.services.memberships import bind_membership, lock_own_membership

    user_id, membership_a, _b = bookkeeper
    mk = realdb.control_sessionmaker()
    async with mk() as request_session:
        caller = bind_membership(
            await request_session.get(User, user_id),
            await request_session.get(Membership, membership_a),
        )
        async with mk() as other:
            (await other.get(Membership, membership_a)).is_active = False
            await other.commit()
        assert await lock_own_membership(request_session, caller) is None


async def test_ending_a_delegates_membership_clears_delegations_naming_them(
    realdb, bookkeeper, monkeypatch
):
    """The other side: an approver in `b` is out of office to the bookkeeper
    (an admin there). Ending the bookkeeper's membership in `b` clears that
    pointer, so reactivating them later cannot wake it, and the change to who
    receives the approver's work is audited; a delegation naming the same
    account in `a` is another workspace's and stays."""
    from app.services.delegation import eligible_delegate_of

    audits: list[dict] = []

    async def _capture(**kwargs):
        audits.append(kwargs)

    monkeypatch.setattr("app.services.delegation.dispatch_auth_audit", _capture)

    a, b = realdb.info("a"), realdb.info("b")
    user_id, _a, membership_b = bookkeeper
    until = datetime.now(UTC) + timedelta(days=2)

    def _of(uid, org_id):
        return Membership.user_id == uid, Membership.organization_id == org_id

    async with realdb.control_sessionmaker()() as s:
        for uid, org_id in ((b.users["cfo"], b.org_id), (a.users["cfo"], a.org_id)):
            await s.execute(
                update(Membership)
                .where(*_of(uid, org_id))
                .values(delegate_to_id=user_id, delegate_until=until)
            )
        await s.commit()
    async with realdb.control_sessionmaker()() as s:
        followed = await eligible_delegate_of(b.users["cfo"], s, b.org_id)
        assert followed is not None and followed.id == user_id
    async with realdb.control_sessionmaker()() as s:
        (await s.get(Membership, membership_b)).is_active = False
        await s.commit()
    async with realdb.control_sessionmaker()() as s:
        assert (
            await s.execute(select(Membership.delegate_to_id).where(*_of(b.users["cfo"], b.org_id)))
        ).scalar_one() is None
        assert (
            await s.execute(select(Membership.delegate_to_id).where(*_of(a.users["cfo"], a.org_id)))
        ).scalar_one() == user_id
        (await s.get(Membership, membership_b)).is_active = True
        await s.commit()
    async with realdb.control_sessionmaker()() as s:
        assert await eligible_delegate_of(b.users["cfo"], s, b.org_id) is None
    # One row, in b's trail, about the approver whose cover ended.
    assert audits == [
        {
            "organization_id": b.org_id,
            "actor_id": None,
            "action": "auth.delegation.cleared",
            "entity_id": b.users["cfo"],
            "details": {"delegate_to_id": str(user_id), "reason": "delegate_membership_ended"},
        }
    ]


def test_no_bulk_write_ends_a_membership_behind_the_models_back():
    """A membership is ended by setting ``Membership.is_active`` on the row:
    the validator and the flush listener in ``models/membership.py`` hang the
    cleanup (devices, delegation, delegations naming the person) on that.
    A bulk ``update(Membership).values(is_active=...)`` would skip both."""
    bulk = re.compile(
        r"(?:update\(\s*Membership\s*\)|Membership\.__table__\s*\.update\(\)|memberships\s+SET)"
        r"(?:(?!\n\n).)*?is_active[\"']?\s*[=:]",
        re.DOTALL | re.IGNORECASE,
    )
    offenders = sorted(
        str(source.relative_to(APP.parent))
        for root in (APP, APP.parent / "scripts")
        for source in root.rglob("*.py")
        if bulk.search(source.read_text())
    )
    assert offenders == []


# --- Display language stays on the account (§726) ------------------------


def _locale_writers() -> dict[str, set[str]]:
    """Every ``<name>.locale = ...`` assignment under ``app/``: file -> the
    names assigned through."""
    found: dict[str, set[str]] = {}
    for source in APP.rglob("*.py"):
        for node in ast.walk(ast.parse(source.read_text())):
            targets = []
            if isinstance(node, ast.Assign):
                targets = node.targets
            elif isinstance(node, ast.AnnAssign | ast.AugAssign):
                targets = [node.target]
            for target in targets:
                if (
                    isinstance(target, ast.Attribute)
                    and target.attr == "locale"
                    and isinstance(target.value, ast.Name)
                ):
                    found.setdefault(str(source.relative_to(APP)), set()).add(target.value.id)
    return found


def test_only_the_persons_own_profile_and_erasure_write_an_accounts_locale():
    """``users.locale`` is the person's reading language for every workspace
    they belong to, so no workspace path may set it for them: not the admin
    user editor, not SCIM, not SSO provisioning. The writers are the person's
    own ``PATCH /api/auth/me`` and erasure (which refuses a shared account).
    The supplier portal's are a different table (``vendor_users``). A new
    writer has to be added here, with its reason."""
    assert _locale_writers() == {
        "api/auth.py": {"user"},  # PATCH /auth/me: the caller's own
        "api/portal_auth.py": {"vu"},  # a supplier's own, tenant-scoped
        "services/privacy_erasure.py": {"user", "vu"},  # after assert_sole_membership
    }


async def test_an_admin_cannot_change_a_members_locale(realdb, bookkeeper):
    """The admin user editor has no ``locale`` to send: an attempt is ignored
    or refused, and the account's language is unchanged either way."""
    from app.models.user import User

    user_id, _a, _b = bookkeeper
    async with realdb.control_sessionmaker()() as s:
        before = (await s.get(User, user_id)).locale
    async with realdb.client(key="a", role="admin") as c:
        r = await c.patch(f"/api/admin/users/{user_id}", json={"locale": "de"})
    assert r.status_code in (200, 409, 422), r.text
    async with realdb.control_sessionmaker()() as s:
        assert (await s.get(User, user_id)).locale == before


# --- The account-level columns are legacy ------------------------------------


def test_nothing_under_app_reads_the_legacy_account_columns():
    """Migration 0178 is expand-only: the four ``users`` columns stay for one
    release and are mapped as ``legacy_*`` so a stale read fails loudly. Only
    the model and erasure (blanking the stale copy) may name them."""
    allowed = {"models/user.py", "services/privacy_erasure.py"}
    pattern = re.compile(r"legacy_(notification_prefs|device_tokens|delegate_to_id|delegate_until)")
    offenders = sorted(
        str(source.relative_to(APP))
        for source in APP.rglob("*.py")
        if pattern.search(source.read_text()) and str(source.relative_to(APP)) not in allowed
    )
    assert offenders == []
    from app.models.user import User

    for name in ("notification_prefs", "device_tokens", "delegate_to_id", "delegate_until"):
        assert not hasattr(User, name), f"User.{name} would be read as the account's again"
        assert hasattr(Membership, name)

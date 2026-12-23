# ruff: noqa: F811 -- shared fixtures imported from the neighbouring tests
"""Whoever writes a row that names people holds their accounts, by id, before
the workspace's row (``services/workspace_locks``, ``docs/decisions.md`` §884).

An invitation's and a membership's foreign keys take the sender's and the
invited account's rows. A removal takes the account first and the workspace
second, so a sender that held the workspace by then waited on it while it
waited on them. Every wait below is read from ``pg_blocking_pids``.
"""

from __future__ import annotations

import asyncio
import uuid

import pytest
from sqlalchemy import delete, select, text, update
from sqlalchemy.exc import DBAPIError

from app.api import admin as admin_api
from app.api import partner as partner_api
from app.models.membership import Membership
from app.models.membership_invitation import MembershipInvitation
from app.models.organization import Organization
from app.models.user import User
from app.services import tenant_provisioning, workspace_locks
from tests.set_password_mail import capture_outbox
from tests.test_membership_invitations import (  # noqa: F401 -- fixtures
    _accept_token,
    _b_child_of_a,
    _partner_invite,
    cleanup,
    links,
    session_redis,
)
from tests.test_membership_invitations_reviews import (
    _accept_task,
    _is_row_locked,
    _wait_until_blocked_by,
)
from tests.test_workspace_owner import _name_owner, _strand, owners  # noqa: F401

pytestmark = [
    pytest.mark.asyncio,
    pytest.mark.usefixtures("cleanup", "links", "session_redis", "owners"),
]


async def _add(realdb, email, role="ap_clerk"):
    async with realdb.client(key="a", role="admin") as c:
        return await c.post(
            "/api/admin/users",
            json={"email": email, "full_name": "Added", "role_names": [role]},
        )


async def _resend_owner(realdb):
    async with realdb.client(key="a", role="admin") as c:
        return await c.post(
            f"/api/partner/children/{realdb.info('b').org_id}/owner-invitation/resend"
        )


async def _provision(realdb):
    async with realdb.client(key="a", role="admin") as c:
        return await c.post(
            "/api/partner/children/provision",
            json={
                "name": "Lock Order Ltd",
                "slug": f"lock-{uuid.uuid4().hex[:8]}",
                "owner_email": realdb.email("b", "cfo"),
                "owner_name": "Client Owner",
            },
        )


async def _drop_invitations(realdb, org_id):
    async with realdb.control_sessionmaker()() as s:
        await s.execute(
            delete(MembershipInvitation).where(MembershipInvitation.organization_id == org_id)
        )
        await s.commit()


async def _removal(realdb, account_id, org_id, started: asyncio.Event, go: asyncio.Event):
    """What a removal of ``account_id`` holds and asks for, in its order: the
    account, then the workspace ``FOR UPDATE`` (a client of the partner they
    leave). The error Postgres aborts it with, or None."""
    async with realdb.control_sessionmaker()() as s:
        pid = (await s.execute(text("SELECT pg_backend_pid()"))).scalar_one()
        await s.execute(select(User.id).where(User.id == account_id).with_for_update())
        _removal.pid = pid
        started.set()
        await go.wait()
        try:
            await s.execute(
                select(Organization.id).where(Organization.id == org_id).with_for_update()
            )
        except DBAPIError as exc:
            return exc
        finally:
            await s.rollback()
    return None


async def _against_a_removal(realdb, act, *, account_id, org_id):
    """``act`` starts while a removal holds the account; once it waits on that
    removal, the removal asks for the workspace. Returns both outcomes."""
    started, go = asyncio.Event(), asyncio.Event()
    removal = asyncio.create_task(_removal(realdb, account_id, org_id, started, go))
    await started.wait()
    acting = asyncio.create_task(act())
    try:
        await _wait_until_blocked_by(realdb, _removal.pid)
    finally:
        go.set()
    done = await asyncio.wait_for(asyncio.gather(removal, acting, return_exceptions=True), 30)
    return done[0], done[1]


# ---------------------------------------------------------------------------
# Each writer, against a removal of the sender and of the invited account
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("who", ["sender", "invited"])
@pytest.mark.parametrize("path", ["name_owner", "resend_owner", "invite_member", "add_user"])
async def test_a_removal_at_the_same_moment_and_the_invitation_both_finish(
    realdb, monkeypatch, path, who
):
    """On the old order Postgres aborted one of the two."""
    capture_outbox(monkeypatch)
    a, b = realdb.info("a"), realdb.info("b")
    async with _b_child_of_a(realdb, provisioned=True):
        invited, org_id, expected = b.users["cfo"], b.org_id, 200
        if path in ("name_owner", "resend_owner"):
            await _strand(realdb, b.org_id)
        if path == "name_owner":

            async def act():
                return await _name_owner(realdb, b.org_id, realdb.email("b", "cfo"))

        elif path == "resend_owner":
            # The handover waits, its invitation gone: a fresh one is written.
            named = await _name_owner(realdb, b.org_id, realdb.email("b", "cfo"))
            assert named.status_code == 200, named.text
            await _drop_invitations(realdb, b.org_id)

            async def act():
                return await _resend_owner(realdb)

        elif path == "invite_member":
            invited, expected = a.users["ap_clerk"], 201

            async def act():
                return await _partner_invite(realdb, "ap_clerk", ["ap_clerk"])

        else:
            org_id, expected = a.org_id, 201

            async def act():
                return await _add(realdb, realdb.email("b", "cfo"))

        account = a.users["admin"] if who == "sender" else invited
        removal, answer = await _against_a_removal(realdb, act, account_id=account, org_id=org_id)
        assert removal is None, removal
        assert not isinstance(answer, BaseException), answer
        assert answer.status_code == expected, answer.text


async def test_an_acceptance_takes_the_inviters_account_before_the_workspace(realdb, monkeypatch):
    """The membership names the inviter, so its foreign key asks for their row
    too: after the client's, on the old order."""
    sent = capture_outbox(monkeypatch)
    a, b = realdb.info("a"), realdb.info("b")
    async with _b_child_of_a(realdb, provisioned=True):
        assert (await _partner_invite(realdb, "ap_clerk", ["ap_clerk"])).status_code == 201
        token = _accept_token(sent[-1])

        async def act():
            return await (await _accept_task(realdb, "a", "ap_clerk", token))

        removal, answer = await _against_a_removal(
            realdb, act, account_id=a.users["admin"], org_id=b.org_id
        )
        assert removal is None, removal
        assert not isinstance(answer, BaseException), answer
        assert answer.status_code == 200, answer.text


async def test_provisioning_waits_for_the_caller_before_the_partners_row(realdb, monkeypatch):
    """Provisioning locks the caller on a session of its own. Holding the
    partner's row by then made a wait across sessions, which never ends."""
    a = realdb.info("a")
    provisioned = []

    async def _provision_tenant(**kwargs):
        # What it does first, on its own session, while the request holds the
        # same account.
        async with realdb.control_sessionmaker()() as s:
            await s.execute(text("SET LOCAL lock_timeout = '2s'"))
            await tenant_provisioning._usable_account(s, kwargs["existing_user_id"], lock=True)
        provisioned.append(kwargs["existing_user_id"])
        raise partner_api.AccountUnavailable("stop here")

    monkeypatch.setattr(partner_api, "provision_tenant", _provision_tenant)
    async with _b_child_of_a(realdb, provisioned=True):
        removal, answer = await _against_a_removal(
            realdb, lambda: _provision(realdb), account_id=a.users["admin"], org_id=a.org_id
        )
    assert removal is None, removal
    assert not isinstance(answer, BaseException), answer
    assert answer.status_code == 401, answer.text
    assert provisioned == [a.users["admin"]]


async def test_an_acceptance_still_waits_for_a_provisioning_of_the_same_account(realdb):
    """``FOR NO KEY UPDATE`` is weaker than what every other writer of an
    account's workspaces takes, and they still wait for it."""
    uid = realdb.info("a").users["admin"]
    async with realdb.control_sessionmaker()() as s:
        await tenant_provisioning._usable_account(s, uid, lock=True)
        assert await _is_row_locked(realdb, "users", uid)


# ---------------------------------------------------------------------------
# A step-up that commits, and what is decided again
# ---------------------------------------------------------------------------


def _committing_step_up(monkeypatch, module, name, meanwhile=None):
    """The step-up a passkey satisfies: it commits the request's session."""

    async def _proof(*_args, db, **_kwargs):
        await db.commit()
        if meanwhile is not None:
            await meanwhile()
        return "passkey"

    monkeypatch.setattr(module, name, _proof)


async def test_add_user_holds_both_accounts_after_a_passkey_step_up(realdb, monkeypatch):
    capture_outbox(monkeypatch)
    a, b = realdb.info("a"), realdb.info("b")
    _committing_step_up(monkeypatch, admin_api, "require_sensitive_step_up")
    for account in (a.users["admin"], b.users["cfo"]):
        removal, answer = await _against_a_removal(
            realdb,
            lambda: _add(realdb, realdb.email("b", "cfo"), role="ap_manager"),
            account_id=account,
            org_id=a.org_id,
        )
        assert removal is None, removal
        assert not isinstance(answer, BaseException), answer
        assert answer.status_code == 201, answer.text
        await _drop_invitations(realdb, a.org_id)


async def _set_membership(realdb, user_id, org_id, active: bool):
    async with realdb.control_sessionmaker()() as s:
        await s.execute(
            update(Membership)
            .where(Membership.user_id == user_id, Membership.organization_id == org_id)
            .values(is_active=active)
        )
        await s.commit()


@pytest.mark.parametrize("path", ["add_user", "name_owner", "invite_member"])
async def test_a_sender_removed_during_the_step_up_sends_nothing(realdb, monkeypatch, path):
    sent = capture_outbox(monkeypatch)
    a, b = realdb.info("a"), realdb.info("b")

    async def _end_the_sender():
        await _set_membership(realdb, a.users["admin"], a.org_id, False)

    async with _b_child_of_a(realdb, provisioned=True):
        module, name = partner_api, "require_sensitive_step_up"
        if path != "name_owner":
            module = admin_api
        _committing_step_up(monkeypatch, module, name, _end_the_sender)
        if path == "add_user":
            r = await _add(realdb, realdb.email("b", "cfo"), role="ap_manager")
        elif path == "name_owner":
            await _strand(realdb, b.org_id)
            r = await _name_owner(realdb, b.org_id, realdb.email("b", "cfo"))
        else:
            r = await _partner_invite(realdb, "ap_clerk", ["ap_manager"])
    assert r.status_code == 401, r.text
    assert not sent
    async with realdb.control_sessionmaker()() as s:
        written = select(MembershipInvitation.id).where(
            MembershipInvitation.organization_id.in_([a.org_id, b.org_id])
        )
        assert (await s.execute(written)).all() == []


async def test_a_member_removed_during_the_step_up_is_not_invited(realdb, monkeypatch):
    sent = capture_outbox(monkeypatch)
    a = realdb.info("a")

    async def _end_the_member():
        await _set_membership(realdb, a.users["ap_clerk"], a.org_id, False)

    _committing_step_up(monkeypatch, admin_api, "require_sensitive_step_up", _end_the_member)
    async with _b_child_of_a(realdb, provisioned=True):
        r = await _partner_invite(realdb, "ap_clerk", ["ap_manager"])
    assert r.status_code == 404, r.text
    assert not sent


# ---------------------------------------------------------------------------
# An account that appears between the two locks
# ---------------------------------------------------------------------------


async def test_an_account_created_between_the_locks_is_held_in_order(realdb, monkeypatch):
    """The workspace's row is given up before the newcomer's is asked for."""
    a, b = realdb.info("a"), realdb.info("b")
    email, uid = f"late.{uuid.uuid4().hex[:8]}@example.test", uuid.uuid4()
    attempts = []

    async def _hold_workspace():
        attempts.append(await _is_row_locked(realdb, "organizations", a.org_id))
        if len(attempts) == 1:
            async with realdb.control_sessionmaker()() as other:
                other.add(User(id=uid, email=email, full_name="Late", organization_id=b.org_id))
                await other.commit()
        await admin_api._lock_org_row(s, a.org_id)

    try:
        async with realdb.control_sessionmaker()() as s:
            account, _ = await workspace_locks.hold_invitation_rows(
                s, sender_id=a.users["admin"], email=email, hold_workspace=_hold_workspace
            )
            assert account.id == uid
            assert attempts == [False, False]
            assert await _is_row_locked(realdb, "users", uid)
            assert await _is_row_locked(realdb, "organizations", a.org_id)
    finally:
        async with realdb.control_sessionmaker()() as s:
            await s.execute(delete(User).where(User.id == uid))
            await s.commit()


# ---------------------------------------------------------------------------
# What it must not reveal (§703)
# ---------------------------------------------------------------------------


async def test_a_new_and_a_known_address_run_the_same_lock(realdb):
    """The address is matched inside one statement, never looked up first."""
    from sqlalchemy import event

    seen: list[list[str]] = []
    sender = realdb.info("a").users["admin"]
    for email in (realdb.email("b", "cfo"), f"new.{uuid.uuid4().hex[:8]}@example.test"):
        ran: list[str] = []
        async with realdb.control_sessionmaker()() as s:
            sync = (await s.connection()).sync_connection

            def _note(_conn, _cur, statement, *_rest, ran=ran):
                ran.append(statement)

            event.listen(sync, "before_cursor_execute", _note)
            await workspace_locks.hold_people(s, sender, email=email)
            event.remove(sync, "before_cursor_execute", _note)
        seen.append(ran)
    assert len(seen[0]) == 1
    assert seen[0] == seen[1]


async def test_a_request_refused_at_the_step_up_waits_for_nobodys_account(realdb, monkeypatch):
    """Probing without the proof costs nothing, so it must show nothing: an
    account elsewhere that is locked at that moment does not hold it up."""
    from app.config import settings

    monkeypatch.setattr(settings, "mfa_enabled", True)
    async with realdb.control_sessionmaker()() as holder:
        await holder.execute(
            select(User.id).where(User.id == realdb.info("b").users["cfo"]).with_for_update()
        )
        r = await asyncio.wait_for(
            _add(realdb, realdb.email("b", "cfo"), role="ap_manager"), timeout=20
        )
        await holder.rollback()
    assert r.status_code == 403, r.text

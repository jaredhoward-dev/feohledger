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
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import delete, select, text, update
from sqlalchemy.exc import DBAPIError

from app.api import admin as admin_api
from app.api import partner as partner_api
from app.models.membership import Membership
from app.models.membership_invitation import MembershipInvitation
from app.models.organization import Organization
from app.models.user import Role, User
from app.services import membership_invitations, tenant_provisioning, workspace_locks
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


async def _removal(
    realdb, account_id, org_id, started: asyncio.Event, go: asyncio.Event, invitation_id=None
):
    """What a removal of ``account_id`` holds and asks for, in its order: the
    account, then the workspace ``FOR UPDATE`` (a client of the partner they
    leave), then ``invitation_id`` when given. The error Postgres aborts it with, or None."""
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
            if invitation_id is not None:
                await s.execute(
                    select(MembershipInvitation.id)
                    .where(MembershipInvitation.id == invitation_id)
                    .with_for_update()
                )
        except DBAPIError as exc:
            return exc
        finally:
            await s.rollback()
    return None


async def _against_a_removal(realdb, act, *, account_id, org_id, invitation_id=None):
    """``act`` starts while a removal holds the account; once it waits on that
    removal, the removal asks for the workspace. Returns both outcomes."""
    started, go = asyncio.Event(), asyncio.Event()
    removal = asyncio.create_task(_removal(realdb, account_id, org_id, started, go, invitation_id))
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


async def _while_the_lower_row_is_held(realdb, act) -> tuple[bool, object]:
    """Runs ``act`` while somebody holds the workspace with the lower id, as a
    removal of the partner's staff does before it asks for the other one.
    Whether ``act`` held the higher one while it waited, and its outcome."""
    low, high = sorted([realdb.info("a").org_id, realdb.info("b").org_id])
    async with realdb.control_sessionmaker()() as holder:
        pid = (await holder.execute(text("SELECT pg_backend_pid()"))).scalar_one()
        await holder.execute(
            select(Organization.id).where(Organization.id == low).with_for_update()
        )
        acting = asyncio.create_task(act())
        await _wait_until_blocked_by(realdb, pid)
        higher_held = await _is_row_locked(realdb, "organizations", high)
        await holder.rollback()
    return higher_held, await asyncio.wait_for(acting, 30)


@pytest.mark.parametrize("exclusive", [True, False])
@pytest.mark.parametrize("client", ["a", "b"])
async def test_client_and_partner_are_held_by_id_whichever_is_which(realdb, client, exclusive):
    """Both ways round, since the harness gives the workspaces random ids."""
    client_id = realdb.info(client).org_id
    partner_id = realdb.info("b" if client == "a" else "a").org_id

    async def act():
        async with realdb.control_sessionmaker()() as s:
            await workspace_locks.hold_client_and_partner(
                s, client_id=client_id, partner_id=partner_id, exclusive=exclusive
            )
            await s.rollback()

    higher_held, _ = await _while_the_lower_row_is_held(realdb, act)
    assert not higher_held


@pytest.mark.parametrize("path", ["name_owner", "resend_owner", "invite_member"])
async def test_a_partners_invitation_takes_both_workspaces_by_id(realdb, monkeypatch, path):
    """The invitation names the partner, whose row the insert's foreign key took
    after the client's: a deadlock with the removal of any of the partner's
    people who had joined that client. Shows it only when the partner's id is
    the lower one; the test above covers both orders."""
    capture_outbox(monkeypatch)
    b = realdb.info("b")
    async with _b_child_of_a(realdb, provisioned=True):
        if path == "invite_member":
            higher_held, answer = await _while_the_lower_row_is_held(
                realdb, lambda: _partner_invite(realdb, "ap_clerk", ["ap_clerk"])
            )
            assert answer.status_code == 201, answer.text
        else:
            await _strand(realdb, b.org_id)
            email = realdb.email("b", "cfo")
            if path == "resend_owner":
                assert (await _name_owner(realdb, b.org_id, email)).status_code == 200
                await _drop_invitations(realdb, b.org_id)
            higher_held, answer = await _while_the_lower_row_is_held(
                realdb,
                lambda: (
                    _resend_owner(realdb)
                    if path == "resend_owner"
                    else _name_owner(realdb, b.org_id, email)
                ),
            )
            assert answer.status_code == 200, answer.text
        assert not higher_held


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


async def test_a_removal_that_arrives_while_a_client_is_provisioned_waits_its_turn(
    realdb, monkeypatch
):
    """The other order: the request holds the caller and the partner's row, a
    removal of the caller queues behind it, and only then does provisioning lock
    the caller on its own session. It must not queue behind the removal, which
    waits for the request, which waits for provisioning."""
    a = realdb.info("a")
    locked = []

    async def _provision_tenant(**kwargs):
        removal["task"] = asyncio.create_task(_remove())
        async with asyncio.timeout(20):
            await removal["started"].wait()
        await _wait_until_blocked_by(realdb, await _holder_of(realdb, removal["pid"]))
        async with realdb.control_sessionmaker()() as s:
            await s.execute(text("SET LOCAL lock_timeout = '2s'"))
            await tenant_provisioning._usable_account(s, kwargs["existing_user_id"], lock=True)
            locked.append(not removal["task"].done())
        raise partner_api.AccountUnavailable("stop here")

    removal: dict = {"started": asyncio.Event()}

    async def _remove():
        async with realdb.control_sessionmaker()() as s:
            removal["pid"] = (await s.execute(text("SELECT pg_backend_pid()"))).scalar_one()
            removal["started"].set()
            await s.execute(select(User.id).where(User.id == a.users["admin"]).with_for_update())
            await s.execute(
                select(Organization.id).where(Organization.id == a.org_id).with_for_update()
            )
            await s.rollback()

    monkeypatch.setattr(partner_api, "provision_tenant", _provision_tenant)
    async with _b_child_of_a(realdb, provisioned=True):
        answer = await asyncio.wait_for(_provision(realdb), 30)
        await asyncio.wait_for(removal["task"], 30)
    assert answer.status_code == 401, answer.text
    assert locked == [True]


async def _holder_of(realdb, pid: int) -> int:
    """The backend ``pid`` waits for, once it waits."""
    async with asyncio.timeout(20):
        while True:
            async with realdb.control_sessionmaker()() as s:
                blocking = (
                    await s.execute(text("SELECT pg_blocking_pids(:pid)"), {"pid": pid})
                ).scalar_one()
            if blocking:
                return blocking[0]
            await asyncio.sleep(0.02)


# ---------------------------------------------------------------------------
# Changes to a pending invitation: the accounts, the workspace, then the row
# ---------------------------------------------------------------------------


async def _pending(realdb, key: str) -> uuid.UUID:
    async with realdb.control_sessionmaker()() as s:
        return (
            await s.execute(
                select(MembershipInvitation.id).where(
                    MembershipInvitation.organization_id == realdb.info(key).org_id
                )
            )
        ).scalar_one()


async def _set_by_somebody_else(realdb, invitation_id) -> None:
    """So a role change by the admin writes the column, and needs their row."""
    async with realdb.control_sessionmaker()() as s:
        await s.execute(
            update(MembershipInvitation)
            .where(MembershipInvitation.id == invitation_id)
            .values(roles_set_by_id=realdb.info("a").users["cfo"])
        )
        await s.commit()


async def _change(realdb, key, invitation_id, what):
    url = f"/api/admin/users/{invitation_id}"
    async with realdb.client(key=key, role="admin") as c:
        if what == "roles":
            return await c.patch(url, json={"role_names": ["ap_manager"]})
        if what == "address":
            fresh = f"moved.{uuid.uuid4().hex[:8]}@example.test"
            return await c.patch(url, json={"email": fresh})
        if what == "bulk":
            return await c.post(
                "/api/admin/users/bulk-delete", json={"user_ids": [str(invitation_id)]}
            )
        return await c.delete(url)


async def _drop_account(realdb, account_id) -> None:
    async with realdb.control_sessionmaker()() as s:
        await s.execute(delete(User).where(User.id == account_id))
        await s.commit()


@pytest.mark.parametrize("who", ["caller", "invited"])
@pytest.mark.parametrize("what", ["roles", "address", "withdraw", "bulk"])
async def test_a_change_to_an_invitation_and_a_removal_both_finish(realdb, monkeypatch, what, who):
    """A removal holds the account, then the workspace, then the invitation
    that names it (the foreign key clears or deletes it). An acceptance by the
    invited person asks for the same three."""
    capture_outbox(monkeypatch)
    a, b = realdb.info("a"), realdb.info("b")
    assert (await _add(realdb, realdb.email("b", "cfo"))).status_code == 201
    invitation_id = await _pending(realdb, "a")
    await _set_by_somebody_else(realdb, invitation_id)
    account = a.users["admin"] if who == "caller" else b.users["cfo"]
    try:
        removal, answer = await _against_a_removal(
            realdb,
            lambda: _change(realdb, "a", invitation_id, what),
            account_id=account,
            org_id=a.org_id,
            invitation_id=invitation_id,
        )
        assert removal is None, removal
        assert not isinstance(answer, BaseException), answer
        assert answer.status_code == (204 if what == "withdraw" else 200), answer.text
        if what == "bulk":
            assert answer.json()["deleted"] == [str(invitation_id)]
    finally:
        await _drop_account(realdb, invitation_id)


@pytest.mark.parametrize("what", ["withdraw", "address", "bulk"])
async def test_ending_a_detached_clients_handover_and_its_acceptance_both_finish(
    realdb, monkeypatch, what
):
    """The owner's invitation: an acceptance holds the workspace ``FOR UPDATE``
    before the invitation, so whoever withdraws it does too."""
    capture_outbox(monkeypatch)
    b = realdb.info("b")
    async with _b_child_of_a(realdb, provisioned=True):
        await _strand(realdb, b.org_id)
        named = await _name_owner(realdb, b.org_id, realdb.email("a", "ap_clerk"))
        if named.status_code != 200:  # the partner's own staff are refused
            async with realdb.control_sessionmaker()() as s:
                s.add(
                    MembershipInvitation(
                        organization_id=b.org_id,
                        email=realdb.email("a", "ap_clerk"),
                        invited_user_id=realdb.info("a").users["ap_clerk"],
                        full_name="Client Owner",
                        role_ids=[],
                        token_hash=uuid.uuid4().hex,
                        via="admin",
                        invited_by_id=realdb.info("a").users["admin"],
                        expires_at=datetime.now(UTC) + timedelta(days=1),
                        makes_owner=True,
                    )
                )
                await s.execute(
                    update(Organization)
                    .where(Organization.id == b.org_id)
                    .values(owner_handover_email=realdb.email("a", "ap_clerk"))
                )
                await s.commit()
    invitation_id = await _pending(realdb, "b")
    try:
        removal, answer = await _against_a_removal(
            realdb,
            lambda: _change(realdb, "b", invitation_id, what),
            account_id=realdb.info("a").users["ap_clerk"],
            org_id=b.org_id,
            invitation_id=invitation_id,
        )
        assert removal is None, removal
        assert not isinstance(answer, BaseException), answer
        assert answer.status_code == (204 if what == "withdraw" else 200), answer.text
        async with realdb.control_sessionmaker()() as s:
            org = await s.get(Organization, b.org_id)
            assert org.owner_handover_email is None
    finally:
        await _drop_account(realdb, invitation_id)


@pytest.mark.parametrize("meanwhile", ["accepted", "edited"])
async def test_an_invitation_changed_during_the_step_up_is_read_again(
    realdb, monkeypatch, meanwhile
):
    capture_outbox(monkeypatch)
    a = realdb.info("a")
    assert (await _add(realdb, realdb.email("b", "cfo"))).status_code == 201
    invitation_id = await _pending(realdb, "a")

    async def _someone_else():
        now = datetime.now(UTC)
        values = {"accepted_at": now} if meanwhile == "accepted" else {"full_name": "Edited"}
        async with realdb.control_sessionmaker()() as s:
            await s.execute(
                update(MembershipInvitation)
                .where(MembershipInvitation.id == invitation_id)
                .values(**values)
            )
            await s.commit()

    _committing_step_up(monkeypatch, admin_api, "require_sensitive_step_up", _someone_else)
    r = await _change(realdb, "a", invitation_id, "roles")
    async with realdb.control_sessionmaker()() as s:
        row = await s.get(MembershipInvitation, invitation_id)
        granted = [role.name for role in await membership_invitations.invited_roles(s, row)]
    if meanwhile == "accepted":
        assert r.status_code == 404, r.text
        assert granted == ["ap_clerk"]
    else:
        assert r.status_code == 200, r.text
        assert r.json()["full_name"] == "Edited"
        assert granted == ["ap_manager"]
    assert row.organization_id == a.org_id


async def test_a_gated_role_taken_off_meanwhile_needs_the_step_up_again(realdb, monkeypatch):
    """Re-saving a role it holds asks for nothing; once somebody has taken the
    role off, the same request would grant it."""
    capture_outbox(monkeypatch)
    assert (await _add(realdb, realdb.email("b", "cfo"), role="ap_manager")).status_code == 201
    invitation_id = await _pending(realdb, "a")
    hold = admin_api._hold_invitation

    async def _taken_off_first(db, invitation, **kwargs):
        async with realdb.control_sessionmaker()() as s:
            clerk = (
                await s.execute(
                    select(Role.id).where(Role.name == "ap_clerk", Role.organization_id.is_(None))
                )
            ).scalar_one()
            await s.execute(
                update(MembershipInvitation)
                .where(MembershipInvitation.id == invitation_id)
                .values(role_ids=[str(clerk)])
            )
            await s.commit()
        return await hold(db, invitation, **kwargs)

    monkeypatch.setattr(admin_api, "_hold_invitation", _taken_off_first)
    r = await _change(realdb, "a", invitation_id, "roles")
    assert r.status_code == 403, r.text
    assert r.json()["detail"]["code"] == "sensitive_step_up_required"

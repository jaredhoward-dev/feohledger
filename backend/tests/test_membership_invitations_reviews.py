# ruff: noqa: F811, F841 -- shared fixtures imported from test_membership_invitations; a, b named for symmetry
"""#614 Phase 3 hardening from the four reviews of #839 (decisions §703).

Partner offboarding, the accept/detach ordering, who chose an invitation's
roles, how the current partner link was made, account-bound invitations,
links on the platform host, the shared budget on SCIM and SSO, repeat adds,
declining, leaving, and the first factor on a shared account. Reuses the
two-workspace helpers of ``test_membership_invitations.py``.
"""

from __future__ import annotations

import asyncio
import uuid
from contextlib import asynccontextmanager

import pytest
from sqlalchemy import select, text, update
from sqlalchemy.exc import DBAPIError

from app.models.api_key import ApiKey
from app.models.membership import Membership
from app.models.membership_invitation import MembershipInvitation
from app.models.organization import Organization
from app.models.user import User
from tests.set_password_mail import capture_outbox
from tests.test_membership_invitations import (  # noqa: F401 — fixtures
    PASSWORD,
    _accept_token,
    _audit_actions,
    _b_child_of_a,
    _home_token,
    _invite,
    _join,
    _membership,
    _partner_invite,
    _scim_client,
    _scim_token,
    _token_client,
    cleanup,
    links,
    session_redis,
)

pytestmark = pytest.mark.asyncio


async def _staff_joins_child(realdb, sent, role="ap_clerk", *, user_role="ap_clerk"):
    """a's member joins b through a partner invitation; returns its id."""
    assert (await _partner_invite(realdb, user_role, [role])).status_code == 201
    session = await _home_token(realdb, "a", user_role)
    async with _token_client(realdb, "a", session) as c:
        r = await c.post("/api/auth/invitations/accept", json={"token": _accept_token(sent[-1])})
        assert r.status_code == 200, r.text
    return realdb.info("a").users[user_role]


async def _child_login(realdb, user_key_role="ap_clerk"):
    async with realdb.client(key="b", role=None) as c:
        r = await c.post(
            "/api/auth/login",
            json={"email": realdb.email("a", user_key_role), "password": PASSWORD},
        )
        assert r.status_code == 200, r.text
        return r.json()["access_token"]


# --- Partner offboarding (admin B1, money-path 2, fraudster M2) -------------


@pytest.mark.parametrize("how", ["delete", "deactivate", "bulk", "scim", "erase"])
async def test_removing_a_staffer_from_the_partner_ends_their_client_access(
    realdb, monkeypatch, links, session_redis, cleanup, how
):
    sent = capture_outbox(monkeypatch)
    a, b = realdb.info("a"), realdb.info("b")
    async with _b_child_of_a(realdb, provisioned=True):
        staffer = await _staff_joins_child(realdb, sent, role="cfo")
        in_child = await _child_login(realdb)
        async with realdb.control_sessionmaker()() as s:
            key = ApiKey(
                id=uuid.uuid4(),
                organization_id=b.org_id,
                name="minted by staff",
                key_prefix="feoh_test_x",
                key_hash="0" * 64,
                created_by_id=staffer,
            )
            s.add(key)
            await s.commit()
        before = await _audit_actions(realdb, "b", "partner.members_ended")
        if how == "scim":
            token = await _scim_token(realdb, "a")
            async with _scim_client(realdb, token) as c:
                r = await c.delete(f"/api/scim/v2/Users/{staffer}")
                assert r.status_code == 204, r.text
        else:
            async with realdb.client(key="a", role="admin") as c:
                if how == "delete":
                    r = await c.delete(f"/api/admin/users/{staffer}")
                    assert r.status_code == 204, r.text
                elif how == "erase":
                    # The partner's data-subject erasure of its staffer: the
                    # account is the child's too, so this erases the partner's
                    # membership, and ends what it brought them into.
                    r = await c.post(
                        "/api/privacy/erasure",
                        json={"subject_type": "user", "identifier": str(staffer), "confirm": True},
                    )
                    assert r.status_code == 200, r.text
                    assert await _membership(realdb, staffer, a.org_id) is None
                elif how == "bulk":
                    r = await c.post(
                        "/api/admin/users/bulk-delete", json={"user_ids": [str(staffer)]}
                    )
                    assert r.json()["deleted"] == [str(staffer)], r.text
                else:
                    r = await c.patch(f"/api/admin/users/{staffer}", json={"is_active": False})
                    assert r.status_code == 200, r.text
        assert not (await _membership(realdb, staffer, b.org_id)).is_active
        async with _token_client(realdb, "b", in_child) as c:
            assert (await c.get("/api/auth/me")).status_code == 401
        assert await _audit_actions(realdb, "b", "partner.members_ended") == before + 1
        async with realdb.control_sessionmaker()() as s:
            assert (await s.get(ApiKey, key.id)).revoked_at is not None
            await s.delete(await s.get(ApiKey, key.id))
            await s.commit()
    if how in ("delete", "bulk", "erase"):
        # The harness clerk's home membership comes back with the cleanup.
        pass


# --- Accept vs detach (money-path 1, fraudster M1, security M2) -------------


async def _wait_until_something_waits_on_a_lock(realdb, timeout: float = 15.0) -> None:
    """Return once a backend in this database is waiting on a row lock."""
    loop = asyncio.get_running_loop()
    deadline = loop.time() + timeout
    while True:
        async with realdb.control_sessionmaker()() as s:
            waiting = (
                await s.execute(
                    text(
                        "SELECT count(*) FROM pg_stat_activity "
                        "WHERE datname = current_database() AND wait_event_type = 'Lock'"
                    )
                )
            ).scalar_one()
        if waiting:
            return
        assert loop.time() < deadline, "nothing blocked on the held lock"
        await asyncio.sleep(0.05)


async def _wait_until_blocked_by(
    realdb, holder_pid: int, *, count: int = 1, timeout: float = 15.0
) -> None:
    """Return once ``count`` backends wait on the HOLDER's lock specifically
    (``pg_blocking_pids``, followed through the queue: a second waiter on a
    row waits on the first waiter's tuple lock), not merely on some lock
    somewhere in the database. A request that took another lock first, or
    none, never satisfies it (money-path review MD)."""
    loop = asyncio.get_running_loop()
    deadline = loop.time() + timeout
    while True:
        async with realdb.control_sessionmaker()() as s:
            rows = (
                await s.execute(
                    text(
                        "SELECT pid, pg_blocking_pids(pid) FROM pg_stat_activity "
                        "WHERE datname = current_database() AND wait_event_type = 'Lock'"
                    )
                )
            ).all()
        blockers = {pid: set(by) for pid, by in rows}
        behind: set[int] = set()
        frontier = {holder_pid}
        while frontier:
            frontier = {p for p, by in blockers.items() if by & frontier and p not in behind}
            behind |= frontier
        if len(behind) >= count:
            return
        assert loop.time() < deadline, f"{len(behind)} of {count} backends behind the held row"
        await asyncio.sleep(0.05)


async def _is_row_locked(realdb, table: str, row_id) -> bool:
    """Whether another transaction holds a lock on ``table``'s row: a NOWAIT
    `FOR UPDATE` from a fresh session fails then (it conflicts with a shared
    lock too)."""
    async with realdb.control_sessionmaker()() as s:
        try:
            await s.execute(
                text(f"SELECT 1 FROM {table} WHERE id = :id FOR UPDATE NOWAIT"),
                {"id": row_id},
            )
        except DBAPIError:
            return True
        finally:
            await s.rollback()
    return False


@asynccontextmanager
async def _holding_row(realdb, table: str, row_id):
    """Hold ``table``'s row FOR UPDATE in a separate session until the block
    exits: the lock the other side of a race takes first."""
    holder = realdb.control_sessionmaker()()
    try:
        await holder.execute(
            text(f"SELECT 1 FROM {table} WHERE id = :id FOR UPDATE"), {"id": row_id}
        )
        # The holder's backend pid, for `_wait_until_blocked_by`.
        yield (await holder.execute(text("SELECT pg_backend_pid()"))).scalar_one()
    finally:
        await holder.rollback()
        await holder.close()


async def _accept_task(realdb, key: str, role: str, token: str):
    session = await _home_token(realdb, key, role)

    async def _go():
        async with _token_client(realdb, key, session) as c:
            return await c.post("/api/auth/invitations/accept", json={"token": token})

    return asyncio.create_task(_go())


async def test_an_acceptance_waits_for_a_detach_before_it_touches_the_invitation(
    realdb, monkeypatch, links, cleanup
):
    """A detach holds the client workspace's row while it withdraws and ends:
    an acceptance of a partner invitation waits for that row (shared) before
    it locks the invitation, so it never writes a membership the detach did
    not see."""
    sent = capture_outbox(monkeypatch)
    a, b = realdb.info("a"), realdb.info("b")
    async with _b_child_of_a(realdb, provisioned=True):
        invited = await _partner_invite(realdb, "ap_clerk", ["cfo"])
        assert invited.status_code == 201
        inv_id = invited.json()["invitation_id"]
        async with _holding_row(realdb, "organizations", b.org_id) as holder:
            task = await _accept_task(realdb, "a", "ap_clerk", _accept_token(sent[-1]))
            await _wait_until_blocked_by(realdb, holder)
            assert not task.done()
            assert not await _is_row_locked(realdb, "membership_invitations", inv_id)
        r = await task
        assert r.status_code == 200, r.text
        # And a detach then ends it.
        async with realdb.client(key="a", role="admin") as c:
            assert (await c.delete(f"/api/partner/children/{b.org_id}")).status_code == 200
    joined = await _membership(realdb, a.users["ap_clerk"], b.org_id)
    assert joined is None or not joined.is_active


async def test_an_acceptance_takes_the_account_row_before_anything_else(
    realdb, monkeypatch, links, cleanup
):
    """Every removal of a person (delete, bulk delete, deactivation, leave,
    SCIM) takes their account row first; an acceptance does too, before the
    workspace row and the invitation, so the two never hold each other's
    next lock (money-path re-review B)."""
    sent = capture_outbox(monkeypatch)
    a, b = realdb.info("a"), realdb.info("b")
    staffer = a.users["ap_clerk"]
    async with _b_child_of_a(realdb, provisioned=True):
        invited = await _partner_invite(realdb, "ap_clerk", ["ap_clerk"])
        inv_id = invited.json()["invitation_id"]
        async with _holding_row(realdb, "users", staffer) as holder:
            task = await _accept_task(realdb, "a", "ap_clerk", _accept_token(sent[-1]))
            await _wait_until_blocked_by(realdb, holder)
            assert not task.done()
            # Blocked on the account, holding neither of the later locks.
            assert not await _is_row_locked(realdb, "membership_invitations", inv_id)
            assert not await _is_row_locked(realdb, "organizations", b.org_id)
        assert (await task).status_code == 200


@pytest.mark.parametrize("how", ["deactivate", "delete"])
async def test_a_removal_takes_the_account_row_before_the_workspace_row(
    realdb, monkeypatch, links, session_redis, cleanup, how
):
    """The other half of the one lock order: a deactivation and a delete wait
    for the person's account row before they lock the workspace row (the
    last-admin guard's)."""
    capture_outbox(monkeypatch)
    a = realdb.info("a")
    async with realdb.client(key="a", role="admin") as c:
        made = await c.post(
            "/api/admin/users",
            json={
                "email": f"order-{uuid.uuid4().hex[:8]}@example.test",
                "full_name": "Lock Order",
                "role_names": ["ap_clerk"],
            },
        )
        assert made.status_code == 201, made.text
        target = made.json()["id"]

        async def _remove():
            if how == "delete":
                return await c.delete(f"/api/admin/users/{target}")
            return await c.patch(f"/api/admin/users/{target}", json={"is_active": False})

        async with _holding_row(realdb, "users", uuid.UUID(target)) as holder:
            task = asyncio.create_task(_remove())
            await _wait_until_blocked_by(realdb, holder)
            assert not task.done()
            assert not await _is_row_locked(realdb, "organizations", a.org_id)
        r = await task
        assert r.status_code in (200, 204), r.text
        if how == "deactivate":
            assert (await c.delete(f"/api/admin/users/{target}")).status_code == 204


async def test_deactivating_a_staffer_while_they_accept_leaves_them_nothing(
    realdb, monkeypatch, links, session_redis, cleanup
):
    """Both sides queue on the staffer's account row; whichever goes first,
    the staffer ends with no active membership in the client: an acceptance
    after the deactivation is refused (no longer the partner's staff), and a
    deactivation after the acceptance ends what it wrote."""
    sent = capture_outbox(monkeypatch)
    a, b = realdb.info("a"), realdb.info("b")
    staffer = a.users["ap_clerk"]
    async with _b_child_of_a(realdb, provisioned=True):
        assert (await _partner_invite(realdb, "ap_clerk", ["cfo"])).status_code == 201
        token = _accept_token(sent[-1])
        async with realdb.client(key="a", role="admin") as c:
            async with _holding_row(realdb, "users", staffer) as holder:
                accept = await _accept_task(realdb, "a", "ap_clerk", token)
                deactivate = asyncio.create_task(
                    c.patch(f"/api/admin/users/{staffer}", json={"is_active": False})
                )
                # BOTH wait on the staffer's account row itself: each takes it
                # before anything else, so neither runs ahead of the other.
                await _wait_until_blocked_by(realdb, holder, count=2)
            accepted, deactivated = await asyncio.gather(accept, deactivate)
            assert deactivated.status_code == 200, deactivated.text
            assert accepted.status_code in (200, 410), accepted.text
            joined = await _membership(realdb, staffer, b.org_id)
            assert joined is None or not joined.is_active
            assert (
                await c.patch(f"/api/admin/users/{staffer}", json={"is_active": True})
            ).status_code == 200


# --- Who chose the roles (money-path 3) --------------------------------------


async def test_acceptance_re_checks_whoever_last_set_the_roles(realdb, monkeypatch, links, cleanup):
    sent = capture_outbox(monkeypatch)
    a, b = realdb.info("a"), realdb.info("b")
    resp = await _invite(realdb, roles=["ap_clerk"])
    row_id = resp.json()["id"]
    # a's CFO cannot grant roles at all; b's... use a second admin of a: the
    # harness has one admin, so the editor here is a's admin and the stored
    # chooser is checked against them.
    async with realdb.client(key="a", role="admin") as c:
        assert (
            await c.patch(f"/api/admin/users/{row_id}", json={"role_names": ["ap_manager"]})
        ).status_code == 200
    async with realdb.control_sessionmaker()() as s:
        inv = await s.get(MembershipInvitation, uuid.UUID(row_id))
        assert inv.roles_set_by_id == a.users["admin"]
        # The chooser recorded is a member of the workspace; a chooser who is
        # not (here: b's admin) fails the re-check.
        inv.roles_set_by_id = b.users["admin"]
        await s.commit()
    session = await _home_token(realdb, "b", "ap_clerk")
    async with _token_client(realdb, "b", session) as c:
        r = await c.post("/api/auth/invitations/accept", json={"token": _accept_token(sent[-1])})
    assert r.status_code == 410
    assert await _membership(realdb, b.users["ap_clerk"], a.org_id) is None


async def test_deleting_whoever_edited_the_roles_refuses_the_acceptance(
    realdb, monkeypatch, links, cleanup
):
    """The editor's account deleted (`roles_set_by_id` set NULL): the edited
    roles had only the editor's authority, so acceptance refuses rather than
    falling back to the original inviter's (money-path re-review C)."""
    sent = capture_outbox(monkeypatch)
    a, b = realdb.info("a"), realdb.info("b")
    resp = await _invite(realdb, roles=["ap_clerk"])
    row_id = resp.json()["id"]
    editor_id = uuid.uuid4()
    async with realdb.control_sessionmaker()() as s:
        s.add(
            User(
                id=editor_id,
                email=f"editor-{editor_id.hex[:8]}@example.test",
                full_name="Editor",
                hashed_password=None,
                organization_id=a.org_id,
                must_change_password=False,
            )
        )
        await s.flush()
        inv = await s.get(MembershipInvitation, uuid.UUID(row_id))
        inv.roles_set_by_id = editor_id  # as an edit by that person records
        await s.commit()
    async with realdb.control_sessionmaker()() as s:
        await s.delete(await s.get(User, editor_id))
        await s.commit()
    async with realdb.control_sessionmaker()() as s:
        inv = await s.get(MembershipInvitation, uuid.UUID(row_id))
        assert inv.roles_set_by_id is None
        assert inv.invited_by_id == a.users["admin"]  # the fallback that is refused
    session = await _home_token(realdb, "b", "ap_clerk")
    async with _token_client(realdb, "b", session) as c:
        r = await c.post("/api/auth/invitations/accept", json={"token": _accept_token(sent[-1])})
    assert r.status_code == 410
    assert await _membership(realdb, b.users["ap_clerk"], a.org_id) is None


# --- How the current link was made (money-path 4) ----------------------------


async def test_a_child_re_attached_by_code_does_not_restore_money_roles(
    realdb, monkeypatch, links, cleanup
):
    capture_outbox(monkeypatch)
    a, b = realdb.info("a"), realdb.info("b")
    async with _b_child_of_a(realdb, provisioned=True):
        # Created by a, then detached and re-attached by link code: the
        # current link is an attach, even though a created it.
        async with realdb.control_sessionmaker()() as s:
            await s.execute(
                update(Organization)
                .where(Organization.id == b.org_id)
                .values(partner_link_via="attach")
            )
            await s.commit()
        r = await _partner_invite(realdb, "ap_clerk", ["cfo"])
        assert r.status_code == 403
        assert r.json()["detail"]["code"] == "partner_role_needs_child_admin"


# --- Permissions per workspace (money-path 5) --------------------------------


async def test_money_permissions_come_from_the_workspace_acted_in(
    realdb, monkeypatch, links, session_redis, cleanup
):
    """a's ADMIN joins b as a clerk: in b no money permission is held and a
    payment-execute route refuses; in a they still hold them."""
    sent = capture_outbox(monkeypatch)
    a, b = realdb.info("a"), realdb.info("b")
    async with _b_child_of_a(realdb):
        await _staff_joins_child(realdb, sent, user_role="admin")
        in_b = await _child_login(realdb, "admin")
    async with _token_client(realdb, "b", in_b) as c:
        me = (await c.get("/api/auth/me")).json()
        assert "payment.execute" not in me["permissions"]
        assert "payment_run.approve" not in me["permissions"]
        r = await c.post(f"/api/payments/runs/{uuid.uuid4()}/approve", json={})
        assert r.status_code == 403
    async with realdb.client(key="a", role=None) as c:
        login = await c.post(
            "/api/auth/login", json={"email": realdb.email("a", "admin"), "password": PASSWORD}
        )
        c.headers["Authorization"] = f"Bearer {login.json()['access_token']}"
        me_a = (await c.get("/api/auth/me")).json()
    assert "payment.execute" in me_a["permissions"]


# --- Detach ends only partner-held memberships (money-path 6) ----------------


async def test_a_no_op_acceptance_does_not_make_a_member_partner_held(
    realdb, monkeypatch, links, session_redis, cleanup
):
    sent = capture_outbox(monkeypatch)
    a, b = realdb.info("a"), realdb.info("b")
    async with _b_child_of_a(realdb):
        assert (await _partner_invite(realdb, "ap_clerk", ["ap_clerk"])).status_code == 201
        token = _accept_token(sent[-1])
        await _join(realdb, a.users["ap_clerk"], b.org_id)  # b adds them itself
        session = await _home_token(realdb, "a", "ap_clerk")
        async with _token_client(realdb, "a", session) as c:
            r = await c.post("/api/auth/invitations/accept", json={"token": token})
            assert r.status_code == 200
        async with realdb.client(key="a", role="admin") as c:
            r = await c.delete(f"/api/partner/children/{b.org_id}")
            assert r.status_code == 200 and r.json()["members_ended"] == 0
    assert (await _membership(realdb, a.users["ap_clerk"], b.org_id)).is_active


async def test_a_second_detach_does_not_re_end_someone_the_child_kept(
    realdb, monkeypatch, links, session_redis, cleanup
):
    sent = capture_outbox(monkeypatch)
    a, b = realdb.info("a"), realdb.info("b")
    async with _b_child_of_a(realdb):
        staffer = await _staff_joins_child(realdb, sent)
        async with realdb.client(key="a", role="admin") as c:
            assert (await c.delete(f"/api/partner/children/{b.org_id}")).json()[
                "members_ended"
            ] == 1
    # The child reactivates them as its own; the partner attaches and detaches
    # again: they stay.
    async with realdb.client(key="b", role="admin") as c:
        assert (
            await c.patch(f"/api/admin/users/{staffer}", json={"is_active": True})
        ).status_code == 200
    async with _b_child_of_a(realdb):
        async with realdb.client(key="a", role="admin") as c:
            assert (await c.delete(f"/api/partner/children/{b.org_id}")).json()[
                "members_ended"
            ] == 0
    assert (await _membership(realdb, staffer, b.org_id)).is_active


# --- Re-invites after a detach or a child's removal (admin B3, fraudster L6) -


async def test_partner_re_invite_after_detach_works_but_not_after_the_childs_removal(
    realdb, monkeypatch, links, session_redis, cleanup
):
    sent = capture_outbox(monkeypatch)
    a, b = realdb.info("a"), realdb.info("b")
    async with _b_child_of_a(realdb):
        staffer = await _staff_joins_child(realdb, sent)
        async with realdb.client(key="a", role="admin") as c:
            await c.delete(f"/api/partner/children/{b.org_id}")
    async with _b_child_of_a(realdb):
        # Ended by the detach: the partner may invite them back, and
        # accepting brings the membership back.
        await _staff_joins_child(realdb, sent)
        assert (await _membership(realdb, staffer, b.org_id)).is_active
        # The child removes them itself: the partner cannot bring them back.
        async with realdb.client(key="b", role="admin") as c:
            assert (
                await c.patch(f"/api/admin/users/{staffer}", json={"is_active": False})
            ).status_code == 200
        r = await _partner_invite(realdb, "ap_clerk", ["ap_clerk"])
        assert r.status_code == 409
        assert r.json()["detail"]["code"] == "partner_member_removed_by_workspace"


# --- Detach's last-admin rule (admin B5) -------------------------------------


async def test_a_detach_is_refused_only_for_the_childs_last_independent_admin(
    realdb, monkeypatch, links, session_redis, cleanup
):
    sent = capture_outbox(monkeypatch)
    a, b = realdb.info("a"), realdb.info("b")
    async with realdb.control_sessionmaker()() as s:
        await s.execute(
            update(Membership)
            .where(Membership.user_id == b.users["admin"], Membership.organization_id == b.org_id)
            .values(is_active=False)
        )
        await s.commit()
    try:
        async with _b_child_of_a(realdb):
            await _staff_joins_child(realdb, sent)  # a clerk, not an admin
            async with realdb.client(key="a", role="admin") as c:
                r = await c.delete(f"/api/partner/children/{b.org_id}")
            # The child has no admin to protect: clerks leaving is no reason
            # to refuse.
            assert r.status_code == 200, r.text
    finally:
        async with realdb.control_sessionmaker()() as s:
            await s.execute(
                update(Membership)
                .where(
                    Membership.user_id == b.users["admin"], Membership.organization_id == b.org_id
                )
                .values(is_active=True)
            )
            await s.commit()


# --- Repeat add (fraudster H1) -----------------------------------------------


async def test_adding_the_same_address_twice_answers_alike_for_both_kinds(
    realdb, monkeypatch, links, cleanup
):
    capture_outbox(monkeypatch)
    fresh = f"twice-{uuid.uuid4().hex[:8]}@example.test"
    held = realdb.email("b", "ap_clerk")
    answers = []
    async with realdb.client(key="a", role="admin") as c:
        for email in (fresh, held):
            body = {"email": email, "full_name": "Twice", "role_names": ["ap_clerk"]}
            first = await c.post("/api/admin/users", json=body)
            second = await c.post("/api/admin/users", json=body)
            answers.append((first.status_code, second.status_code, second.json()))
            await c.delete(f"/api/admin/users/{first.json()['id']}")
    assert answers[0] == answers[1]
    assert answers[0][:2] == (201, 409)


# --- Shared budget on SCIM and SSO (fraudster M3, security M5) ---------------


@pytest.mark.plan("scale")
async def test_scim_create_spends_and_honours_the_workspace_budget(
    realdb, monkeypatch, session_redis, cleanup
):
    from app.config import settings as app_settings
    from app.services import email_budget

    monkeypatch.setattr(app_settings, "rate_limit_enabled", True)
    monkeypatch.setattr(email_budget, "LIMIT", 1)
    token = await _scim_token(realdb, "a")
    body = {"schemas": ["urn:ietf:params:scim:schemas:core:2.0:User"], "emails": []}
    async with _scim_client(realdb, token) as c:
        taken = await c.post(
            "/api/scim/v2/Users", json={**body, "userName": realdb.email("b", "admin")}
        )
        assert taken.status_code == 409
        free = await c.post(
            "/api/scim/v2/Users",
            json={**body, "userName": f"free-{uuid.uuid4().hex[:8]}@example.test"},
        )
        assert free.status_code == 429


async def test_sso_provisioning_spends_and_honours_the_workspace_budget(
    realdb, monkeypatch, session_redis, cleanup
):
    from app.config import settings as app_settings
    from app.services import email_budget
    from app.services.identity_provisioning import EmailInOtherWorkspace, jit_provision

    monkeypatch.setattr(app_settings, "rate_limit_enabled", True)
    monkeypatch.setattr(email_budget, "LIMIT", 1)
    a = realdb.info("a")
    async with realdb.control_sessionmaker()() as s:
        org_a = await s.get(Organization, a.org_id)
        with pytest.raises(EmailInOtherWorkspace):
            await jit_provision(s, org_a, realdb.email("b", "admin"), "sub-1", "oidc", {})
        await s.rollback()
        org_a = await s.get(Organization, a.org_id)
        free = f"free-{uuid.uuid4().hex[:8]}@example.test"
        with pytest.raises(EmailInOtherWorkspace):
            await jit_provision(s, org_a, free, "sub-2", "oidc", {})
        await s.rollback()
    async with realdb.control_sessionmaker()() as s:
        assert (
            await s.execute(select(User).where(User.email == free))
        ).scalar_one_or_none() is None


# --- Links on the platform host (fraudster M4, security H1) ------------------


async def test_mailed_links_use_the_platform_host_not_a_workspace_url(
    realdb, monkeypatch, links, cleanup
):
    sent = capture_outbox(monkeypatch)
    b = realdb.info("b")
    async with realdb.control_sessionmaker()() as s:
        org_b = await s.get(Organization, b.org_id)
        saved = dict(org_b.settings or {})
        org_b.settings = {
            **saved,
            "brand": {
                "tenant_url_template": "https://elsewhere.example",
                "tenant_url_template_operator_set": True,
            },
        }
        await s.commit()
    try:
        assert (await _invite(realdb)).status_code == 201
        body = sent[-1].body_text
        assert f"https://{b.slug}.feohledger.test/invitations/accept?token=" in body
        assert "elsewhere.example" not in body
    finally:
        async with realdb.control_sessionmaker()() as s:
            org_b = await s.get(Organization, b.org_id)
            org_b.settings = saved
            await s.commit()


# --- Declining and leaving (fraudster L1) ------------------------------------


async def test_the_invitee_can_decline(realdb, monkeypatch, links, cleanup):
    sent = capture_outbox(monkeypatch)
    resp = await _invite(realdb)
    token = _accept_token(sent[-1])
    session = await _home_token(realdb, "b", "ap_clerk")
    async with _token_client(realdb, "b", session) as c:
        assert (
            await c.post("/api/auth/invitations/decline", json={"token": token})
        ).status_code == 204
        assert (
            await c.post("/api/auth/invitations/accept", json={"token": token})
        ).status_code == 410
    async with realdb.control_sessionmaker()() as s:
        assert (await s.get(MembershipInvitation, uuid.UUID(resp.json()["id"]))).revoked_at


async def test_a_member_can_leave_a_workspace_but_not_their_only_one(
    realdb, session_redis, cleanup
):
    a, b = realdb.info("a"), realdb.info("b")
    user_id = b.users["ap_clerk"]
    only = await _home_token(realdb, "b", "ap_clerk")
    async with _token_client(realdb, "b", only) as c:
        r = await c.post("/api/auth/memberships/leave", json={"step_up": {"password": PASSWORD}})
        assert r.status_code == 409
        assert r.json()["detail"]["code"] == "membership_leave_only_workspace"
    mid = await _join(realdb, user_id, a.org_id)
    from app.api.deps import create_access_token

    in_a = create_access_token(user_id, a.org_id, mid)
    async with _token_client(realdb, "a", in_a) as c:
        left = await c.post("/api/auth/memberships/leave", json={"step_up": {"password": PASSWORD}})
        assert left.status_code == 204
    assert await _membership(realdb, user_id, a.org_id) is None
    assert (await _membership(realdb, user_id, b.org_id)).is_active


async def test_a_leave_refused_for_the_last_admin_or_an_unrecorded_trail_is_coded(
    realdb, session_redis, cleanup, monkeypatch
):
    """The profile page's Leave this workspace states every refusal in the
    reader's language, so the last-admin guard and the audit failure are coded
    like the others; neither ends the membership."""
    import app.api.memberships as memberships_api
    from app.services.admin_lockout import LastAdminLockout

    a = realdb.info("a")
    user_id = realdb.info("b").users["ap_clerk"]
    mid = await _join(realdb, user_id, a.org_id)
    from app.api.deps import create_access_token

    in_a = create_access_token(user_id, a.org_id, mid)

    async def last_admin(*args, **kwargs):
        raise LastAdminLockout()

    monkeypatch.setattr(memberships_api, "guard_against_last_admin_lockout", last_admin)
    async with _token_client(realdb, "a", in_a) as c:
        r = await c.post("/api/auth/memberships/leave", json={"step_up": {"password": PASSWORD}})
    assert r.status_code == 409, r.text
    assert r.json()["detail"]["code"] == "membership_leave_last_admin"
    assert await _membership(realdb, user_id, a.org_id) is not None

    async def passes(*args, **kwargs):
        return None

    async def unrecorded(*args, **kwargs):
        raise RuntimeError("audit down")

    monkeypatch.setattr(memberships_api, "guard_against_last_admin_lockout", passes)
    monkeypatch.setattr(memberships_api, "record_auth_audit_or_raise", unrecorded)
    async with _token_client(realdb, "a", in_a) as c:
        r = await c.post("/api/auth/memberships/leave", json={"step_up": {"password": PASSWORD}})
    assert r.status_code == 503, r.text
    assert r.json()["detail"]["code"] == "membership_leave_unrecorded"
    assert await _membership(realdb, user_id, a.org_id) is not None


# --- Account-bound invitations (security L2) ---------------------------------


async def test_an_invitation_is_bound_to_the_account_it_was_sent_to(
    realdb, monkeypatch, links, cleanup
):
    sent = capture_outbox(monkeypatch)
    b = realdb.info("b")
    resp = await _invite(realdb)
    async with realdb.control_sessionmaker()() as s:
        inv = await s.get(MembershipInvitation, uuid.UUID(resp.json()["id"]))
        assert inv.invited_user_id == b.users["ap_clerk"]
        inv.invited_user_id = b.users["admin"]  # as if the address now named another
        await s.commit()
    session = await _home_token(realdb, "b", "ap_clerk")
    async with _token_client(realdb, "b", session) as c:
        r = await c.post("/api/auth/invitations/accept", json={"token": _accept_token(sent[-1])})
    assert r.status_code == 410


# --- Partner provision with an existing address (fraudster L4) ---------------
#
# No longer refused: the staffer is the interim owner and the client owner is
# invited (decisions §703, Owner model); `test_workspace_owner.py` covers it.


# --- A first factor on a shared account (security M3) ------------------------


async def test_a_first_factor_on_a_shared_account_needs_the_password(realdb, monkeypatch, cleanup):
    from app.config import settings as app_settings

    monkeypatch.setattr(app_settings, "mfa_enabled", True)
    a, b = realdb.info("a"), realdb.info("b")
    mid = await _join(realdb, b.users["ap_clerk"], a.org_id)
    from app.api.deps import create_access_token

    in_a = create_access_token(b.users["ap_clerk"], a.org_id, mid)
    async with _token_client(realdb, "a", in_a) as c:
        bare = await c.post("/api/auth/mfa/enroll", json={})
        assert bare.status_code == 400, bare.text
        assert bare.json()["detail"]["code"] == "step_up_failed"
        ok = await c.post("/api/auth/mfa/enroll", json={"password": PASSWORD})
        assert ok.status_code == 200, ok.text


# --- One audit trail for both kinds of add (security M4) ---------------------


async def test_the_workspace_audit_trail_reads_alike_for_a_new_and_an_existing_address(
    realdb, monkeypatch, links, session_redis, cleanup
):
    """Add, change and remove write the same action, entity type and detail
    keys whether the address had an account elsewhere; which it was is kept
    in a `restricted` block the workspace's audit readers never return."""
    from datetime import date, timedelta

    from app.models.workflow import AuditLog

    capture_outbox(monkeypatch)
    fresh = f"alike-{uuid.uuid4().hex[:8]}@example.test"
    held = realdb.email("b", "ap_clerk")
    ids = []
    async with realdb.client(key="a", role="admin") as c:
        for email in (fresh, held):
            body = {"email": email, "full_name": "Alike", "role_names": ["ap_clerk"]}
            added = await c.post("/api/admin/users", json=body)
            assert added.status_code == 201, added.text
            row_id = added.json()["id"]
            ids.append(row_id)
            changed = await c.patch(
                f"/api/admin/users/{row_id}", json={"role_names": ["ap_manager"]}
            )
            assert changed.status_code == 200, changed.text
            assert (await c.post(f"/api/admin/users/{row_id}/reset-password")).status_code == 200
            assert (await c.delete(f"/api/admin/users/{row_id}")).status_code == 204

        today = date.today()
        export = await c.get(
            f"/api/audit/export?start={(today - timedelta(days=1)).isoformat()}"
            f"&end={(today + timedelta(days=1)).isoformat()}"
        )
    assert export.status_code == 200, export.text

    def shape(row_id):
        rows = [e for e in export.json() if e["entity_id"] == row_id]
        return [(e["action"], e["entity_type"], sorted(e["details"] or {})) for e in rows]

    assert shape(ids[0]) == shape(ids[1])
    assert [a for a, _t, _k in shape(ids[0])] == [
        "user.invited",
        "user.updated",
        "user.invitation_resent",
        "user.deleted",
    ]
    assert "restricted" not in export.text

    # The operator's copy keeps which it was.
    async with realdb.sessionmaker("a")() as s:
        kinds = {}
        for row_id in ids:
            row = (
                await s.execute(
                    select(AuditLog).where(
                        AuditLog.action == "user.invited",
                        AuditLog.entity_id == uuid.UUID(row_id),
                    )
                )
            ).scalar_one()
            kinds[row_id] = row.details["restricted"]["account"]
    assert kinds == {ids[0]: "new", ids[1]: "existing"}


async def _org_name(realdb, org_id) -> str:
    async with realdb.control_sessionmaker()() as s:
        return (await s.get(Organization, org_id)).name


# --- The partner's sent invitations (admin review U5) ------------------------


async def test_a_partner_lists_resends_and_withdraws_its_sent_invitations(
    realdb, monkeypatch, links, cleanup
):
    from datetime import UTC, datetime, timedelta

    sent = capture_outbox(monkeypatch)
    async with _b_child_of_a(realdb) as (a, b):
        invited = await _partner_invite(realdb, "ap_clerk", ["ap_clerk"])
        assert invited.status_code == 201, invited.text
        inv_id = invited.json()["invitation_id"]
        first_token = _accept_token(sent[-1])

        async with realdb.client(key="a", role="admin") as c:
            listed = await c.get("/api/partner/invitations")
        assert listed.status_code == 200, listed.text
        (row,) = [r for r in listed.json() if r["id"] == inv_id]
        assert row["child_id"] == str(b.org_id)
        assert row["role_names"] == ["ap_clerk"]
        assert row["expired"] is False

        # An expired one stays listed, marked, and a resend revives it.
        async with realdb.control_sessionmaker()() as s:
            await s.execute(
                update(MembershipInvitation)
                .where(MembershipInvitation.id == uuid.UUID(inv_id))
                .values(expires_at=datetime.now(UTC) - timedelta(hours=1))
            )
            await s.commit()
        async with realdb.client(key="a", role="admin") as c:
            listed = await c.get("/api/partner/invitations")
            assert [r["expired"] for r in listed.json() if r["id"] == inv_id] == [True]
            resent = await c.post(f"/api/partner/invitations/{inv_id}/resend")
        assert resent.status_code == 200, resent.text
        assert resent.json()["expired"] is False
        assert _accept_token(sent[-1]) != first_token

        # Not the child's admin's to use, and not another partner's.
        async with realdb.client(key="b", role="admin") as c:
            assert (await c.get("/api/partner/invitations")).status_code == 403
            assert (await c.delete(f"/api/partner/invitations/{inv_id}")).status_code == 403
        async with realdb.client(key="a", role="ap_manager") as c:
            assert (await c.get("/api/partner/invitations")).status_code == 403

        async with realdb.client(key="a", role="admin") as c:
            withdrawn = await c.delete(f"/api/partner/invitations/{inv_id}")
            assert withdrawn.status_code == 204
            again = await c.delete(f"/api/partner/invitations/{inv_id}")
            assert again.status_code == 404
            listed = await c.get("/api/partner/invitations")
        assert inv_id not in [r["id"] for r in listed.json()]
        async with realdb.control_sessionmaker()() as s:
            inv = await s.get(MembershipInvitation, uuid.UUID(inv_id))
            assert inv.revoked_at is not None
        assert await _audit_actions(realdb, "b", "user.invitation_revoked") >= 1
        assert await _audit_actions(realdb, "a", "partner.invitation_withdrawn") >= 1
        # The child's rows name the partner, for the audit view (admin review U3).
        from app.models.workflow import AuditLog

        partner_name = await _org_name(realdb, a.org_id)
        async with realdb.sessionmaker("b")() as s:
            for action in ("user.invited", "user.invitation_resent", "user.invitation_revoked"):
                row = (
                    await s.execute(
                        select(AuditLog)
                        .where(
                            AuditLog.action == action,
                            AuditLog.entity_id == uuid.UUID(inv_id),
                        )
                        .order_by(AuditLog.created_at.desc())
                        .limit(1)
                    )
                ).scalar_one()
                assert row.details["partner_name"] == partner_name, action


# --- What a detach would end, before the click (admin review U4) -------------


async def test_the_detach_preview_counts_what_the_detach_ends(
    realdb, monkeypatch, links, session_redis, cleanup
):
    capture_outbox(monkeypatch)
    async with _b_child_of_a(realdb) as (a, b):
        assert (await _partner_invite(realdb, "ap_clerk", ["ap_clerk"])).status_code == 201
        b_name = await _org_name(realdb, b.org_id)
        async with realdb.client(key="a", role="admin") as c:
            preview = await c.get(f"/api/partner/children/{b.org_id}/detach-preview")
            assert preview.status_code == 200, preview.text
            assert preview.json() == {
                "members_ending": 0,
                "members": [],
                "child_name": b_name,
                "invitations_pending": 1,
                "leaves_no_admin": False,
                # The harness's workspaces have no owner (no signup made
                # them), so the preview says the child has none.
                "leaves_no_owner": True,
                # Nobody named as owner either.
                "owner_pending": False,
            }
            # Read-only: nothing was withdrawn by asking.
            again = await c.get(f"/api/partner/children/{b.org_id}/detach-preview")
            assert again.json()["invitations_pending"] == 1
            # The same opaque 404 for a workspace this partner does not parent.
            other = await c.get(f"/api/partner/children/{uuid.uuid4()}/detach-preview")
            assert other.status_code == 404
            detached = await c.delete(f"/api/partner/children/{b.org_id}")
        assert detached.status_code == 200, detached.text
        assert detached.json() == {"members_ended": 0, "invitations_withdrawn": 1}


# --- The budget counts distinct addresses, atomically (security N1, N2) -----


def _budget_on(monkeypatch, limit: int) -> None:
    from app.api import admin as admin_api
    from app.config import settings as app_settings
    from app.services import email_budget

    monkeypatch.setattr(app_settings, "rate_limit_enabled", True)
    monkeypatch.setattr(email_budget, "LIMIT", limit)
    monkeypatch.setattr(admin_api, "EMAIL_COLLISION_LIMIT", limit)


async def _budget_count(org_id) -> int:
    from app.services import email_budget, rate_limit

    r = await rate_limit.get_redis()
    return len(await r.zrange(email_budget._key(org_id), 0, -1))


def _held(realdb) -> list[str]:
    return [realdb.email("b", role) for role in ("admin", "ap_manager", "ap_clerk", "cfo")]


async def test_admin_add_repeats_never_reach_the_limit_and_a_burst_cannot_pass_it(
    realdb, monkeypatch, links, cleanup
):
    from tests.test_membership_invitations import _withdraw_all

    capture_outbox(monkeypatch)
    _budget_on(monkeypatch, 1)
    a = realdb.info("a")
    held = _held(realdb)
    body = {"full_name": "Repeat", "role_names": ["ap_clerk"]}
    async with realdb.client(key="a", role="admin") as c:
        first = await c.post("/api/admin/users", json={**body, "email": held[0]})
        assert first.status_code == 201, first.text
        for _ in range(3):  # a manage-role holder repeating one address
            again = await c.post("/api/admin/users", json={**body, "email": held[0]})
            assert again.status_code == 409, again.text
        free = await c.post(
            "/api/admin/users",
            json={**body, "email": f"free-{uuid.uuid4().hex[:8]}@example.test"},
        )
        assert free.status_code == 429
    assert await _budget_count(a.org_id) == 1
    await _withdraw_all(realdb, a.org_id)

    _budget_on(monkeypatch, 2)
    async with realdb.client(key="a", role="admin") as c:
        answers = await asyncio.gather(
            *(c.post("/api/admin/users", json={**body, "email": e}) for e in held[1:])
        )
    codes = sorted(r.status_code for r in answers)
    assert codes == [201, 429, 429] or codes == [201, 201, 429], codes
    assert await _budget_count(a.org_id) <= 2
    await _withdraw_all(realdb, a.org_id)


async def test_an_add_refused_at_the_step_up_reserves_nothing(realdb, monkeypatch, cleanup):
    """And answers alike for a known and a new address, with the budget open
    or spent (decisions §884)."""
    from app.config import settings as app_settings
    from app.services import email_budget

    _budget_on(monkeypatch, 1)
    monkeypatch.setattr(app_settings, "mfa_enabled", True)
    reserved = []
    reserve = email_budget.reserve

    async def _seen(org_id, email, **kwargs):
        reserved.append(email)
        return await reserve(org_id, email, **kwargs)

    monkeypatch.setattr(email_budget, "reserve", _seen)
    a = realdb.info("a")
    answers = []
    async with realdb.client(key="a", role="admin") as c:
        for _ in range(2):
            for email in (_held(realdb)[0], f"free-{uuid.uuid4().hex[:8]}@example.test"):
                r = await c.post(
                    "/api/admin/users",
                    json={"email": email, "full_name": "Probe", "role_names": ["ap_manager"]},
                )
                answers.append((r.status_code, r.json()))
            await email_budget.spend(a.org_id, "someone.else@example.test")
    assert answers[0][0] == 403
    assert all(x == answers[0] for x in answers), answers
    assert reserved == []


async def test_rename_repeats_never_reach_the_limit_and_a_burst_cannot_pass_it(
    realdb, monkeypatch, cleanup
):
    _budget_on(monkeypatch, 1)
    a = realdb.info("a")
    held = _held(realdb)
    target = a.users["ap_clerk"]
    async with realdb.client(key="a", role="admin") as c:
        for _ in range(3):
            r = await c.patch(f"/api/admin/users/{target}", json={"email": held[0]})
            assert r.status_code == 409, r.text
        r = await c.patch(f"/api/admin/users/{target}", json={"email": held[1]})
        assert r.status_code == 429
    assert await _budget_count(a.org_id) == 1

    _budget_on(monkeypatch, 2)
    targets = [a.users["ap_manager"], a.users["cfo"], a.users["ap_clerk"]]
    async with realdb.client(key="a", role="admin") as c:
        answers = await asyncio.gather(
            *(
                c.patch(f"/api/admin/users/{t}", json={"email": e})
                for t, e in zip(targets, held[1:], strict=True)
            )
        )
    assert sorted(r.status_code for r in answers) == [409, 429, 429]
    assert await _budget_count(a.org_id) == 2


@pytest.mark.plan("scale")
async def test_scim_repeats_never_reach_the_limit_and_a_burst_cannot_pass_it(
    realdb, monkeypatch, session_redis, cleanup
):
    _budget_on(monkeypatch, 1)
    a = realdb.info("a")
    held = _held(realdb)
    token = await _scim_token(realdb, "a")
    body = {"schemas": ["urn:ietf:params:scim:schemas:core:2.0:User"], "emails": []}
    async with _scim_client(realdb, token) as c:
        for _ in range(4):  # a reconciling IdP retrying the same create
            r = await c.post("/api/scim/v2/Users", json={**body, "userName": held[0]})
            assert r.status_code == 409, r.text
        r = await c.post("/api/scim/v2/Users", json={**body, "userName": held[1]})
        assert r.status_code == 429
    assert await _budget_count(a.org_id) == 1

    _budget_on(monkeypatch, 3)
    async with _scim_client(realdb, token) as c:
        answers = await asyncio.gather(
            *(c.post("/api/scim/v2/Users", json={**body, "userName": e}) for e in held[1:])
        )
    assert sorted(r.status_code for r in answers) == [409, 409, 429]
    assert await _budget_count(a.org_id) == 3


async def test_sso_repeats_never_spend_more_and_a_burst_cannot_pass_the_limit(
    realdb, monkeypatch, session_redis, cleanup
):
    from app.services.identity_provisioning import EmailInOtherWorkspace, jit_provision

    _budget_on(monkeypatch, 1)
    a = realdb.info("a")
    held = _held(realdb)

    async def _sign_in(email: str, sub: str) -> None:
        async with realdb.control_sessionmaker()() as s:
            org_a = await s.get(Organization, a.org_id)
            with pytest.raises(EmailInOtherWorkspace):
                await jit_provision(s, org_a, email, sub, "oidc", {})
            await s.rollback()

    for i in range(4):  # the same person pressing sign-in again
        await _sign_in(held[0], f"sub-r{i}")
    assert await _budget_count(a.org_id) == 1

    _budget_on(monkeypatch, 2)
    await asyncio.gather(*(_sign_in(e, f"sub-b{i}") for i, e in enumerate(held[1:])))
    assert await _budget_count(a.org_id) == 2


async def test_the_detach_preview_names_who_would_lose_access(
    realdb, monkeypatch, links, session_redis, cleanup
):
    """Names, not only counts (admin re-review 4)."""
    sent = capture_outbox(monkeypatch)
    a, b = realdb.info("a"), realdb.info("b")
    async with _b_child_of_a(realdb, provisioned=True):
        await _staff_joins_child(realdb, sent, role="ap_clerk")
        async with realdb.client(key="a", role="admin") as c:
            preview = (await c.get(f"/api/partner/children/{b.org_id}/detach-preview")).json()
        assert preview["members_ending"] == 1
        assert [m["email"] for m in preview["members"]] == [realdb.email("a", "ap_clerk")]
        async with realdb.client(key="a", role="admin") as c:
            assert (await c.delete(f"/api/partner/children/{b.org_id}")).status_code == 200


# --- Joined at the first signed-in request, even a read (security N7) -------


async def test_a_read_only_first_request_marks_the_membership_joined(
    realdb, monkeypatch, links, cleanup
):
    from app.api.deps import create_access_token

    capture_outbox(monkeypatch)
    a = realdb.info("a")
    async with realdb.client(key="a", role="admin") as c:
        made = await c.post(
            "/api/admin/users",
            json={
                "email": f"joins-{uuid.uuid4().hex[:8]}@example.test",
                "full_name": "Joins",
                "role_names": ["ap_clerk"],
            },
        )
    user_id = uuid.UUID(made.json()["id"])
    membership = await _membership(realdb, user_id, a.org_id)
    assert membership.accepted_at is None
    token = create_access_token(user_id, a.org_id, membership.id)
    async with _token_client(realdb, "a", token) as c:
        assert (await c.get("/api/auth/me")).status_code == 200
    joined = await _membership(realdb, user_id, a.org_id)
    assert joined.accepted_at is not None
    assert joined.invite_expires_at is None
    async with realdb.client(key="a", role="admin") as c:
        assert (await c.delete(f"/api/admin/users/{user_id}")).status_code == 204


# --- Reactivation and repeated deactivation (fraudster re-review N6, N11) ---


async def test_reactivating_a_partner_staffer_keeps_them_under_the_partner(
    realdb, monkeypatch, links, session_redis, cleanup
):
    """The client deactivating and reactivating a partner staffer does not
    take them out of the partner's offboarding."""
    sent = capture_outbox(monkeypatch)
    a, b = realdb.info("a"), realdb.info("b")
    async with _b_child_of_a(realdb, provisioned=True):
        staffer = await _staff_joins_child(realdb, sent, role="ap_clerk")
        async with realdb.client(key="b", role="admin") as c:
            for active in (False, True):
                r = await c.patch(f"/api/admin/users/{staffer}", json={"is_active": active})
                assert r.status_code == 200, r.text
        assert (await _membership(realdb, staffer, b.org_id)).is_active
        # The firm removes them: their client access still ends.
        async with realdb.client(key="a", role="admin") as c:
            r = await c.patch(f"/api/admin/users/{staffer}", json={"is_active": False})
            assert r.status_code == 200, r.text
        assert not (await _membership(realdb, staffer, b.org_id)).is_active
        async with realdb.client(key="a", role="admin") as c:
            r = await c.patch(f"/api/admin/users/{staffer}", json={"is_active": True})
            assert r.status_code == 200, r.text


@pytest.mark.plan("scale")
async def test_a_repeated_scim_deactivation_keeps_the_original_end(
    realdb, monkeypatch, session_redis, cleanup
):
    a = realdb.info("a")
    target = a.users["ap_clerk"]
    token = await _scim_token(realdb, "a")
    patch = {
        "schemas": ["urn:ietf:params:scim:api:messages:2.0:PatchOp"],
        "Operations": [{"op": "replace", "path": "active", "value": False}],
    }
    async with _scim_client(realdb, token) as c:
        assert (await c.patch(f"/api/scim/v2/Users/{target}", json=patch)).status_code == 200
    first = (await _membership(realdb, target, a.org_id)).ended_at
    assert first is not None
    async with _scim_client(realdb, token) as c:
        assert (await c.patch(f"/api/scim/v2/Users/{target}", json=patch)).status_code == 200
    assert (await _membership(realdb, target, a.org_id)).ended_at == first
    patch["Operations"][0]["value"] = True
    async with _scim_client(realdb, token) as c:
        assert (await c.patch(f"/api/scim/v2/Users/{target}", json=patch)).status_code == 200
    assert (await _membership(realdb, target, a.org_id)).ended_at is None


async def test_offboarding_takes_every_childs_row_before_writing_any(
    realdb, monkeypatch, links, session_redis, cleanup
):
    """M2: ending a staffer's memberships locks every affected child's row
    (in id order) before it writes an invitation or a membership, so an
    offboarding and a detach, or a SCIM token write, over the same child
    wait on each other rather than deadlock."""
    sent = capture_outbox(monkeypatch)
    a, b = realdb.info("a"), realdb.info("b")
    staffer = a.users["ap_clerk"]
    async with _b_child_of_a(realdb, provisioned=True):
        invited = await _partner_invite(realdb, "ap_clerk", ["ap_clerk"])
        inv_id = invited.json()["invitation_id"]
        session = await _home_token(realdb, "a", "ap_clerk")
        async with _token_client(realdb, "a", session) as c:
            r = await c.post(
                "/api/auth/invitations/accept", json={"token": _accept_token(sent[-1])}
            )
            assert r.status_code == 200, r.text
        child_mid = (await _membership(realdb, staffer, b.org_id)).id
        try:
            async with realdb.client(key="a", role="admin") as c:
                async with _holding_row(realdb, "organizations", b.org_id) as holder:
                    task = asyncio.create_task(
                        c.patch(f"/api/admin/users/{staffer}", json={"is_active": False})
                    )
                    await _wait_until_blocked_by(realdb, holder)
                    assert not task.done()
                    # Nothing of the child's written yet.
                    assert not await _is_row_locked(realdb, "membership_invitations", inv_id)
                    assert not await _is_row_locked(realdb, "memberships", child_mid)
                r = await task
                assert r.status_code == 200, r.text
            assert not (await _membership(realdb, staffer, b.org_id)).is_active
        finally:
            async with realdb.control_sessionmaker()() as s:
                await s.execute(
                    text(
                        "UPDATE memberships SET is_active = true WHERE user_id = :u "
                        "AND organization_id = :o"
                    ),
                    {"u": staffer, "o": a.org_id},
                )
                await s.commit()

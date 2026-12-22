# ruff: noqa: F811 -- shared fixtures imported from the neighbouring tests
"""Every workspace row a leave, an erasure or a removal needs is locked at once,
in id order, before anything is locked in a tenant (``services/workspace_locks``,
``docs/decisions.md`` §872).

One row at a time, each request's own workspace first, let two people deleting
their accounts at once wait on each other; a row taken after a tenant's rows is
a wait neither database can see the whole of.
"""

from __future__ import annotations

import asyncio
import uuid
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import delete, event, select, text, update
from sqlalchemy.engine import Engine
from sqlalchemy.exc import DBAPIError

from app.models.membership import Membership
from app.models.membership_invitation import INVITATION_VIA_PARTNER, MembershipInvitation
from app.models.organization import Organization
from app.models.user import User
from app.services import approval_handover, workspace_owner
from app.services.delegation import delegations_lock_stmt
from app.services.memberships import home_after_leaving
from app.services.partner_staff import client_workspaces_reached
from app.services.privacy_erasure import hand_over_or_refuse
from app.services.segregation_holds import HeldByOpenRecords
from app.services.workspace_locks import hold_workspaces
from tests.test_approval_handover import _holds, _invoice, _leave, _owned_by, _read
from tests.test_erasure_open_records import _admin_erase, _drop, _person
from tests.test_membership_sessions import (  # noqa: F401
    PASSWORD,
    _client_with,
    _sign_in,
    session_redis,
)


@pytest.fixture
async def pat(realdb):
    """An approver whose home is a, and a member of b."""
    person = await _person(realdb, also_in_b=True)
    yield person
    async with realdb.control_sessionmaker()() as s:
        await s.execute(
            delete(MembershipInvitation).where(MembershipInvitation.email == person["email"])
        )
        await s.commit()
    await _drop(realdb, person["user_id"])


async def _end_in(realdb, uid, key: str) -> None:
    async with realdb.control_sessionmaker()() as s:
        await s.execute(
            update(Membership)
            .where(Membership.user_id == uid, Membership.organization_id == realdb.info(key).org_id)
            .values(is_active=False)
        )
        await s.commit()


async def _through_the_partner(realdb, person, **ended) -> None:
    """``person``'s membership in b came from an invitation a, its partner, sent."""
    async with realdb.control_sessionmaker()() as s:
        now = datetime.now(UTC)
        s.add(
            MembershipInvitation(
                organization_id=realdb.info("b").org_id,
                email=person["email"],
                full_name="Pat Preparer",
                token_hash=uuid.uuid4().hex,
                via=INVITATION_VIA_PARTNER,
                partner_org_id=realdb.info("a").org_id,
                expires_at=now + timedelta(days=1),
                accepted_at=now,
                accepted_user_id=person["user_id"],
                **ended,
            )
        )
        await s.commit()


async def _refused_a_lock(realdb, stmt) -> bool:
    async with realdb.control_sessionmaker()() as s:
        try:
            await s.execute(stmt)
        except DBAPIError:
            return True
        return False


async def _locks(realdb, key: str) -> dict[str, bool]:
    """How another transaction finds workspace ``key``: its row held at all;
    held so strongly that no later lock can ask for more; its delegations."""
    org_id = realdb.info(key).org_id
    row = select(Organization.id).where(Organization.id == org_id)
    async with realdb.control_sessionmaker()() as s:
        await s.execute(text("SET LOCAL lock_timeout = '200ms'"))
        try:
            await s.execute(delegations_lock_stmt(org_id))
            delegations = False
        except DBAPIError:
            delegations = True
    return {
        "row": await _refused_a_lock(realdb, row.with_for_update(nowait=True)),
        "exclusive": await _refused_a_lock(
            realdb, row.with_for_update(read=True, key_share=True, nowait=True)
        ),
        "delegations": delegations,
    }


# ---------------------------------------------------------------------------
# Two people deleting their accounts at once
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_two_deletions_each_with_approvals_in_the_others_workspace_both_finish(
    realdb, pat, session_redis, monkeypatch
):
    """Pat deletes from a with an approval waiting in b; Quinn the reverse.
    Each used to hold its own workspace while it asked for the other's."""
    a, b = realdb.info("a"), realdb.info("b")
    quinn = await _person(realdb, also_in_b=True)
    guard = workspace_owner.guard_owner
    passed: list[uuid.UUID] = []

    async def _both_hold_their_own(db, org_id, **kwargs):
        """After it, go on only when both are here, or the other is waiting."""
        await guard(db, org_id, **kwargs)
        passed.append(org_id)
        async with realdb.control_sessionmaker()() as watch:
            async with asyncio.timeout(20):
                while (
                    len(passed) < 2
                    and not (
                        await watch.execute(
                            text(
                                "SELECT count(*) FROM pg_stat_activity WHERE datname = "
                                "current_database() AND wait_event_type = 'Lock'"
                            )
                        )
                    ).scalar_one()
                ):
                    await watch.rollback()
                    await asyncio.sleep(0.02)

    async def _delete_from(key: str, token: str):
        async with _client_with(realdb, key, token) as c:
            return await c.post(
                "/api/auth/account/erasure",
                json={"confirm": True, "step_up": {"password": PASSWORD}},
            )

    try:
        in_b = await _invoice(realdb, key="b", assigned_to_id=pat["user_id"])
        in_a = await _invoice(realdb, assigned_to_id=quinn["user_id"])
        await _end_in(realdb, pat["user_id"], "b")
        await _end_in(realdb, quinn["user_id"], "a")
        pats, quinns = await _sign_in(realdb, "a", pat), await _sign_in(realdb, "b", quinn)
        monkeypatch.setattr(workspace_owner, "guard_owner", _both_hold_their_own)
        async with _owned_by(realdb, a.users["cfo"]), _owned_by(realdb, b.users["cfo"], key="b"):
            done = await asyncio.gather(_delete_from("a", pats), _delete_from("b", quinns))
        assert [r.status_code for r in done] == [200, 200], [r.text for r in done]
        assert len(passed) == 2
        assert (await _read(realdb, in_b, key="b"))[0] == b.users["cfo"]
        assert (await _read(realdb, in_a))[0] == a.users["cfo"]
        async with realdb.control_sessionmaker()() as s:
            for person in (pat, quinn):
                assert (await s.get(User, person["user_id"])).erased_at is not None
    finally:
        await _drop(realdb, quinn["user_id"])


# ---------------------------------------------------------------------------
# Before the first tenant lock
# ---------------------------------------------------------------------------


@asynccontextmanager
async def _watched(realdb, monkeypatch):
    """``(seen, later)``: the locks on a and b each time a handover is about to
    lock a tenant's rows, and the ids of every ``organizations`` row a request
    asks to lock from the first of those that finds a held."""
    seen: list[dict] = []
    later: list[set[uuid.UUID]] = []
    looking = False
    prepare = approval_handover.prepare

    async def _looking_first(session, **kwargs):
        nonlocal looking
        looking = True
        try:
            seen.append({key: await _locks(realdb, key) for key in ("a", "b")})
        finally:
            looking = False
        return await prepare(session, **kwargs)

    def _statement(_conn, _cursor, statement, parameters, _context, _many):
        held = any(s["a"]["row"] for s in seen)
        if held and not looking and "FROM organizations" in statement and " FOR " in statement:
            later.append({p for p in parameters if isinstance(p, uuid.UUID)})

    monkeypatch.setattr(approval_handover, "prepare", _looking_first)
    event.listen(Engine, "before_cursor_execute", _statement)
    try:
        yield seen, later
    finally:
        event.remove(Engine, "before_cursor_execute", _statement)


FREE = {"row": False, "exclusive": False, "delegations": False}
HELD = {"row": True, "exclusive": False, "delegations": False}
HELD_ENDING = {"row": True, "exclusive": False, "delegations": True}
HELD_FOR_CLIENTS = {"row": True, "exclusive": True, "delegations": True}


@pytest.mark.asyncio
@pytest.mark.parametrize("how", ["leave", "erasure"])
@pytest.mark.parametrize("partner", [True, False])
async def test_nothing_is_locked_in_the_control_plane_after_the_first_tenant_lock(
    realdb, pat, session_redis, monkeypatch, how, partner
):
    """b is where the account is re-homed and, when a is a partner, the client
    whose membership ends with it: locked for update, since ending it is."""
    uid, a, b = pat["user_id"], realdb.info("a"), realdb.info("b")
    if partner:
        await _through_the_partner(realdb, pat)
    await _invoice(realdb, assigned_to_id=uid)
    token = await _sign_in(realdb, "a", pat)
    async with _owned_by(realdb, a.users["cfo"]):
        async with _watched(realdb, monkeypatch) as (seen, later):
            if how == "leave":
                done = await _leave(realdb, token)
            else:
                done = await _admin_erase(realdb, pat["email"])
    assert done.status_code in (200, 204), done.text
    assert await _holds(realdb, uid) == {}

    if how == "leave":
        # Asked once before the password, which commits: nothing is held yet.
        assert seen.pop(0) == {"a": FREE, "b": FREE}
    expected = (
        {"a": HELD_FOR_CLIENTS, "b": HELD_FOR_CLIENTS} if partner else {"a": HELD_ENDING, "b": HELD}
    )
    assert seen and all(s == expected for s in seen), seen
    # What asks again (each guard does) asks for a row already held.
    assert all(ids and ids <= {a.org_id, b.org_id} for ids in later), later

    async with realdb.control_sessionmaker()() as s:
        assert (await s.get(User, uid)).organization_id == b.org_id
        in_b = (
            await s.execute(
                select(Membership.is_active).where(
                    Membership.user_id == uid, Membership.organization_id == b.org_id
                )
            )
        ).scalar_one()
        assert in_b is not partner


@pytest.mark.asyncio
async def test_a_deletion_holds_every_workspace_that_keeps_a_row_for_the_person(
    realdb, pat, session_redis, monkeypatch
):
    """Whether or not b holds anything when asked: here only a does."""
    uid, a = pat["user_id"], realdb.info("a")
    await _end_in(realdb, uid, "b")
    await _invoice(realdb, assigned_to_id=uid)
    token = await _sign_in(realdb, "a", pat)
    async with _owned_by(realdb, a.users["cfo"]):
        async with _watched(realdb, monkeypatch) as (seen, _later):
            async with _client_with(realdb, "a", token) as c:
                done = await c.post(
                    "/api/auth/account/erasure",
                    json={"confirm": True, "step_up": {"password": PASSWORD}},
                )
    assert done.status_code == 200, done.text
    assert seen[-1] == {"a": HELD_ENDING, "b": HELD}


# ---------------------------------------------------------------------------
# The set
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_a_membership_the_client_ended_still_counts(realdb, pat):
    """The client can reactivate it at any moment, without the account's lock."""
    a, b = realdb.info("a"), realdb.info("b")
    async with realdb.control_sessionmaker()() as s:
        ask = {"partner_id": a.org_id, "user_ids": [pat["user_id"]]}
        assert await client_workspaces_reached(s, **ask) == set()
        await _through_the_partner(
            realdb, pat, membership_ended_at=datetime.now(UTC), membership_ended_by="workspace"
        )
        await _end_in(realdb, pat["user_id"], "b")
        await s.rollback()
        assert await client_workspaces_reached(s, **ask) == {b.org_id}
        assert await client_workspaces_reached(s, partner_id=a.org_id, user_ids=[]) == set()
        assert await client_workspaces_reached(
            s, partner_id=b.org_id, user_ids=ask["user_ids"]
        ) == (set())


@pytest.mark.asyncio
async def test_a_workspace_that_is_not_held_is_refused_and_nothing_moves(realdb, pat):
    """Never locked late, never skipped."""
    uid, a, b = pat["user_id"], realdb.info("a"), realdb.info("b")
    here = await _invoice(realdb, assigned_to_id=uid)
    there = await _invoice(realdb, key="b", assigned_to_id=uid)
    holds = {"open_approvals": 1}
    async with _owned_by(realdb, a.users["cfo"]), _owned_by(realdb, b.users["cfo"], key="b"):
        async with realdb.control_sessionmaker()() as control, realdb.sessionmaker("a")() as tenant:
            held = await hold_workspaces(control, a.org_id)
            with pytest.raises(HeldByOpenRecords):
                await hand_over_or_refuse(
                    tenant,
                    control,
                    organization_id=a.org_id,
                    subject_id=uid,
                    actor_id=uid,
                    holds=holds,
                    elsewhere=[(b.org_id, "B", "b", b.db_name, holds)],
                    held=held,
                )
            await tenant.commit()
    assert (await _read(realdb, here))[0] == uid
    assert (await _read(realdb, there, key="b"))[0] == uid


@pytest.mark.asyncio
async def test_the_new_home_is_named_only_for_who_leaves_their_home(realdb, pat):
    a, b = realdb.info("a"), realdb.info("b")
    async with realdb.control_sessionmaker()() as s:
        user = await s.get(User, pat["user_id"])
        rows = {
            m.organization_id: m
            for m in (
                await s.execute(select(Membership).where(Membership.user_id == user.id))
            ).scalars()
        }
        assert await home_after_leaving(s, user, rows[a.org_id]) == b.org_id
        assert await home_after_leaving(s, user, rows[b.org_id]) is None


@pytest.mark.asyncio
async def test_the_new_home_is_not_a_client_that_ends_with_the_partner(realdb, pat):
    """Leaving the partner ends its clients too, just after the home is chosen:
    a workspace the person keeps comes first, however new; then the client."""
    a, b = realdb.info("a"), realdb.info("b")
    await _through_the_partner(realdb, pat)
    async with realdb.control_sessionmaker()() as s:
        user = await s.get(User, pat["user_id"])
        leaving = (
            await s.execute(
                select(Membership).where(
                    Membership.user_id == user.id, Membership.organization_id == a.org_id
                )
            )
        ).scalar_one()
        assert await home_after_leaving(s, user, leaving) == b.org_id
        kept = Organization(id=uuid.uuid4(), name="Kept", slug=f"kept{uuid.uuid4().hex[:8]}")
        kept.db_name = f"feoh_{kept.slug}"
        s.add(kept)
        await s.flush()
        s.add(
            Membership(
                user_id=user.id,
                organization_id=kept.id,
                created_at=datetime.now(UTC) + timedelta(days=1),
            )
        )
        await s.flush()
        assert await home_after_leaving(s, user, leaving) == kept.id
        await s.rollback()


# ---------------------------------------------------------------------------
# Every other removal: the admin's deletes and deactivation, and SCIM
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_the_guards_every_removal_asks_take_the_clients_with_the_workspace(realdb, pat):
    """They took their own workspace first and the clients later, which a
    leave taking both by id would have met head on."""
    uid, a = pat["user_id"], realdb.info("a")
    await _through_the_partner(realdb, pat)
    one = {"target_user_id": uid, "actor_user_id": None}
    both = {"a": HELD_FOR_CLIENTS, "b": HELD_FOR_CLIENTS}
    own = {"a": HELD, "b": FREE}
    for ask, expected in (
        (lambda s: _guard(s, a.org_id, **one, ends_membership=True, drops_admin=False), both),
        (lambda s: _batch(s, a.org_id, [uid]), both),
        # Taking a role away ends no membership.
        (lambda s: _guard(s, a.org_id, **one, ends_membership=False, drops_admin=True), own),
        (lambda s: _batch(s, a.org_id, [uid], ends_membership=False), own),
    ):
        async with realdb.control_sessionmaker()() as s:
            await ask(s)
            assert {key: await _locks(realdb, key) for key in ("a", "b")} == expected


_guard = workspace_owner.guard_owner
_batch = workspace_owner.guard_owner_not_in


@pytest.mark.asyncio
async def test_the_guards_take_the_workspace_a_shared_account_moves_to(realdb, pat):
    """A delete re-homes a shared account, and the foreign key locks the new
    home's row: taken last, it could meet a leave holding it the other way."""
    uid, a = pat["user_id"], realdb.info("a")
    one = {"target_user_id": uid, "actor_user_id": None}
    for ask in (
        lambda s: _guard(s, a.org_id, **one, ends_membership=True, drops_admin=False),
        lambda s: _batch(s, a.org_id, [uid]),
    ):
        async with realdb.control_sessionmaker()() as s:
            await ask(s)
            assert (await _locks(realdb, "b"))["row"] is True

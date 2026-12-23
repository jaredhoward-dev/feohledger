# ruff: noqa: F811 -- shared fixtures imported from the neighbouring tests
"""Deleting a workspace locks its accounts, by id, before its own row, as a
leave, an erasure and a removal do (``services/workspace_locks``,
``docs/decisions.md`` §877).

The closure used to take the workspace first, so a member leaving at the same
moment and the closure waited on each other.
"""

from __future__ import annotations

import asyncio
import uuid
from contextlib import asynccontextmanager

import pytest
from sqlalchemy import delete, select, text
from sqlalchemy.exc import DBAPIError

from app.api import memberships as memberships_api
from app.models.membership import Membership
from app.models.organization import Organization
from app.models.user import User
from app.services import tenant_deletion, workspace_closure
from app.utils.passwords import pwd_context
from tests.members import add_member
from tests.test_erasure_open_records import _role
from tests.test_membership_sessions import (  # noqa: F401
    PASSWORD,
    _client_with,
    _sign_in,
    session_redis,
)
from tests.test_workspace_closure import _close, _closure_row, _org_exists, trial  # noqa: F401


@asynccontextmanager
async def _member(realdb, *, home: str, also: str | None = None, ended_in_t: bool = False):
    """An account with a password, homed in ``home`` and a member there (and
    in ``also``) as a clerk."""
    uid = uuid.uuid4()
    person = {"user_id": uid, "email": f"lee-{uid}@example.test"}
    async with realdb.control_sessionmaker()() as s:
        user = User(
            id=uid,
            email=person["email"],
            full_name="Lee Leaver",
            hashed_password=pwd_context.hash(PASSWORD),
            is_active=True,
            organization_id=realdb.info(home).org_id,
            must_change_password=False,
        )
        s.add(user)
        await s.flush()
        for key in filter(None, (home, also)):
            user.membership = None
            membership = await add_member(
                s,
                user,
                organization_id=realdb.info(key).org_id,
                role_ids=[await _role(s, "ap_clerk")],
            )
            if key == "t" and ended_in_t:
                membership.is_active = False
        await s.commit()
    try:
        yield person
    finally:
        async with realdb.control_sessionmaker()() as s:
            await s.execute(delete(User).where(User.id == uid))
            await s.commit()


async def _someone_waits_for_a_lock(realdb) -> None:
    async with realdb.control_sessionmaker()() as watch:
        async with asyncio.timeout(20):
            while not (
                await watch.execute(
                    text(
                        "SELECT count(*) FROM pg_stat_activity WHERE datname = "
                        "current_database() AND wait_event_type = 'Lock'"
                    )
                )
            ).scalar_one():
                await watch.rollback()
                await asyncio.sleep(0.02)


async def _free(realdb, stmt) -> bool:
    """Whether another transaction can take ``stmt``'s ``NOWAIT`` lock now."""
    async with realdb.control_sessionmaker()() as s:
        try:
            await s.execute(stmt)
        except DBAPIError:
            return False
        return True


def _row(model, row_id, **mode):
    return select(model.id).where(model.id == row_id).with_for_update(nowait=True, **mode)


# ---------------------------------------------------------------------------
# The order
# ---------------------------------------------------------------------------


async def test_a_member_leaving_while_the_workspace_closes_both_finish(
    realdb, trial, session_redis, monkeypatch
):
    """Lee's leave holds their account and is about to ask for the workspace
    when the closure starts. The closure used to hold the workspace by then and
    ask for the account: Postgres aborted one of the two."""
    monkeypatch.setattr(workspace_closure, "LOCK_TIMEOUT", "30s")
    hold = memberships_api.hold_workspaces
    account_held = asyncio.Event()

    async def _once_the_closure_waits(db, *args, **kwargs):
        account_held.set()
        await _someone_waits_for_a_lock(realdb)
        return await hold(db, *args, **kwargs)

    monkeypatch.setattr(memberships_api, "hold_workspaces", _once_the_closure_waits)

    async with _member(realdb, home="t", also="b") as lee:
        token = await _sign_in(realdb, "t", lee)

        async def _leave():
            async with _client_with(realdb, "t", token) as c:
                return await c.post(
                    "/api/auth/memberships/leave", json={"step_up": {"password": PASSWORD}}
                )

        async def _close_after():
            async with asyncio.timeout(20):
                await account_held.wait()
            return await _close(realdb, trial["slug"])

        left, closed = await asyncio.gather(_leave(), _close_after())
        assert left.status_code == 204, left.text
        # Lee was the only other active member, and had left by the time the
        # closure held anything.
        assert closed.status_code == 200, closed.text
        assert not await _org_exists(realdb, trial["result"].organization_id)
        async with realdb.control_sessionmaker()() as s:
            assert (await s.get(User, lee["user_id"])).organization_id == realdb.info("b").org_id


@pytest.mark.parametrize("path", ["closure", "operator", "add_user"])
async def test_while_it_waits_for_an_account_the_workspace_is_free(
    realdb, trial, monkeypatch, path
):
    """The order itself, for each path that needs both rows: whoever holds the
    account can still take the workspace, and the membership in it."""
    monkeypatch.setattr(workspace_closure, "LOCK_TIMEOUT", "30s")
    org_id, owner_id = trial["result"].organization_id, trial["result"].user_id

    async def _run():
        if path == "closure":
            return (await _close(realdb, trial["slug"])).status_code
        if path == "operator":
            return (await tenant_deletion.delete_tenant(trial["slug"])).database_dropped
        async with realdb.client(key="t", role="admin") as c:
            body = {
                "email": f"new.{uuid.uuid4().hex[:8]}@example.test",
                "full_name": "New Hire",
                "role_names": ["ap_clerk"],
            }
            return (await c.post("/api/admin/users", json=body)).status_code

    async with realdb.control_sessionmaker()() as s:
        membership_id = (
            await s.execute(select(Membership.id).where(Membership.user_id == owner_id))
        ).scalar_one()
    async with realdb.control_sessionmaker()() as holder:
        await holder.execute(select(User.id).where(User.id == owner_id).with_for_update())
        running = asyncio.create_task(_run())
        try:
            await _someone_waits_for_a_lock(realdb)
            free = [
                await _free(realdb, _row(Organization, org_id)),
                await _free(realdb, _row(Membership, membership_id)),
            ]
        finally:
            await holder.rollback()
        done = await running
    assert free == [True, True]
    assert done == {"closure": 200, "operator": True, "add_user": 201}[path]


async def test_an_account_that_stays_locked_refuses_the_closure(realdb, trial, monkeypatch):
    monkeypatch.setattr(workspace_closure, "LOCK_TIMEOUT", "300ms")
    async with _member(realdb, home="b", also="t", ended_in_t=True) as lee:
        async with realdb.control_sessionmaker()() as holder:
            await holder.execute(select(User.id).where(User.id == lee["user_id"]).with_for_update())
            resp = await _close(realdb, trial["slug"])
            await holder.rollback()
    assert resp.status_code == 409, resp.text
    assert resp.json()["detail"]["params"]["blockers"] == [
        workspace_closure.BLOCKER_RECORDS_UNVERIFIABLE
    ]
    assert await _org_exists(realdb, trial["result"].organization_id)
    trial["swept"].assert_not_awaited()


# ---------------------------------------------------------------------------
# What is held
# ---------------------------------------------------------------------------


async def test_every_account_and_new_home_is_held_until_the_end(realdb, trial):
    """Ann is homed here and re-homed to b; Lee, whom the workspace ended, is
    homed in b. Both accounts are held, and b only as far as a foreign key
    needs: its own people keep working in it."""
    seen: list[dict[str, bool]] = []
    b = realdb.info("b").org_id

    async with (
        _member(realdb, home="t", also="b", ended_in_t=True) as ann,
        _member(realdb, home="b", also="t", ended_in_t=True) as lee,
    ):

        async def _look(_prefix):
            seen.append(
                {
                    "ann": await _free(realdb, _row(User, ann["user_id"])),
                    "lee": await _free(realdb, _row(User, lee["user_id"])),
                    "b": await _free(realdb, _row(Organization, b)),
                    "b in use": await _free(realdb, _row(Organization, b, key_share=True)),
                }
            )
            return 0

        trial["swept"].side_effect = _look
        resp = await _close(realdb, trial["slug"])
        assert resp.status_code == 200, resp.text
        assert seen[0] == {"ann": False, "lee": False, "b": False, "b in use": True}
        async with realdb.control_sessionmaker()() as s:
            for person in (ann, lee):
                assert (await s.get(User, person["user_id"])).organization_id == b


# ---------------------------------------------------------------------------
# Someone joins between the accounts and the workspace
# ---------------------------------------------------------------------------


def _joining(realdb, monkeypatch, *, active: bool, times: int) -> list[dict[str, bool]]:
    """Add an account to t each time the closure holds the accounts and is
    about to take the workspace, ``times`` at most. Returns what each attempt
    found free: the workspace row, and the accounts added so far."""
    found: list[dict[str, bool]] = []
    added: list[uuid.UUID] = []
    hold = workspace_closure.hold_closing_workspace

    async def _join_first(session, org_id, *, new_homes):
        found.append(
            {
                "workspace": await _free(realdb, _row(Organization, org_id)),
                "joined": all([await _free(realdb, _row(User, uid)) for uid in added]),
            }
        )
        if len(added) < times:
            uid = uuid.uuid4()
            async with realdb.control_sessionmaker()() as s:
                user = User(
                    id=uid,
                    email=f"joins.{uid}@example.test",
                    full_name="Joins Late",
                    organization_id=org_id,
                    is_active=True,
                    must_change_password=False,
                )
                s.add(user)
                await s.flush()
                (await add_member(s, user)).is_active = active
                await s.commit()
            added.append(uid)
        await hold(session, org_id, new_homes=new_homes)

    monkeypatch.setattr(workspace_closure, "hold_closing_workspace", _join_first)
    return found


async def test_someone_who_joins_meanwhile_refuses_the_closure(realdb, trial, monkeypatch):
    """Seen under the workspace's lock, which is given up before their account
    is asked for: the second attempt finds the workspace free and holds them."""
    found = _joining(realdb, monkeypatch, active=True, times=1)
    resp = await _close(realdb, trial["slug"])
    assert resp.status_code == 409, resp.text
    assert resp.json()["detail"]["params"]["blockers"] == [workspace_closure.BLOCKER_OTHER_USERS]
    assert found == [
        {"workspace": True, "joined": True},
        {"workspace": True, "joined": False},
    ]
    assert await _org_exists(realdb, trial["result"].organization_id)
    trial["swept"].assert_not_awaited()


async def test_an_ended_member_added_meanwhile_is_deleted_with_the_rest(realdb, trial, monkeypatch):
    forgotten: list[list[uuid.UUID]] = []

    async def _forget(_org_id, _slug, _db_name, user_ids):
        forgotten.append(user_ids)

    monkeypatch.setattr(workspace_closure, "_forget_runtime_state", _forget)
    found = _joining(realdb, monkeypatch, active=False, times=1)
    resp = await _close(realdb, trial["slug"])
    assert resp.status_code == 200, resp.text
    assert len(found) == 2
    assert len(forgotten[0]) == 2  # the owner, and the account the retry found
    async with realdb.control_sessionmaker()() as s:
        left = select(User.id).where(User.id.in_(forgotten[0]))
        assert (await s.execute(left)).all() == []


async def test_a_workspace_people_keep_joining_is_refused(realdb, trial, monkeypatch):
    found = _joining(realdb, monkeypatch, active=False, times=99)
    resp = await _close(realdb, trial["slug"])
    assert resp.status_code == 409, resp.text
    assert resp.json()["detail"]["params"]["blockers"] == [
        workspace_closure.BLOCKER_RECORDS_UNVERIFIABLE
    ]
    assert len(found) == workspace_closure.LOCK_ATTEMPTS
    assert await _closure_row(realdb, trial["result"].organization_id) is None
    trial["swept"].assert_not_awaited()


async def test_a_closer_who_loses_their_place_meanwhile_is_refused(realdb, trial, monkeypatch):
    """The closer is judged under the locks, not by what was read to choose
    where a shared account goes."""
    hold = workspace_closure.hold_closing_workspace

    async def _end_the_closer_first(session, org_id, *, new_homes):
        async with realdb.control_sessionmaker()() as s:
            await s.execute(
                text("UPDATE memberships SET is_active = false WHERE organization_id = :org"),
                {"org": org_id},
            )
            await s.commit()
        await hold(session, org_id, new_homes=new_homes)

    monkeypatch.setattr(workspace_closure, "hold_closing_workspace", _end_the_closer_first)
    async with realdb.control_sessionmaker()() as s:
        owner = await s.get(User, trial["result"].user_id)
        await add_member(s, owner, organization_id=realdb.info("b").org_id)
        await s.commit()
    try:
        resp = await _close(realdb, trial["slug"])
        assert resp.status_code == 403, resp.text
        assert await _org_exists(realdb, trial["result"].organization_id)
    finally:
        async with realdb.control_sessionmaker()() as s:
            await s.execute(
                delete(Membership).where(
                    Membership.organization_id == realdb.info("b").org_id,
                    Membership.user_id == trial["result"].user_id,
                )
            )
            await s.commit()

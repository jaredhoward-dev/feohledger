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
from contextlib import asynccontextmanager, contextmanager
from datetime import UTC, datetime
from unittest.mock import AsyncMock

import pytest
from sqlalchemy import delete, select, text, update
from sqlalchemy.exc import DBAPIError

from app.api import memberships as memberships_api
from app.models.membership import Membership
from app.models.organization import Organization
from app.models.user import User
from app.services import tenant_deletion, workspace_closure, workspace_locks, workspace_owner
from app.services.memberships import SharedAccountError
from app.utils.passwords import pwd_context
from tests.members import add_member
from tests.test_erasure_open_records import _role
from tests.test_membership_sessions import (  # noqa: F401
    PASSWORD,
    _client_with,
    _sign_in,
    session_redis,
)
from tests.test_workspace_closure import (  # noqa: F401
    _close,
    _closure_row,
    _database_exists,
    _org_exists,
    trial,
)


@asynccontextmanager
async def _member(
    realdb,
    *,
    home: str,
    also: str | None = None,
    ended_in_t: bool = False,
    role: str = "ap_clerk",
):
    """An account with a password, homed in ``home`` and a member there (and
    in ``also``), as a clerk unless ``role`` says otherwise."""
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
                role_ids=[await _role(s, role)],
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


@pytest.mark.parametrize("what", ["email", "name_and_admin_role"])
async def test_changing_a_members_account_takes_it_before_the_workspace(
    realdb, trial, session_redis, what
):
    """The guards take the workspace; the change then writes the account."""
    org_id = trial["result"].organization_id
    async with _member(realdb, home="t", role="admin") as lee:
        body = {
            "email": {"email": f"new-{lee['email']}"},
            "name_and_admin_role": {"full_name": "Lee Later", "role_names": ["ap_clerk"]},
        }[what]

        async def _change():
            async with realdb.client(key="t", role="admin") as c:
                return await c.patch(f"/api/admin/users/{lee['user_id']}", json=body)

        async with realdb.control_sessionmaker()() as holder:
            await holder.execute(select(User.id).where(User.id == lee["user_id"]).with_for_update())
            running = asyncio.create_task(_change())
            try:
                await _someone_waits_for_a_lock(realdb)
                free = await _free(realdb, _row(Organization, org_id))
            finally:
                await holder.rollback()
            done = await running
        assert free
        assert done.status_code == 200, done.text


async def test_an_address_changed_while_the_workspace_closes_both_finish(
    realdb, trial, monkeypatch
):
    """The admin has asked for the workspace's lock and is about to write the
    former member's address when the closure starts."""
    monkeypatch.setattr(workspace_closure, "LOCK_TIMEOUT", "30s")
    lock = workspace_owner.lock_ownership
    workspace_held = asyncio.Event()

    async def _once_the_closure_waits(db, org_id):
        await lock(db, org_id)
        workspace_held.set()
        await _someone_waits_for_a_lock(realdb)

    monkeypatch.setattr(workspace_owner, "lock_ownership", _once_the_closure_waits)

    async with _member(realdb, home="t", ended_in_t=True) as lee:

        async def _change():
            async with realdb.client(key="t", role="admin") as c:
                return await c.patch(
                    f"/api/admin/users/{lee['user_id']}", json={"email": f"new-{lee['email']}"}
                )

        async def _close_after():
            async with asyncio.timeout(20):
                await workspace_held.wait()
            return await _close(realdb, trial["slug"])

        changed, closed = await asyncio.gather(_change(), _close_after())
        assert changed.status_code == 200, changed.text
        assert closed.status_code == 200, closed.text


async def test_changing_an_account_deleted_meanwhile_is_not_found(realdb, trial):
    async with _member(realdb, home="t") as lee:

        async def _change():
            async with realdb.client(key="t", role="admin") as c:
                return await c.patch(
                    f"/api/admin/users/{lee['user_id']}", json={"full_name": "Lee Later"}
                )

        async with realdb.control_sessionmaker()() as holder:
            await holder.execute(delete(User).where(User.id == lee["user_id"]))
            running = asyncio.create_task(_change())
            try:
                await _someone_waits_for_a_lock(realdb)
            finally:
                await holder.commit()
            assert (await running).status_code == 404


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


@contextmanager
def _joining(realdb, monkeypatch, *, active: bool, times: int):
    """Add an account to t each time the closure holds the accounts and is
    about to take the workspace, ``times`` at most. Yields what each attempt
    found free: the workspace row, and the accounts added so far."""
    found: list[dict[str, bool]] = []
    added: list[uuid.UUID] = []
    hold = workspace_locks.hold_closing_workspace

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

    # Undone before `trial` removes what is left of the workspace.
    with monkeypatch.context() as patched:
        patched.setattr(workspace_locks, "hold_closing_workspace", _join_first)
        yield found


async def test_someone_who_joins_meanwhile_refuses_the_closure(realdb, trial, monkeypatch):
    """Seen under the workspace's lock, which is given up before their account
    is asked for: the second attempt finds the workspace free and holds them."""
    with _joining(realdb, monkeypatch, active=True, times=1) as found:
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
    with _joining(realdb, monkeypatch, active=False, times=1) as found:
        resp = await _close(realdb, trial["slug"])
    assert resp.status_code == 200, resp.text
    assert len(found) == 2
    assert len(forgotten[0]) == 2  # the owner, and the account the retry found
    async with realdb.control_sessionmaker()() as s:
        left = select(User.id).where(User.id.in_(forgotten[0]))
        assert (await s.execute(left)).all() == []


async def test_a_workspace_people_keep_joining_is_refused(realdb, trial, monkeypatch):
    with _joining(realdb, monkeypatch, active=False, times=99) as found:
        resp = await _close(realdb, trial["slug"])
    assert resp.status_code == 409, resp.text
    assert resp.json()["detail"]["params"]["blockers"] == [
        workspace_closure.BLOCKER_RECORDS_UNVERIFIABLE
    ]
    assert len(found) == workspace_locks.LOCK_ATTEMPTS
    assert await _closure_row(realdb, trial["result"].organization_id) is None
    trial["swept"].assert_not_awaited()


async def test_a_closer_who_loses_their_place_meanwhile_is_refused(realdb, trial, monkeypatch):
    """The closer is judged under the locks, not by what was read to choose
    where a shared account goes."""
    hold = workspace_locks.hold_closing_workspace

    async def _end_the_closer_first(session, org_id, *, new_homes):
        async with realdb.control_sessionmaker()() as s:
            await s.execute(
                text("UPDATE memberships SET is_active = false WHERE organization_id = :org"),
                {"org": org_id},
            )
            await s.commit()
        await hold(session, org_id, new_homes=new_homes)

    async with realdb.control_sessionmaker()() as s:
        owner = await s.get(User, trial["result"].user_id)
        await add_member(s, owner, organization_id=realdb.info("b").org_id)
        await s.commit()
    try:
        with monkeypatch.context() as patched:
            patched.setattr(workspace_locks, "hold_closing_workspace", _end_the_closer_first)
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


# ---------------------------------------------------------------------------
# An operator's removal: someone joins another workspace while it runs
# ---------------------------------------------------------------------------


async def _join_b(realdb, uid) -> None:
    """As an acceptance does: the account's lock, then the membership."""
    async with realdb.control_sessionmaker()() as s:
        user = (await s.execute(select(User).where(User.id == uid).with_for_update())).scalar_one()
        await add_member(s, user, organization_id=realdb.info("b").org_id)
        await s.commit()


async def _lives_in_b(realdb, uid) -> bool:
    b = realdb.info("b").org_id
    async with realdb.control_sessionmaker()() as s:
        home = (
            await s.execute(select(User.organization_id).where(User.id == uid))
        ).scalar_one_or_none()
        member_of = (
            (await s.execute(select(Membership.organization_id).where(Membership.user_id == uid)))
            .scalars()
            .all()
        )
    return home == b and member_of == [b]


@pytest.mark.parametrize(
    "body", [{"full_name": "Restored"}, {"email": "restored@example.test"}], ids=["name", "email"]
)
async def test_a_change_that_waited_for_an_erasure_writes_nothing(
    realdb, trial, session_redis, body
):
    """An erased account keeps its row: personal data must not come back on it."""
    tombstone = {"full_name": "Erased", "email": f"erased-{uuid.uuid4().hex}@erased.invalid"}
    async with _member(realdb, home="t") as lee:

        async def _change():
            async with realdb.client(key="t", role="admin") as c:
                return await c.patch(f"/api/admin/users/{lee['user_id']}", json=body)

        async with realdb.control_sessionmaker()() as erasure:
            await erasure.execute(
                update(User)
                .where(User.id == lee["user_id"])
                .values(**tombstone, erased_at=datetime.now(UTC), is_active=False)
            )
            change = asyncio.create_task(_change())
            await _someone_waits_for_a_lock(realdb)
            await erasure.commit()
        assert (await change).status_code == 404
        async with realdb.control_sessionmaker()() as s:
            user = await s.get(User, lee["user_id"])
            assert {"full_name": user.full_name, "email": user.email} == tombstone


async def test_people_who_keep_joining_a_removal_get_the_operator_a_plain_answer(
    realdb, trial, monkeypatch
):
    with monkeypatch.context() as patched:
        patched.setattr(
            tenant_deletion,
            "hold_for_deletion",
            AsyncMock(side_effect=workspace_locks.AccountsChanged),
        )
        with pytest.raises(tenant_deletion.TenantDeletionError, match="run the deletion again"):
            await tenant_deletion.delete_tenant(trial["slug"])
    assert await _org_exists(realdb, trial["result"].organization_id)
    # And running it again does finish it.
    await tenant_deletion.delete_tenant(trial["slug"])
    assert not await _org_exists(realdb, trial["result"].organization_id)


async def test_a_join_during_the_sweep_keeps_the_account(realdb, trial):
    """The database is gone by then, so refusing is no answer: the account
    moves to where it now belongs, and the confirmation says it was kept."""
    async with _member(realdb, home="t") as lee:

        async def _join_once(_prefix):
            if trial["swept"].await_count == 1:
                await _join_b(realdb, lee["user_id"])
            return 0

        trial["swept"].side_effect = _join_once
        result = await tenant_deletion.delete_tenant(trial["slug"])
        assert await _lives_in_b(realdb, lee["user_id"])
        assert not await _org_exists(realdb, trial["result"].organization_id)
        async with realdb.control_sessionmaker()() as s:
            assert await s.get(User, trial["result"].user_id) is None
        assert result.accounts_kept == 1
        assert "user accounts kept:   1," in tenant_deletion.format_confirmation(result)


async def test_a_removal_that_fails_after_a_join_is_finished_by_a_re_run(realdb, trial):
    async with _member(realdb, home="t") as lee:

        async def _join_then_fail(_prefix):
            await _join_b(realdb, lee["user_id"])
            raise RuntimeError("storage is down")

        trial["swept"].side_effect = _join_then_fail
        with pytest.raises(RuntimeError, match="storage is down"):
            await tenant_deletion.delete_tenant(trial["slug"])
        assert await _org_exists(realdb, trial["result"].organization_id)

        trial["swept"].side_effect = None
        result = await tenant_deletion.delete_tenant(trial["slug"])
        assert not result.database_dropped
        assert result.accounts_kept == 1
        assert await _lives_in_b(realdb, lee["user_id"])
        assert not await _org_exists(realdb, trial["result"].organization_id)


async def test_an_account_shared_before_the_removal_starts_refuses_it(realdb, trial):
    """Before anything is destroyed the operator is still told."""
    async with _member(realdb, home="t", also="b"):
        # Both: the operator's tool prints one, the app-wide handler maps the other.
        with pytest.raises(SharedAccountError) as refused:
            await tenant_deletion.delete_tenant(trial["slug"])
        assert isinstance(refused.value, tenant_deletion.TenantDeletionError)
        trial["swept"].assert_not_awaited()
        assert await _database_exists(trial["result"].db_name)


async def test_someone_who_joins_both_while_the_removal_locks_is_kept(realdb, trial, monkeypatch):
    """Added here and to b between the accounts' locks and the workspace's."""
    hold = workspace_locks.hold_closing_workspace
    async with _member(realdb, home="b") as lee:
        joined = False

        async def _join_first(session, org_id, *, new_homes):
            nonlocal joined
            if not joined:
                joined = True
                async with realdb.control_sessionmaker()() as s:
                    user = await s.get(User, lee["user_id"])
                    user.organization_id = org_id
                    await add_member(s, user, organization_id=org_id)
                    await s.commit()
            await hold(session, org_id, new_homes=new_homes)

        monkeypatch.setattr(workspace_locks, "hold_closing_workspace", _join_first)
        result = await tenant_deletion.delete_tenant(trial["slug"])
        assert result.accounts_kept == 1
        assert await _lives_in_b(realdb, lee["user_id"])

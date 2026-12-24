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
import pytest_asyncio
from sqlalchemy import delete, select, text, update
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.api import memberships as memberships_api
from app.api import partner as partner_api
from app.config import settings
from app.models.membership import Membership
from app.models.organization import Organization
from app.models.user import User
from app.services import (
    partner_capability,
    tenant_deletion,
    workspace_closure,
    workspace_locks,
    workspace_owner,
)
from app.services.memberships import SharedAccountError
from app.services.partner_link_token import build_link_code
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


@pytest.mark.parametrize("step", ["before_the_drop", "after_the_sweep"])
async def test_people_who_keep_joining_a_removal_get_the_operator_a_plain_answer(
    realdb, trial, monkeypatch, step
):
    hold = tenant_deletion.hold_for_deletion

    async def _keeps_changing(session, org_id):
        if step == "before_the_drop" or trial["swept"].await_count:
            raise workspace_locks.AccountsChanged
        return await hold(session, org_id)

    with monkeypatch.context() as patched:
        patched.setattr(tenant_deletion, "hold_for_deletion", _keeps_changing)
        with pytest.raises(tenant_deletion.TenantDeletionError, match="kept joining") as stopped:
            await tenant_deletion.delete_tenant(trial["slug"])
    before = step == "before_the_drop"
    assert ("Nothing was removed." in str(stopped.value)) is before
    assert ("The tenant database is gone" in str(stopped.value)) is not before
    assert await _database_exists(trial["result"].db_name) is before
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
        with pytest.raises(tenant_deletion.TenantDeletionError) as stopped:
            await tenant_deletion.delete_tenant(trial["slug"])
        # What is gone, and that the documents may not be; the cause by its type.
        assert isinstance(stopped.value.__cause__, RuntimeError)
        assert "stopped on RuntimeError" in str(stopped.value)
        assert "storage is down" not in str(stopped.value)
        assert "database is gone; some or all of its documents may still be" in str(stopped.value)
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


@pytest.mark.parametrize("step", ["before_the_drop", "after_the_sweep"])
async def test_someone_who_joins_both_while_the_removal_locks(realdb, trial, monkeypatch, step):
    """Added here and to b between the accounts' locks and the workspace's.
    While the database is still there the operator decides; after that the
    account is kept."""
    hold = workspace_locks.hold_closing_workspace
    async with _member(realdb, home="b") as lee:
        joined = False

        async def _join_first(session, org_id, *, new_homes):
            nonlocal joined
            if not joined and (step == "before_the_drop" or trial["swept"].await_count):
                joined = True
                async with realdb.control_sessionmaker()() as s:
                    user = await s.get(User, lee["user_id"])
                    user.organization_id = org_id
                    await add_member(s, user, organization_id=org_id)
                    await s.commit()
            await hold(session, org_id, new_homes=new_homes)

        monkeypatch.setattr(workspace_locks, "hold_closing_workspace", _join_first)
        if step == "before_the_drop":
            with pytest.raises(SharedAccountError):
                await tenant_deletion.delete_tenant(trial["slug"])
            assert await _database_exists(trial["result"].db_name)
            trial["swept"].assert_not_awaited()
        else:
            result = await tenant_deletion.delete_tenant(trial["slug"])
            assert result.accounts_kept == 1
            assert await _lives_in_b(realdb, lee["user_id"])


# ---------------------------------------------------------------------------
# An operator's removal: a lock it cannot have (decisions §923)
# ---------------------------------------------------------------------------


@pytest_asyncio.fixture
async def one_connection(realdb, monkeypatch):
    """The removal's control-plane sessions on one pooled connection, so what
    it left set on that connection is what the next borrower would see."""
    engine = create_async_engine(realdb.control_db_url(), pool_size=1, max_overflow=0)
    maker = async_sessionmaker(engine, expire_on_commit=False)

    async def _setting() -> tuple[int, str]:
        async with maker() as s:
            row = await s.execute(text("SELECT pg_backend_pid(), current_setting('lock_timeout')"))
            return tuple(row.one())

    with monkeypatch.context() as patched:
        patched.setattr(tenant_deletion, "control_session_factory", maker)
        yield _setting
    await engine.dispose()


@pytest.mark.parametrize("held", ["account", "workspace"])
async def test_a_lock_held_elsewhere_stops_the_removal_with_nothing_removed(
    realdb, trial, monkeypatch, one_connection, held
):
    monkeypatch.setattr(tenant_deletion, "LOCK_TIMEOUT", "300ms")
    org_id, owner_id = trial["result"].organization_id, trial["result"].user_id
    await _make_partner(realdb, org_id)
    before = await one_connection()
    stuck = select(User.id).where(User.id == owner_id)
    if held == "workspace":
        stuck = select(Organization.id).where(Organization.id == org_id)
    async with realdb.control_sessionmaker()() as holder:
        await holder.execute(stuck.with_for_update())
        async with asyncio.timeout(20):
            with pytest.raises(tenant_deletion.TenantDeletionError) as stopped:
                await tenant_deletion.delete_tenant(trial["slug"])
        await holder.rollback()
    assert "Nothing was removed." in str(stopped.value)
    assert "300ms" in str(stopped.value)
    assert await _database_exists(trial["result"].db_name)
    trial["swept"].assert_not_awaited()
    assert await _is_partner(realdb, org_id)
    # Same connection, and the bound did not stay on it.
    assert await one_connection() == before


async def test_a_lock_held_at_the_end_says_what_is_gone_and_a_re_run_finishes(
    realdb, trial, monkeypatch, one_connection
):
    """The database and the documents went first, so "nothing was removed"
    would be false by now."""
    monkeypatch.setattr(tenant_deletion, "LOCK_TIMEOUT", "300ms")
    org_id, owner_id = trial["result"].organization_id, trial["result"].user_id
    before = await one_connection()
    async with realdb.control_sessionmaker()() as holder:

        async def _then_stuck(_prefix):
            await holder.execute(select(User.id).where(User.id == owner_id).with_for_update())
            return 2

        trial["swept"].side_effect = _then_stuck
        async with asyncio.timeout(20):
            with pytest.raises(tenant_deletion.TenantDeletionError) as stopped:
                await tenant_deletion.delete_tenant(trial["slug"])
        await holder.rollback()
    trial["swept"].side_effect = None
    said = str(stopped.value)
    assert "Nothing was removed" not in said
    assert "The tenant database is gone and so are its documents (4 object(s) in this run)" in said
    assert "The organisation, its accounts and its other control-plane records are still" in said
    assert not await _database_exists(trial["result"].db_name)
    assert await _org_exists(realdb, org_id)
    async with realdb.control_sessionmaker()() as s:
        assert await s.get(User, owner_id) is not None
    assert await one_connection() == before

    # Stuck again on the re-run, before its first step: this run removed nothing.
    async with realdb.control_sessionmaker()() as holder:
        await holder.execute(select(User.id).where(User.id == owner_id).with_for_update())
        with pytest.raises(tenant_deletion.TenantDeletionError, match="was already gone"):
            await tenant_deletion.delete_tenant(trial["slug"])
        await holder.rollback()

    assert not (await tenant_deletion.delete_tenant(trial["slug"])).database_dropped
    assert not await _org_exists(realdb, org_id)


async def test_a_failure_of_the_last_step_says_what_is_gone(realdb, trial, monkeypatch):
    async def _fails(*_args):
        raise RuntimeError("deadlock detected")

    with monkeypatch.context() as patched:
        patched.setattr(tenant_deletion, "_delete_control_rows", _fails)
        with pytest.raises(tenant_deletion.TenantDeletionError) as stopped:
            await tenant_deletion.delete_tenant(trial["slug"])
    assert "The tenant database is gone and so are its documents" in str(stopped.value)
    assert await _org_exists(realdb, trial["result"].organization_id)
    await tenant_deletion.delete_tenant(trial["slug"])
    assert not await _org_exists(realdb, trial["result"].organization_id)


# ---------------------------------------------------------------------------
# An operator's removal of a partner: a client linked while it runs (§923)
# ---------------------------------------------------------------------------


async def _make_partner(realdb, org_id) -> None:
    async with realdb.control_sessionmaker()() as s:
        await s.execute(
            update(Organization).where(Organization.id == org_id).values(is_partner=True)
        )
        await s.commit()


async def _is_partner(realdb, org_id) -> bool:
    async with realdb.control_sessionmaker()() as s:
        return (
            await s.execute(select(Organization.is_partner).where(Organization.id == org_id))
        ).scalar_one()


async def _set_parent_of_b(realdb, parent_id) -> None:
    async with realdb.control_sessionmaker()() as s:
        await s.execute(
            update(Organization)
            .where(Organization.id == realdb.info("b").org_id)
            .values(parent_org_id=parent_id)
        )
        await s.commit()


async def _parent_of_b(realdb):
    async with realdb.control_sessionmaker()() as s:
        return (
            await s.execute(
                select(Organization.parent_org_id).where(Organization.id == realdb.info("b").org_id)
            )
        ).scalar_one()


@pytest_asyncio.fixture
async def partner(realdb, trial, monkeypatch):
    """``trial`` as a partner; b is unlinked again whatever the test did."""
    monkeypatch.setattr(settings, "partner_link_signing_key", "deletion-race-partner-key")
    monkeypatch.setattr(settings, "partner_link_ttl_minutes", 30)
    org_id = trial["result"].organization_id
    await _make_partner(realdb, org_id)
    yield org_id
    await _set_parent_of_b(realdb, None)


async def _adopt_b(realdb, partner_id):
    """The partner's admin redeems b's link code, through the real route."""
    code = build_link_code(
        child_org_id=realdb.info("b").org_id,
        partner_org_id=partner_id,
        signing_key=settings.partner_link_signing_key,
        ttl_minutes=30,
    )
    async with realdb.client(key="t", role="admin") as c:
        return await c.post("/api/partner/children", json={"link_code": code})


async def _provision_client(realdb, slug: str):
    async with realdb.client(key="t", role="admin") as c:
        return await c.post(
            "/api/partner/children/provision",
            json={"name": "Late Client", "slug": slug, "admin_email": f"admin@{slug}.test"},
        )


async def test_a_client_linked_while_the_removal_waits_refuses_it(
    realdb, trial, partner, monkeypatch
):
    """The adoption holds the partner's row when the removal, which saw no
    client, asks for it."""
    lock = partner_api._lock_partner_and_child
    row_held = asyncio.Event()

    async def _once_the_removal_waits(db, org, child_id):
        rows = await lock(db, org, child_id)
        row_held.set()
        await _someone_waits_for_a_lock(realdb)
        return rows

    monkeypatch.setattr(partner_api, "_lock_partner_and_child", _once_the_removal_waits)

    async def _remove_after():
        async with asyncio.timeout(20):
            await row_held.wait()
        return await tenant_deletion.delete_tenant(trial["slug"])

    adopted, removed = await asyncio.gather(
        _adopt_b(realdb, partner), _remove_after(), return_exceptions=True
    )
    assert adopted.status_code == 201, adopted.text
    assert isinstance(removed, tenant_deletion.TenantDeletionError), removed
    assert "1 client workspace(s)" in str(removed)
    assert "Nothing was removed." in str(removed)
    assert realdb.info("b").slug not in str(removed)
    assert await _parent_of_b(realdb) == partner
    assert await _database_exists(trial["result"].db_name)
    assert await _is_partner(realdb, partner)
    trial["swept"].assert_not_awaited()


@pytest.mark.parametrize("path", ["adopt", "provision"])
async def test_a_client_asked_for_while_the_removal_drops_is_refused(
    realdb, trial, partner, monkeypatch, path
):
    """The other order: the request passed its first partner check and waits
    for the row the removal holds across the drop."""
    drop = tenant_deletion._drop_postgres_database
    slug = "late" + uuid.uuid4().hex[:8]
    asked: list[asyncio.Task] = []

    async def _drop_once_asked(db_name):
        # Not a step-up test: a partner's first client asks for a second factor.
        asked.append(
            asyncio.create_task(
                _adopt_b(realdb, partner) if path == "adopt" else _provision_client(realdb, slug)
            )
        )
        await _someone_waits_for_a_lock(realdb)
        await drop(db_name)

    monkeypatch.setattr(partner_api, "_provision_step_up", AsyncMock(return_value=None))
    with monkeypatch.context() as patched:
        patched.setattr(tenant_deletion, "_drop_postgres_database", _drop_once_asked)

        async def _once_answered(_prefix):
            # Before the partner's row goes for good.
            await asyncio.wait(asked, timeout=20)
            return 0

        trial["swept"].side_effect = _once_answered
        await tenant_deletion.delete_tenant(trial["slug"])
    answer = await asked[0]
    assert answer.status_code == 403, answer.text
    assert answer.json()["detail"]["code"] == "partner_capability_required"
    assert await _parent_of_b(realdb) is None
    assert not await _database_exists(f"{settings.tenant_db_prefix}{slug}")
    assert not await _org_exists(realdb, partner)


async def test_no_client_can_be_linked_during_the_sweep(realdb, trial, partner, monkeypatch):
    """No lock is held for the minutes a sweep can take, and none is needed:
    partner access is off, and cannot be turned back on."""
    monkeypatch.setattr(partner_api, "_provision_step_up", AsyncMock(return_value=None))
    slug = "late" + uuid.uuid4().hex[:8]
    seen: list = []

    async def _try_everything(_prefix):
        if not seen:
            seen.append(await _free(realdb, _row(Organization, partner)))
            seen.append((await _adopt_b(realdb, partner)).status_code)
            seen.append((await _provision_client(realdb, slug)).status_code)
            async with realdb.control_sessionmaker()() as s:
                with pytest.raises(partner_capability.AuditWriteFailed):
                    await partner_capability.set_partner_capability(s, trial["slug"], enabled=True)
        return 0

    trial["swept"].side_effect = _try_everything
    await tenant_deletion.delete_tenant(trial["slug"])
    assert seen == [True, 403, 403]
    assert await _parent_of_b(realdb) is None


async def test_a_drop_that_fails_leaves_the_partner_as_it_was(realdb, trial, partner, monkeypatch):
    with monkeypatch.context() as patched:
        patched.setattr(
            tenant_deletion, "_drop_postgres_database", AsyncMock(side_effect=OSError("no server"))
        )
        with pytest.raises(OSError):
            await tenant_deletion.delete_tenant(trial["slug"])
    assert await _is_partner(realdb, partner)
    trial["swept"].assert_not_awaited()


async def test_a_commit_that_fails_after_the_drop_says_the_database_is_gone(
    realdb, trial, monkeypatch
):
    drop = tenant_deletion._drop_postgres_database

    async def _drop_then_lose_the_connection(db_name):
        await drop(db_name)
        async with realdb.control_sessionmaker()() as s:
            await s.execute(
                text(
                    "SELECT pg_terminate_backend(pid) FROM pg_stat_activity "
                    "WHERE datname = current_database() AND state = 'idle in transaction' "
                    "AND pid <> pg_backend_pid()"
                )
            )

    with monkeypatch.context() as patched:
        patched.setattr(tenant_deletion, "_drop_postgres_database", _drop_then_lose_the_connection)
        with pytest.raises(tenant_deletion.TenantDeletionError) as stopped:
            await tenant_deletion.delete_tenant(trial["slug"])
    assert "The tenant database is gone; some or all of its documents" in str(stopped.value)
    assert not await _database_exists(trial["result"].db_name)
    trial["swept"].assert_not_awaited()
    await tenant_deletion.delete_tenant(trial["slug"])
    assert not await _org_exists(realdb, trial["result"].organization_id)


async def test_a_client_found_at_the_very_end_is_still_not_orphaned(realdb, trial, partner):
    """No path writes such a link; the last check does not rely on that."""

    async def _link(_prefix):
        await _set_parent_of_b(realdb, partner)
        return 0

    trial["swept"].side_effect = _link
    with pytest.raises(tenant_deletion.TenantDeletionError) as refused:
        await tenant_deletion.delete_tenant(trial["slug"])
    trial["swept"].side_effect = None
    assert "1 client workspace(s)" in str(refused.value)
    assert "The tenant database is gone" in str(refused.value)
    assert "Nothing was removed" not in str(refused.value)
    assert await _parent_of_b(realdb) == partner
    assert await _org_exists(realdb, partner)

    await _set_parent_of_b(realdb, None)
    await tenant_deletion.delete_tenant(trial["slug"])
    assert not await _org_exists(realdb, partner)

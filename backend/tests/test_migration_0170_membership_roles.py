"""Migration 0170 against a real control plane: role grants move onto the
membership, deactivation is copied across once, a re-run and the downgrade
are clean, and a tenant database is untouched (#614 Phase 2, decisions §692).

The harness builds its control plane with ``create_all`` (the 0170 shape), so
the test first steps back with the downgrade, plants the cases that matter in
the 0169 shape, and runs the upgrade forward.
"""

from __future__ import annotations

import importlib.util
import uuid
from pathlib import Path

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine

REVISION = Path(__file__).resolve().parents[1] / "alembic/versions/0170_membership_roles.py"


def _load():
    spec = importlib.util.spec_from_file_location("_mig_0170", REVISION)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


async def _run(engine, fn) -> None:
    from alembic.operations import Operations
    from alembic.runtime.migration import MigrationContext

    async with engine.begin() as conn:

        def _do(sync_conn):
            with Operations.context(MigrationContext.configure(sync_conn)):
                fn()

        await conn.run_sync(_do)


async def _columns(engine) -> set[str]:
    async with engine.connect() as conn:
        return set(
            (
                await conn.execute(
                    text(
                        "SELECT column_name FROM information_schema.columns "
                        "WHERE table_schema = 'public' AND table_name = 'user_roles'"
                    )
                )
            )
            .scalars()
            .all()
        )


async def _roles_by_account_old(conn) -> dict:
    rows = (
        await conn.execute(
            text(
                "SELECT ur.user_id, array_agg(r.name ORDER BY r.name) "
                "FROM user_roles ur JOIN roles r ON r.id = ur.role_id GROUP BY ur.user_id"
            )
        )
    ).all()
    return {r[0]: list(r[1]) for r in rows}


async def _roles_by_account_new(conn) -> dict:
    rows = (
        await conn.execute(
            text(
                "SELECT m.user_id, array_agg(r.name ORDER BY r.name) "
                "FROM user_roles ur JOIN memberships m ON m.id = ur.membership_id "
                "JOIN roles r ON r.id = ur.role_id GROUP BY m.user_id"
            )
        )
    ).all()
    return {r[0]: list(r[1]) for r in rows}


@pytest.mark.asyncio
async def test_0170_moves_every_grant_onto_the_membership_and_copies_deactivation(realdb):
    mig = _load()
    engine = create_async_engine(realdb.control_db_url())
    org_id = realdb.info("a").org_id
    inactive_id = uuid.uuid4()
    erased_id = uuid.uuid4()
    try:
        await _run(engine, mig.downgrade)
        await _run(engine, mig.downgrade)  # idempotent
        assert "user_id" in await _columns(engine)
        assert "membership_id" not in await _columns(engine)

        async with engine.begin() as conn:
            # A deactivated account holding a role, in the 0169 shape: its
            # membership is active (Phase 1 never ended one).
            await conn.execute(
                text(
                    "INSERT INTO users (id, email, full_name, is_active, must_change_password, "
                    "organization_id, notification_prefs, device_tokens, mfa_enabled, "
                    "created_at, updated_at) VALUES (:id, :email, 'Gone', false, false, "
                    ":org, '{}', '{}', false, now(), now())"
                ),
                {
                    "id": inactive_id,
                    "email": f"gone-{inactive_id.hex[:10]}@example.test",
                    "org": org_id,
                },
            )
            await conn.execute(
                text(
                    "INSERT INTO memberships (id, user_id, organization_id, is_active, "
                    "accepted_at) VALUES (gen_random_uuid(), :id, :org, true, now())"
                ),
                {"id": inactive_id, "org": org_id},
            )
            await conn.execute(
                text(
                    "INSERT INTO user_roles (user_id, role_id) SELECT :id, id FROM roles "
                    "WHERE name = 'ap_manager' AND organization_id IS NULL"
                ),
                {"id": inactive_id},
            )
            await conn.execute(
                text(
                    "INSERT INTO users (id, email, full_name, is_active, must_change_password, "
                    "organization_id, notification_prefs, device_tokens, mfa_enabled, "
                    "created_at, updated_at) VALUES (:id, :email, 'Erased', false, false, "
                    ":org, '{}', '{}', false, now(), now())"
                ),
                {"id": erased_id, "email": f"erased+{erased_id}@redacted.invalid", "org": org_id},
            )
            before = await _roles_by_account_old(conn)
        assert before[inactive_id] == ["ap_manager"]

        await _run(engine, mig.upgrade)
        await _run(engine, mig.upgrade)  # idempotent: no error, nothing re-copied

        cols = await _columns(engine)
        assert "membership_id" in cols and "user_id" not in cols
        async with engine.connect() as conn:
            # Every account resolves exactly the role names it had.
            assert await _roles_by_account_new(conn) == before
            # Deactivation moved onto the membership, and the account switch
            # is handed back so a reactivation can let them in again.
            assert (
                await conn.execute(
                    text("SELECT is_active FROM memberships WHERE user_id = :id"),
                    {"id": inactive_id},
                )
            ).scalar_one() is False
            assert (
                await conn.execute(
                    text("SELECT is_active FROM users WHERE id = :id"), {"id": inactive_id}
                )
            ).scalar_one() is True
            # An erased account stays off: erasure is the account's own end.
            assert (
                await conn.execute(
                    text("SELECT is_active FROM users WHERE id = :id"), {"id": erased_id}
                )
            ).scalar_one() is False
            constraints = set(
                (
                    await conn.execute(
                        text(
                            "SELECT conname FROM pg_constraint "
                            "WHERE conrelid = 'user_roles'::regclass"
                        )
                    )
                )
                .scalars()
                .all()
            )
            assert constraints == {
                "user_roles_pkey",
                "user_roles_membership_id_fkey",
                "user_roles_role_id_fkey",
            }

        # Deleting a membership takes its grants with it (ON DELETE CASCADE).
        async with engine.begin() as conn:
            await conn.execute(
                text("DELETE FROM memberships WHERE user_id = :id"), {"id": inactive_id}
            )
            assert (
                await conn.execute(
                    text(
                        "SELECT count(*) FROM user_roles ur WHERE NOT EXISTS "
                        "(SELECT 1 FROM memberships m WHERE m.id = ur.membership_id)"
                    )
                )
            ).scalar_one() == 0
    finally:
        async with engine.begin() as conn:
            await conn.execute(
                text("DELETE FROM users WHERE id IN (:a, :b)"), {"a": inactive_id, "b": erased_id}
            )
        await _run(engine, mig.upgrade)
        await engine.dispose()


@pytest.mark.asyncio
async def test_0170_downgrade_refuses_a_grant_outside_the_home_workspace(realdb):
    """A second membership's grants cannot be squeezed back onto the account:
    the downgrade refuses rather than merge two workspaces' roles."""
    mig = _load()
    engine = create_async_engine(realdb.control_db_url())
    user_id = realdb.info("a").users["ap_clerk"]
    other_org = realdb.info("b").org_id
    membership_id = uuid.uuid4()
    try:
        async with engine.begin() as conn:
            await conn.execute(
                text(
                    "INSERT INTO memberships (id, user_id, organization_id, is_active, "
                    "accepted_at) VALUES (:m, :u, :o, true, now())"
                ),
                {"m": membership_id, "u": user_id, "o": other_org},
            )
            await conn.execute(
                text(
                    "INSERT INTO user_roles (membership_id, role_id) SELECT :m, id FROM roles "
                    "WHERE name = 'admin' AND organization_id IS NULL"
                ),
                {"m": membership_id},
            )
        with pytest.raises(Exception, match="outside the account's home"):
            await _run(engine, mig.downgrade)
        assert "membership_id" in await _columns(engine)
    finally:
        async with engine.begin() as conn:
            await conn.execute(text("DELETE FROM memberships WHERE id = :m"), {"m": membership_id})
        await engine.dispose()


@pytest.mark.asyncio
async def test_0170_is_a_no_op_on_a_tenant(realdb):
    from app.database import _make_tenant_url

    mig = _load()
    engine = create_async_engine(_make_tenant_url(realdb.info("a").db_name))
    try:
        await _run(engine, mig.upgrade)
        await _run(engine, mig.downgrade)
    finally:
        await engine.dispose()

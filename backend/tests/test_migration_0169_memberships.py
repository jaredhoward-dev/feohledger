"""Migration 0169 against a real control plane: the table, the backfill, a
re-run, the downgrade, and a no-op on a tenant database.

The realdb harness builds its control plane with ``create_all``, so
``memberships`` exists there without the revision ever running. This drops it
back to the previous schema and proves the upgrade gives every existing account
exactly one membership, in its home workspace, with the backfill's stated
values (decisions §682) — and that the role assignments it leaves where they
are still resolve the same effective roles. Always left upgraded so later tests
see the current schema. Whole-schema equality with the model is
``test_schema_build_parity.py``'s job.
"""

from __future__ import annotations

import importlib.util
import uuid
from pathlib import Path

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine

VERSIONS = Path(__file__).resolve().parents[1] / "alembic/versions"
REVISION = VERSIONS / "0169_memberships.py"
# 0170 re-keys user_roles by membership (Phase 2); this test steps back over
# it to reach 0169's schema, and forward again when done.
NEXT_REVISION = VERSIONS / "0170_membership_roles.py"


def _load(path: Path = REVISION):
    spec = importlib.util.spec_from_file_location(f"_mig_{path.stem}", path)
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


async def _table_exists(engine) -> bool:
    async with engine.connect() as conn:
        return (
            await conn.execute(
                text(
                    "SELECT 1 FROM information_schema.tables "
                    "WHERE table_schema = 'public' AND table_name = 'memberships'"
                )
            )
        ).scalar() is not None


async def _roles_by_user(engine) -> dict:
    async with engine.connect() as conn:
        rows = (
            await conn.execute(
                text(
                    "SELECT ur.user_id, array_agg(r.name ORDER BY r.name) "
                    "FROM user_roles ur JOIN roles r ON r.id = ur.role_id GROUP BY ur.user_id"
                )
            )
        ).all()
    return {r[0]: list(r[1]) for r in rows}


def _revisions_after(revision_path):
    """Every revision file numbered after ``revision_path``, in order."""
    number = int(revision_path.name[:4])
    return sorted(p for p in VERSIONS.glob("[0-9][0-9][0-9][0-9]_*.py") if int(p.name[:4]) > number)


@pytest.mark.asyncio
async def test_0169_creates_the_table_and_gives_every_account_one_membership(realdb):
    mig = _load()
    nxt = _load(NEXT_REVISION)
    engine = create_async_engine(realdb.control_db_url())
    await _run(engine, nxt.downgrade)
    # A deactivated account: its membership is still active, because Phase 1
    # never ends a membership (deactivation stays on users.is_active, §682).
    inactive_id = uuid.uuid4()
    try:
        roles_before = await _roles_by_user(engine)
        async with engine.begin() as conn:
            # 0205's table references memberships; the clean-up below re-creates it.
            await conn.execute(text("DROP TABLE IF EXISTS webauthn_credential_workspaces"))
            await conn.execute(text("DROP TABLE IF EXISTS memberships"))
            await conn.execute(
                text(
                    "INSERT INTO users (id, email, full_name, is_active, must_change_password, "
                    "organization_id, notification_prefs, device_tokens, mfa_enabled, "
                    "created_at, updated_at) VALUES (:id, :email, 'Inactive', false, false, "
                    ":org, '{}', '{}', false, now() - interval '1 day', now())"
                ),
                {
                    "id": inactive_id,
                    "email": f"inactive-{inactive_id.hex[:10]}@example.test",
                    "org": realdb.info("a").org_id,
                },
            )
        assert not await _table_exists(engine)

        await _run(engine, mig.upgrade)
        await _run(engine, mig.upgrade)  # idempotent: no second row, no error

        async with engine.connect() as conn:
            accounts = (await conn.execute(text("SELECT count(*) FROM users"))).scalar_one()
            assert accounts > 0  # the harness's role users at least
            # Exactly one membership per account, in its home workspace, with
            # the backfill's values: in force since the account was created,
            # active, invited by nobody on record.
            mismatched = (
                await conn.execute(
                    text(
                        "SELECT count(*) FROM users u LEFT JOIN memberships m "
                        "  ON m.user_id = u.id "
                        "WHERE m.id IS NULL "
                        "   OR m.organization_id <> u.organization_id "
                        "   OR m.is_active IS NOT TRUE "
                        "   OR m.created_at <> u.created_at "
                        "   OR m.accepted_at IS DISTINCT FROM u.created_at "
                        "   OR m.invited_by_id IS NOT NULL"
                    )
                )
            ).scalar_one()
            assert mismatched == 0
            inactive_membership = (
                await conn.execute(
                    text("SELECT is_active FROM memberships WHERE user_id = :id"),
                    {"id": inactive_id},
                )
            ).scalar_one()
            assert inactive_membership is True
            memberships = (
                await conn.execute(text("SELECT count(*) FROM memberships"))
            ).scalar_one()
            assert memberships == accounts

            # The model's names, so a migrated control plane matches create_all.
            constraints = set(
                (
                    await conn.execute(
                        text(
                            "SELECT conname FROM pg_constraint "
                            "WHERE conrelid = 'memberships'::regclass"
                        )
                    )
                )
                .scalars()
                .all()
            )
            assert constraints == {
                "memberships_pkey",
                "uq_memberships_user_org",
                "memberships_user_id_fkey",
                "memberships_organization_id_fkey",
                "memberships_invited_by_id_fkey",
            }

        # Roles were not moved (decisions §682): every account resolves the
        # same role names it did before the revision ran.
        assert await _roles_by_user(engine) == roles_before

        await _run(engine, mig.downgrade)
        await _run(engine, mig.downgrade)  # idempotent
        assert not await _table_exists(engine)
    finally:
        # Re-created and backfilled, as a migrated control plane is, then
        # re-keyed by 0170 and brought forward by EVERY later revision (each
        # is idempotent and control-plane gated), so later tests see the
        # current schema whatever revisions add to `memberships` after this
        # one. Naming them one by one left a later revision's columns
        # missing for the rest of the shard.
        await _run(engine, mig.upgrade)
        async with engine.begin() as conn:
            await conn.execute(text("DELETE FROM users WHERE id = :id"), {"id": inactive_id})
        await _run(engine, nxt.upgrade)
        for later in _revisions_after(NEXT_REVISION):
            await _run(engine, _load(later).upgrade)
        await engine.dispose()


@pytest.mark.asyncio
async def test_0169_is_a_no_op_on_a_tenant(realdb):
    from app.database import _make_tenant_url

    mig = _load()
    engine = create_async_engine(_make_tenant_url(realdb.info("a").db_name))
    try:
        await _run(engine, mig.upgrade)
        assert not await _table_exists(engine)
        await _run(engine, mig.downgrade)
    finally:
        await engine.dispose()

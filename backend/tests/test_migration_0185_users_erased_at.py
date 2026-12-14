"""Migration 0185 against a real control plane: the column, the backfill,
a re-run, the downgrade, and a no-op on a tenant database.

The realdb harness builds its control plane with ``create_all``, so the
column exists there without the revision ever running. This drops it back to
the previous schema, seeds the three shapes the backfill must tell apart, and
proves only an account that met the old rule (the tombstone address AND
switched off) is marked, dated by its ``updated_at`` (decisions §829). Always
left upgraded so later tests see the current schema. Whole-schema equality
with the model is ``test_schema_build_parity.py``'s job.
"""

from __future__ import annotations

import importlib.util
import uuid
from datetime import UTC, datetime
from pathlib import Path

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine

REVISION = Path(__file__).resolve().parents[1] / "alembic/versions/0185_users_erased_at.py"
ERASED_WHEN = datetime(2026, 11, 2, 9, 30, tzinfo=UTC)


def _load():
    spec = importlib.util.spec_from_file_location("_mig_0185", REVISION)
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


async def _column(engine) -> tuple | None:
    async with engine.connect() as conn:
        return (
            await conn.execute(
                text(
                    "SELECT is_nullable, data_type FROM information_schema.columns "
                    "WHERE table_schema = 'public' AND table_name = 'users' "
                    "AND column_name = 'erased_at'"
                )
            )
        ).one_or_none()


def test_0185_follows_0184():
    mig = _load()
    assert mig.revision == "0185_users_erased_at"
    assert mig.down_revision == "0184_bank_money_three_decimals"
    assert len(mig.revision) <= 32


@pytest.mark.asyncio
async def test_0185_adds_the_column_and_backfills_only_the_old_rule(realdb):
    mig = _load()
    org_id = realdb.info("a").org_id
    erased, live_shape, switched_off = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    rows = {
        # The old rule: tombstone address and switched off.
        erased: (f"erased+{erased}@redacted.invalid", False),
        # The address alone: a live account stays unmarked.
        live_shape: (f"erased+{live_shape}@redacted.invalid", True),
        # Switched off alone: a deactivated person is not erased.
        switched_off: (f"off-{switched_off}@example.test", False),
    }
    engine = create_async_engine(realdb.control_db_url())
    try:
        await _run(engine, mig.downgrade)
        assert await _column(engine) is None
        async with engine.begin() as conn:
            for uid, (email, active) in rows.items():
                await conn.execute(
                    text(
                        "INSERT INTO users (id, email, full_name, is_active, "
                        "must_change_password, mfa_enabled, organization_id, "
                        "created_at, updated_at) "
                        "VALUES (:id, :email, 'Probe', :active, false, false, :org, :at, :at)"
                    ),
                    {"id": uid, "email": email, "active": active, "org": org_id, "at": ERASED_WHEN},
                )

        await _run(engine, mig.upgrade)
        await _run(engine, mig.upgrade)  # idempotent
        assert tuple(await _column(engine)) == ("YES", "timestamp with time zone")
        async with engine.connect() as conn:
            got = dict(
                (
                    await conn.execute(
                        text("SELECT id, erased_at FROM users WHERE id = ANY(:ids)"),
                        {"ids": list(rows)},
                    )
                ).all()
            )
        assert got == {erased: ERASED_WHEN, live_shape: None, switched_off: None}

        await _run(engine, mig.downgrade)
        await _run(engine, mig.downgrade)  # idempotent
        assert await _column(engine) is None
    finally:
        await _run(engine, mig.upgrade)
        async with engine.begin() as conn:
            await conn.execute(text("DELETE FROM users WHERE id = ANY(:ids)"), {"ids": list(rows)})
        await engine.dispose()


@pytest.mark.asyncio
async def test_0185_is_a_no_op_on_a_tenant(realdb):
    from app.database import _make_tenant_url

    mig = _load()
    engine = create_async_engine(_make_tenant_url(realdb.info("a").db_name))
    try:
        await _run(engine, mig.upgrade)
        await _run(engine, mig.downgrade)
        async with engine.connect() as conn:
            users = (
                await conn.execute(
                    text(
                        "SELECT 1 FROM information_schema.tables "
                        "WHERE table_schema = 'public' AND table_name = 'users'"
                    )
                )
            ).scalar()
        assert users is None
    finally:
        await engine.dispose()

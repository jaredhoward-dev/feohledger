"""Migration 0157 runs against a real control plane: up, up again, down, and a
no-op on a tenant.

The realdb harness builds its control plane with ``create_all``, so
``assistant_user_usage`` exists there without the revision ever executing.
Nothing else proves 0157 creates it on a control plane at the previous schema
with the unique key the meter's upsert names, re-runs harmlessly, and no-ops on
a tenant database. Always left upgraded so later tests see the current schema.
Whole-schema equality with the model is `test_schema_build_parity.py`'s job.
"""

from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine

REVISION = Path(__file__).resolve().parents[1] / "alembic/versions/0157_assistant_user_usage.py"


def _load():
    spec = importlib.util.spec_from_file_location("_mig_0157", REVISION)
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
        return bool(
            (
                await conn.execute(
                    text(
                        "SELECT 1 FROM information_schema.tables "
                        "WHERE table_schema = 'public' AND table_name = 'assistant_user_usage'"
                    )
                )
            ).scalar()
        )


@pytest.mark.asyncio
async def test_0157_creates_the_meter_on_a_control_plane_at_the_previous_schema(realdb):
    mig = _load()
    engine = create_async_engine(realdb.control_db_url())
    try:
        await _run(engine, mig.downgrade)
        assert not await _table_exists(engine)

        await _run(engine, mig.upgrade)
        await _run(engine, mig.upgrade)  # idempotent: IF NOT EXISTS
        assert await _table_exists(engine)
        async with engine.connect() as conn:
            unique = (
                await conn.execute(
                    text(
                        "SELECT pg_get_constraintdef(oid) FROM pg_constraint "
                        "WHERE conname = 'uq_assistant_user_usage_org_user_period'"
                    )
                )
            ).scalar()
        # The upsert in `usage.record` names this constraint.
        assert unique == "UNIQUE (organization_id, user_id, period)"
    finally:
        await _run(engine, mig.upgrade)
        await engine.dispose()


@pytest.mark.asyncio
async def test_0157_is_a_no_op_on_a_tenant(realdb):
    from app.database import _make_tenant_url

    mig = _load()
    engine = create_async_engine(_make_tenant_url(realdb.info("a").db_name))
    try:
        await _run(engine, mig.upgrade)
        assert not await _table_exists(engine)
        await _run(engine, mig.downgrade)
    finally:
        await engine.dispose()

"""Migration 0159 runs against a real tenant: it adds
``intake_requests.material_editor_ids`` (nullable JSONB, no backfill — existing
rows stay NULL, decisions §141), a re-run is harmless, it reverses, and the
control plane is untouched.

The realdb harness builds each tenant with ``create_all``, so the column already
exists there; the test drops it to stand at the previous revision and always
leaves it upgraded so later tests see the current schema.
"""

from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine

REVISION = Path(__file__).resolve().parents[1] / "alembic/versions/0159_intake_editor_ids.py"


def _load():
    spec = importlib.util.spec_from_file_location("_mig_0159", REVISION)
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


async def _column_type(engine) -> str | None:
    async with engine.connect() as conn:
        return (
            await conn.execute(
                text(
                    "SELECT data_type FROM information_schema.columns "
                    "WHERE table_name = 'intake_requests' "
                    "AND column_name = 'material_editor_ids'"
                )
            )
        ).scalar()


@pytest.mark.asyncio
async def test_0159_adds_the_intake_editor_set_on_a_tenant(realdb):
    from app.database import _make_tenant_url

    mig = _load()
    assert mig.revision == "0159_intake_editor_ids"
    assert mig.down_revision == "0158_subscription_audits"
    assert len(mig.revision) <= 32

    engine = create_async_engine(_make_tenant_url(realdb.info("a").db_name))
    try:
        await _run(engine, mig.downgrade)
        assert await _column_type(engine) is None
        await _run(engine, mig.downgrade)  # idempotent down

        await _run(engine, mig.upgrade)
        await _run(engine, mig.upgrade)  # idempotent
        assert await _column_type(engine) == "jsonb"
        async with engine.connect() as conn:
            filled = (
                await conn.execute(
                    text(
                        "SELECT count(*) FROM intake_requests WHERE material_editor_ids IS NOT NULL"
                    )
                )
            ).scalar()
        assert filled == 0  # no backfill
    finally:
        await _run(engine, mig.upgrade)
        await engine.dispose()


@pytest.mark.asyncio
async def test_0159_is_a_no_op_on_the_control_plane(realdb):
    mig = _load()
    engine = create_async_engine(realdb.control_db_url())
    try:
        await _run(engine, mig.upgrade)
        assert await _column_type(engine) is None
    finally:
        await engine.dispose()

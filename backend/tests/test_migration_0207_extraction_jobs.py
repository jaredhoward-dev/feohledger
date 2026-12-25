"""Migration 0207 against a real tenant: the extraction queue table, equal to
what the model builds, a re-run, the downgrade, and a no-op on the control plane
(decisions §953). Always left upgraded so later tests see the current schema.
"""

from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine

REVISION = Path(__file__).resolve().parents[1] / "alembic/versions/0207_extraction_jobs.py"


def _load():
    spec = importlib.util.spec_from_file_location("_mig_0207", REVISION)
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


async def _shape(engine) -> tuple[set, set]:
    """The table's columns and its constraints, as Postgres states them."""
    async with engine.connect() as conn:
        columns = await conn.execute(
            text(
                "SELECT column_name, data_type, is_nullable, column_default "
                "FROM information_schema.columns "
                "WHERE table_schema = 'public' AND table_name = 'extraction_jobs'"
            )
        )
        constraints = await conn.execute(
            text(
                "SELECT c.conname, pg_get_constraintdef(c.oid) FROM pg_constraint c "
                "JOIN pg_class t ON t.oid = c.conrelid "
                "WHERE t.relname = 'extraction_jobs' AND c.contype IN ('p', 'f')"
            )
        )
        return {tuple(r) for r in columns}, {tuple(r) for r in constraints}


def test_0207_id_fits_the_version_column():
    mig = _load()
    assert mig.revision == REVISION.stem
    assert len(mig.revision) <= 32


@pytest.mark.asyncio
async def test_0207_builds_what_the_model_builds_and_reruns(realdb):
    from app.database import _make_tenant_url

    mig = _load()
    engine = create_async_engine(_make_tenant_url(realdb.info("a").db_name))
    try:
        from_the_model = await _shape(engine)
        assert len(from_the_model[0]) == 11
        await _run(engine, mig.downgrade)
        assert await _shape(engine) == (set(), set())
        await _run(engine, mig.upgrade)
        await _run(engine, mig.upgrade)
        assert await _shape(engine) == from_the_model
    finally:
        await _run(engine, mig.upgrade)
        await engine.dispose()


@pytest.mark.asyncio
async def test_0207_is_a_no_op_on_the_control_plane(realdb):
    mig = _load()
    engine = create_async_engine(realdb.control_db_url())
    try:
        await _run(engine, mig.upgrade)
        await _run(engine, mig.downgrade)
        assert await _shape(engine) == (set(), set())
    finally:
        await engine.dispose()

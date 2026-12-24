"""Migration 0206 against a real control plane: the table and the column, a
re-run, the downgrade, and a no-op on a tenant (decisions §952). Whole-schema
equality with the models is ``test_schema_build_parity.py``'s job."""

from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine

REVISION = Path(__file__).resolve().parents[1] / "alembic/versions/0206_email_change_requests.py"

pytestmark = pytest.mark.asyncio


def _load():
    spec = importlib.util.spec_from_file_location("_mig_0206", REVISION)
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


async def _present(engine) -> tuple[bool, bool]:
    async with engine.connect() as conn:
        table = await conn.scalar(text("SELECT to_regclass('public.email_change_requests')"))
        column = await conn.scalar(
            text(
                "SELECT 1 FROM information_schema.columns WHERE table_schema = 'public' "
                "AND table_name = 'users' AND column_name = 'email_changed_at'"
            )
        )
    return table is not None, column is not None


async def test_0206_builds_both_twice_over_and_drops_them(realdb):
    mig = _load()
    engine = create_async_engine(realdb.control_db_url())
    try:
        await _run(engine, mig.downgrade)
        assert await _present(engine) == (False, False)
        await _run(engine, mig.upgrade)
        await _run(engine, mig.upgrade)
        assert await _present(engine) == (True, True)
    finally:
        await _run(engine, mig.upgrade)
        await engine.dispose()


async def test_0206_is_a_no_op_on_a_tenant(realdb):
    from app.database import _make_tenant_url

    mig = _load()
    engine = create_async_engine(_make_tenant_url(realdb.info("a").db_name))
    try:
        await _run(engine, mig.upgrade)
        assert await _present(engine) == (False, False)
        await _run(engine, mig.downgrade)
    finally:
        await engine.dispose()

"""Migration 0198 against a real control plane: the column, a re-run, the
downgrade, and a no-op on a tenant database (decisions §918).

The realdb harness builds its control plane with ``create_all``, so the column
is there without the revision ever running: this downgrades first, and leaves
the current schema behind. Whole-schema equality with the model is
``test_schema_build_parity.py``'s job.
"""

from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine

REVISION = Path(__file__).resolve().parents[1] / "alembic/versions/0198_invitation_mail_sent_at.py"

pytestmark = pytest.mark.asyncio


def _load():
    spec = importlib.util.spec_from_file_location("_mig_0198", REVISION)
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


async def _column(engine):
    async with engine.connect() as conn:
        return (
            await conn.execute(
                text(
                    "SELECT data_type, is_nullable, column_default "
                    "FROM information_schema.columns WHERE table_schema = 'public' "
                    "AND table_name = 'membership_invitations' AND column_name = 'mail_sent_at'"
                )
            )
        ).first()


async def test_0198_adds_the_column_twice_over_and_drops_it(realdb):
    mig = _load()
    engine = create_async_engine(realdb.control_db_url())
    try:
        await _run(engine, mig.downgrade)
        assert await _column(engine) is None
        await _run(engine, mig.upgrade)
        await _run(engine, mig.upgrade)
        assert tuple(await _column(engine)) == ("timestamp with time zone", "YES", None)
    finally:
        await _run(engine, mig.upgrade)
        await engine.dispose()


async def test_0198_is_a_no_op_on_a_tenant(realdb):
    from app.database import _make_tenant_url

    mig = _load()
    engine = create_async_engine(_make_tenant_url(realdb.info("a").db_name))
    try:
        await _run(engine, mig.upgrade)
        assert await _column(engine) is None
        await _run(engine, mig.downgrade)
    finally:
        await engine.dispose()

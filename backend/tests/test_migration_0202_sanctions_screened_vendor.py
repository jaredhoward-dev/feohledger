"""Migration 0202 against a real tenant: the screened-vendor column and its index, a
re-run, the downgrade, and a no-op on the control plane (decisions §946).

The realdb harness builds a tenant with ``create_all``, so the column exists
there without the revision ever running. Always left upgraded so later tests
see the current schema. Whole-schema equality with the model is
``test_schema_build_parity.py``'s job.
"""

from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine

REVISION = (
    Path(__file__).resolve().parents[1] / "alembic/versions/0202_sanctions_screened_vendor.py"
)
COLUMNS = {"screened_vendor_id": ("YES", "uuid", None)}


def _load():
    spec = importlib.util.spec_from_file_location("_mig_0202", REVISION)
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


async def _columns(engine) -> dict:
    async with engine.connect() as conn:
        rows = await conn.execute(
            text(
                "SELECT column_name, is_nullable, data_type, character_maximum_length "
                "FROM information_schema.columns WHERE table_schema = 'public' "
                "AND table_name = 'sanctions_checks' AND column_name = ANY(:names)"
            ),
            {"names": list(COLUMNS)},
        )
        return {name: tuple(rest) for name, *rest in rows}


async def _indexed(engine) -> bool:
    async with engine.connect() as conn:
        return (
            await conn.execute(
                text(
                    "SELECT 1 FROM pg_indexes WHERE schemaname = 'public' "
                    "AND indexname = 'ix_sanctions_checks_screened_vendor_id'"
                )
            )
        ).scalar() is not None


def test_0202_follows_the_current_head():
    mig = _load()
    assert mig.revision == "0202_sanctions_screened_vendor"
    assert mig.down_revision == "0198_invitation_mail_sent_at"
    assert len(mig.revision) <= 32


def test_0202_builds_what_the_model_declares():
    """A fresh tenant comes from ``create_all``: the same column."""
    from sqlalchemy.dialects import postgresql

    from app.models.sanctions_check import SanctionsCheck

    declared = {
        name: SanctionsCheck.__table__.c[name].type.compile(postgresql.dialect())
        for name in COLUMNS
    }
    assert declared == {"screened_vendor_id": "UUID"}
    assert all(SanctionsCheck.__table__.c[name].nullable for name in COLUMNS)


@pytest.mark.asyncio
async def test_0202_adds_and_drops_the_column_idempotently(realdb):
    from app.database import _make_tenant_url

    mig = _load()
    engine = create_async_engine(_make_tenant_url(realdb.info("a").db_name))
    try:
        await _run(engine, mig.downgrade)
        await _run(engine, mig.downgrade)
        assert await _columns(engine) == {}
        assert not await _indexed(engine)
        await _run(engine, mig.upgrade)
        await _run(engine, mig.upgrade)
        assert await _columns(engine) == COLUMNS
        assert await _indexed(engine)
    finally:
        await _run(engine, mig.upgrade)
        await engine.dispose()


@pytest.mark.asyncio
async def test_0202_is_a_no_op_on_the_control_plane(realdb):
    mig = _load()
    engine = create_async_engine(realdb.control_db_url())
    try:
        await _run(engine, mig.upgrade)
        await _run(engine, mig.downgrade)
        assert await _columns(engine) == {}
    finally:
        await engine.dispose()

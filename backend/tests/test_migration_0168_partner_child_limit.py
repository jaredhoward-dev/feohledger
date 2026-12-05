"""Migration 0168 against a real control plane: both columns, a re-run, the
downgrade, and a no-op on a tenant database.

The realdb harness builds its control plane with ``create_all``, so the columns
exist there without the revision ever running. This drops them back to the
previous schema and proves the upgrade adds ``partner_child_limit`` (nullable,
no default: NULL = the platform default), ``provisioned_by_org_id`` (nullable,
no foreign key) and ``partner_children_provisioned`` (NOT NULL DEFAULT 0,
every existing org starting at 0 — decisions §679). Always
left upgraded so later tests see the current schema. Whole-schema equality with
the model is ``test_schema_build_parity.py``'s job.
"""

from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine

REVISION = Path(__file__).resolve().parents[1] / "alembic/versions/0168_partner_child_limit.py"
_COLUMNS = ("partner_child_limit", "partner_children_provisioned", "provisioned_by_org_id")


def _load():
    spec = importlib.util.spec_from_file_location("_mig_0168", REVISION)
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
        rows = (
            await conn.execute(
                text(
                    "SELECT column_name, is_nullable, column_default, data_type "
                    "FROM information_schema.columns "
                    "WHERE table_schema = 'public' AND table_name = 'organizations' "
                    "AND column_name = ANY(:names)"
                ),
                {"names": list(_COLUMNS)},
            )
        ).all()
    return {r[0]: (r[1], r[2], r[3]) for r in rows}


def test_0168_follows_0167():
    mig = _load()
    assert mig.revision == "0168_partner_child_limit"
    assert mig.down_revision == "0167_change_request_supplier_msg"
    assert len(mig.revision) <= 32


@pytest.mark.asyncio
async def test_0168_adds_both_columns_idempotently(realdb):
    mig = _load()
    a = realdb.info("a").org_id
    engine = create_async_engine(realdb.control_db_url())
    try:
        await _run(engine, mig.downgrade)
        assert await _columns(engine) == {}

        await _run(engine, mig.upgrade)
        await _run(engine, mig.upgrade)  # idempotent
        assert await _columns(engine) == {
            "partner_child_limit": ("YES", None, "integer"),
            "partner_children_provisioned": ("NO", "0", "integer"),
            "provisioned_by_org_id": ("YES", None, "uuid"),
        }
        async with engine.connect() as conn:
            row = (
                await conn.execute(
                    text(
                        "SELECT partner_child_limit, partner_children_provisioned, "
                        "provisioned_by_org_id "
                        "FROM organizations WHERE id = :a"
                    ),
                    {"a": a},
                )
            ).one()
        assert tuple(row) == (None, 0, None)

        await _run(engine, mig.downgrade)
        await _run(engine, mig.downgrade)  # idempotent
        assert await _columns(engine) == {}
    finally:
        await _run(engine, mig.upgrade)
        await engine.dispose()


@pytest.mark.asyncio
async def test_0168_is_a_no_op_on_a_tenant(realdb):
    from app.database import _make_tenant_url

    mig = _load()
    engine = create_async_engine(_make_tenant_url(realdb.info("a").db_name))
    try:
        await _run(engine, mig.upgrade)
        async with engine.connect() as conn:
            present = (
                await conn.execute(
                    text(
                        "SELECT 1 FROM information_schema.tables "
                        "WHERE table_schema = 'public' AND table_name = 'organizations'"
                    )
                )
            ).scalar()
        assert present is None
        await _run(engine, mig.downgrade)
    finally:
        await engine.dispose()

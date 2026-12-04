"""Migration 0162 runs against a real tenant: it adds
``purchase_orders.contract_id`` (nullable FK → contracts, ON DELETE SET NULL,
indexed) and ``purchase_orders.contract_request_key`` with its per-contract
partial unique index, no backfill (decisions §141); a re-run is harmless, it
reverses, and the control plane is untouched.

The realdb harness builds each tenant with ``create_all``, so the columns
already exist there; the test drops them to stand at the previous revision and
always leaves the tenant upgraded so later tests see the current schema.
"""

from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine

REVISION = Path(__file__).resolve().parents[1] / "alembic/versions/0162_po_contract_link.py"


def _load():
    spec = importlib.util.spec_from_file_location("_mig_0162", REVISION)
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


async def _shape(engine) -> dict:
    async with engine.connect() as conn:
        columns = {
            name: dtype
            for name, dtype in (
                await conn.execute(
                    text(
                        "SELECT column_name, data_type FROM information_schema.columns "
                        "WHERE table_name = 'purchase_orders' "
                        "AND column_name IN ('contract_id', 'contract_request_key')"
                    )
                )
            ).all()
        }
        indexes = set(
            (
                await conn.execute(
                    text(
                        "SELECT indexname FROM pg_indexes WHERE tablename = 'purchase_orders' "
                        "AND indexname IN ('ix_purchase_orders_contract_id', "
                        "'uq_purchase_orders_contract_request_key')"
                    )
                )
            ).scalars()
        )
        fk = (
            await conn.execute(
                text(
                    "SELECT confdeltype::text FROM pg_constraint "
                    "WHERE conname = 'purchase_orders_contract_id_fkey'"
                )
            )
        ).scalar()
    return {"columns": columns, "indexes": indexes, "fk_on_delete": fk}


@pytest.mark.asyncio
async def test_0162_links_a_po_to_its_contract_on_a_tenant(realdb):
    from app.database import _make_tenant_url

    mig = _load()
    assert mig.revision == "0162_po_contract_link"
    assert mig.down_revision == "0161_punchout_currency_null"
    assert len(mig.revision) <= 32

    engine = create_async_engine(_make_tenant_url(realdb.info("a").db_name))
    try:
        # create_all's shape is the migration's shape (model parity).
        built = await _shape(engine)
        await _run(engine, mig.downgrade)
        assert await _shape(engine) == {"columns": {}, "indexes": set(), "fk_on_delete": None}
        await _run(engine, mig.downgrade)  # idempotent down

        await _run(engine, mig.upgrade)
        await _run(engine, mig.upgrade)  # idempotent
        migrated = await _shape(engine)
        assert migrated == built
        assert migrated == {
            "columns": {"contract_id": "uuid", "contract_request_key": "character varying"},
            "indexes": {
                "ix_purchase_orders_contract_id",
                "uq_purchase_orders_contract_request_key",
            },
            "fk_on_delete": "n",  # SET NULL
        }
        async with engine.connect() as conn:
            filled = (
                await conn.execute(
                    text("SELECT count(*) FROM purchase_orders WHERE contract_id IS NOT NULL")
                )
            ).scalar()
        assert filled == 0  # no backfill
    finally:
        await _run(engine, mig.upgrade)
        await engine.dispose()


@pytest.mark.asyncio
async def test_0162_is_a_no_op_on_the_control_plane(realdb):
    mig = _load()
    engine = create_async_engine(realdb.control_db_url())
    try:
        await _run(engine, mig.upgrade)
        assert (await _shape(engine))["columns"] == {}
    finally:
        await engine.dispose()

"""Migration 0155 runs against a real tenant: it adds ``invoices.pending_since``,
backfills it from ``updated_at`` for the rows ``pending`` now and leaves every
other row NULL, a re-run is harmless, it reverses, and the control plane is
untouched.

The realdb harness builds each tenant with ``create_all``, so the column already
exists there; the test drops it to stand at the previous revision and always
leaves it upgraded so later tests see the current schema.
"""

from __future__ import annotations

import importlib.util
import uuid
from pathlib import Path

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine

REVISION = Path(__file__).resolve().parents[1] / "alembic/versions/0155_invoice_pending_since.py"


def _load():
    spec = importlib.util.spec_from_file_location("_mig_0155", REVISION)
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


async def _has_column(engine) -> bool:
    async with engine.connect() as conn:
        return (
            await conn.execute(
                text(
                    "SELECT 1 FROM information_schema.columns "
                    "WHERE table_name = 'invoices' AND column_name = 'pending_since'"
                )
            )
        ).scalar() is not None


async def _insert(engine, status: str) -> uuid.UUID:
    inv_id = uuid.uuid4()
    async with engine.begin() as conn:
        await conn.execute(
            text(
                "INSERT INTO invoices (id, correlation_id, invoice_number, vendor_name, amount, "
                "status, organization_id, created_at, updated_at) VALUES (:id, :cid, :num, "
                "'Acme', 10, :status, :org, now() - interval '3 hours', "
                "now() - interval '1 hour')"
            ),
            {
                "id": inv_id,
                "cid": uuid.uuid4(),
                "num": f"MIG155-{inv_id.hex[:8]}",
                "status": status,
                "org": uuid.uuid4(),
            },
        )
    return inv_id


@pytest.mark.asyncio
async def test_0155_adds_and_backfills_pending_since_on_a_tenant(realdb):
    from app.database import _make_tenant_url

    mig = _load()
    assert mig.revision == "0155_invoice_pending_since"
    assert len(mig.revision) <= 32

    engine = create_async_engine(_make_tenant_url(realdb.info("a").db_name))
    try:
        await _run(engine, mig.downgrade)
        assert not await _has_column(engine)
        await _run(engine, mig.downgrade)  # idempotent down

        pending = await _insert(engine, "pending")
        failed = await _insert(engine, "failed")

        await _run(engine, mig.upgrade)
        await _run(engine, mig.upgrade)  # idempotent
        assert await _has_column(engine)

        async with engine.connect() as conn:
            rows = dict(
                (
                    await conn.execute(
                        text(
                            "SELECT id, pending_since = updated_at FROM invoices "
                            "WHERE id IN (:p, :f)"
                        ),
                        {"p": pending, "f": failed},
                    )
                ).all()
            )
        # A pending row gets its last write, no earlier than its entry into
        # pending; a row whose pending spell is over has no honest value.
        assert rows[pending] is True
        assert rows[failed] is None
    finally:
        await _run(engine, mig.upgrade)
        async with engine.begin() as conn:
            await conn.execute(text("DELETE FROM invoices WHERE invoice_number LIKE 'MIG155-%'"))
        await engine.dispose()


@pytest.mark.asyncio
async def test_0155_is_a_no_op_on_the_control_plane(realdb):
    mig = _load()
    engine = create_async_engine(realdb.control_db_url())
    try:
        await _run(engine, mig.upgrade)
        assert not await _has_column(engine)
    finally:
        await engine.dispose()

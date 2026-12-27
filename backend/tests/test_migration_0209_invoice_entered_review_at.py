"""Migration 0209 runs against a real tenant: it adds the nullable
``invoices.entered_review_at`` with no default and no backfill (a row already
stored, in review or not, stays NULL), a re-run is harmless, it reverses, and
the control plane is untouched (decisions §978).

The realdb harness builds each tenant with ``create_all``, so the column already
exists there: the test downgrades first to stand at the previous revision, and
it always leaves the column upgraded so later tests see the current schema.
"""

from __future__ import annotations

import importlib.util
import uuid
from pathlib import Path

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine

REVISION = (
    Path(__file__).resolve().parents[1] / "alembic/versions/0209_invoice_entered_review_at.py"
)


def _load():
    spec = importlib.util.spec_from_file_location("_mig_0209", REVISION)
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


async def _column(engine) -> tuple[str, str, str | None] | None:
    """``(data_type, is_nullable, column_default)``, or ``None`` when absent."""
    async with engine.connect() as conn:
        row = (
            await conn.execute(
                text(
                    "SELECT data_type, is_nullable, column_default "
                    "FROM information_schema.columns "
                    "WHERE table_name = 'invoices' AND column_name = 'entered_review_at'"
                )
            )
        ).one_or_none()
    return tuple(row) if row is not None else None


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
                "num": f"MIG209-{inv_id.hex[:8]}",
                "status": status,
                "org": uuid.uuid4(),
            },
        )
    return inv_id


def test_0209_follows_0208_and_its_id_fits():
    mig = _load()
    assert mig.revision == "0209_invoice_entered_review_at"
    assert mig.down_revision == "0208_invoice_review_round"
    assert len(mig.revision) <= 32
    assert REVISION.stem == mig.revision


@pytest.mark.asyncio
async def test_0209_adds_the_column_and_backfills_nothing(realdb):
    from app.database import _make_tenant_url

    mig = _load()
    engine = create_async_engine(_make_tenant_url(realdb.info("a").db_name))
    try:
        await _run(engine, mig.downgrade)
        assert await _column(engine) is None
        await _run(engine, mig.downgrade)  # idempotent down

        in_review = await _insert(engine, "ready_for_review")
        paid = await _insert(engine, "paid")

        await _run(engine, mig.upgrade)
        await _run(engine, mig.upgrade)  # idempotent
        assert await _column(engine) == ("timestamp with time zone", "YES", None)

        async with engine.connect() as conn:
            rows = dict(
                (
                    await conn.execute(
                        text("SELECT id, entered_review_at FROM invoices WHERE id IN (:r, :p)"),
                        {"r": in_review, "p": paid},
                    )
                ).all()
            )
        # No honest entry time exists for a stored row, in review or not: NULL
        # leaves the reader on the audit trail, as before.
        assert rows == {in_review: None, paid: None}
    finally:
        await _run(engine, mig.upgrade)
        async with engine.begin() as conn:
            await conn.execute(text("DELETE FROM invoices WHERE invoice_number LIKE 'MIG209-%'"))
        await engine.dispose()


@pytest.mark.asyncio
async def test_0209_is_a_no_op_on_the_control_plane(realdb):
    mig = _load()
    engine = create_async_engine(realdb.control_db_url())
    try:
        await _run(engine, mig.upgrade)
        assert await _column(engine) is None
    finally:
        await engine.dispose()

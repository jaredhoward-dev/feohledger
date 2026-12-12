"""Migration 0181 runs against a real tenant: it adds
``expenses.keep_receipts_on_delete``, marks every line that already exists
(their history is unknown, and unknown deletes nothing), defaults later lines
to ``false``, a re-run backfills nothing again, it reverses, and the control
plane is untouched (decisions §793).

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

REVISION = Path(__file__).resolve().parents[1] / "alembic/versions/0181_expense_keep_receipts.py"


def _load():
    spec = importlib.util.spec_from_file_location("_mig_0181", REVISION)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_0181_revision_id_and_chain():
    mig = _load()
    assert mig.revision == "0181_expense_keep_receipts"
    assert len(mig.revision) <= 32
    assert REVISION.stem == mig.revision
    assert mig.down_revision == "0180_payments_date_index"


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
                    "WHERE table_name = 'expenses' AND column_name = 'keep_receipts_on_delete'"
                )
            )
        ).scalar() is not None


async def _insert(engine) -> uuid.UUID:
    eid = uuid.uuid4()
    async with engine.begin() as conn:
        await conn.execute(
            text(
                "INSERT INTO expenses (id, expense_date, amount, currency, status, payment_method, "
                "reimbursable, organization_id, merchant, created_at, updated_at) VALUES (:id, "
                "'2026-06-01', 10, 'USD', 'draft', 'out_of_pocket', true, :org, 'MIG181', "
                "now(), now())"
            ),
            {"id": eid, "org": uuid.uuid4()},
        )
    return eid


async def _kept(engine, eid: uuid.UUID) -> bool:
    async with engine.connect() as conn:
        return (
            await conn.execute(
                text("SELECT keep_receipts_on_delete FROM expenses WHERE id = :id"), {"id": eid}
            )
        ).scalar_one()


@pytest.mark.asyncio
async def test_0181_marks_existing_lines_and_defaults_new_ones_to_false(realdb):
    from app.database import _make_tenant_url

    mig = _load()
    engine = create_async_engine(_make_tenant_url(realdb.info("a").db_name))
    try:
        await _run(engine, mig.downgrade)
        assert not await _has_column(engine)
        await _run(engine, mig.downgrade)  # idempotent down

        existing = await _insert(engine)
        await _run(engine, mig.upgrade)
        assert await _has_column(engine)
        assert await _kept(engine, existing) is True

        later = await _insert(engine)
        assert await _kept(engine, later) is False
        await _run(engine, mig.upgrade)  # a re-run backfills nothing
        assert await _kept(engine, later) is False
        assert await _kept(engine, existing) is True
    finally:
        await _run(engine, mig.upgrade)
        async with engine.begin() as conn:
            await conn.execute(text("DELETE FROM expenses WHERE merchant = 'MIG181'"))
        await engine.dispose()


@pytest.mark.asyncio
async def test_0181_is_a_no_op_on_the_control_plane(realdb):
    mig = _load()
    engine = create_async_engine(realdb.control_db_url())
    try:
        await _run(engine, mig.upgrade)
        assert not await _has_column(engine)
    finally:
        await engine.dispose()

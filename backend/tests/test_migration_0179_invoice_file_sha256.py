"""Migration 0179 runs against a real tenant: it adds ``invoices.file_sha256``
and its index, leaves every existing row NULL (no object is re-read to
backfill a digest), a re-run is harmless, it reverses, and the control plane
is untouched.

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

REVISION = Path(__file__).resolve().parents[1] / "alembic/versions/0179_invoice_file_sha256.py"


def _load():
    spec = importlib.util.spec_from_file_location("_mig_0179", REVISION)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_0179_revision_id_and_chain():
    """Static: id length, filename parity and the parent it chains on."""
    mig = _load()
    assert mig.revision == "0179_invoice_file_sha256"
    assert len(mig.revision) <= 32
    assert REVISION.stem == mig.revision
    assert mig.down_revision == "0178_membership_preferences"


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
                    "WHERE table_name = 'invoices' AND column_name = 'file_sha256'"
                )
            )
        ).scalar() is not None


async def _has_index(engine) -> bool:
    async with engine.connect() as conn:
        return (
            await conn.execute(
                text(
                    "SELECT 1 FROM pg_indexes WHERE tablename = 'invoices' "
                    "AND indexname = 'ix_invoices_file_sha256'"
                )
            )
        ).scalar() is not None


async def _insert(engine) -> uuid.UUID:
    inv_id = uuid.uuid4()
    async with engine.begin() as conn:
        await conn.execute(
            text(
                "INSERT INTO invoices (id, correlation_id, invoice_number, vendor_name, amount, "
                "status, organization_id, created_at, updated_at) VALUES (:id, :cid, :num, "
                "'Acme', 10, 'new', :org, now(), now())"
            ),
            {
                "id": inv_id,
                "cid": uuid.uuid4(),
                "num": f"MIG179-{inv_id.hex[:8]}",
                "org": uuid.uuid4(),
            },
        )
    return inv_id


@pytest.mark.asyncio
async def test_0179_adds_the_column_and_index_without_a_backfill(realdb):
    from app.database import _make_tenant_url

    mig = _load()
    engine = create_async_engine(_make_tenant_url(realdb.info("a").db_name))
    try:
        await _run(engine, mig.downgrade)
        assert not await _has_column(engine)
        assert not await _has_index(engine)
        await _run(engine, mig.downgrade)  # idempotent down

        existing = await _insert(engine)

        await _run(engine, mig.upgrade)
        await _run(engine, mig.upgrade)  # idempotent
        assert await _has_column(engine)
        assert await _has_index(engine)

        async with engine.connect() as conn:
            digest = (
                await conn.execute(
                    text("SELECT file_sha256 FROM invoices WHERE id = :id"), {"id": existing}
                )
            ).scalar_one()
        # No object was re-read: a bill stored before the column stays unmatched.
        assert digest is None
    finally:
        await _run(engine, mig.upgrade)
        async with engine.begin() as conn:
            await conn.execute(text("DELETE FROM invoices WHERE invoice_number LIKE 'MIG179-%'"))
        await engine.dispose()


@pytest.mark.asyncio
async def test_0179_is_a_no_op_on_the_control_plane(realdb):
    mig = _load()
    engine = create_async_engine(realdb.control_db_url())
    try:
        await _run(engine, mig.upgrade)
        assert not await _has_column(engine)
    finally:
        await engine.dispose()

"""Migration 0160 runs against a real tenant: it adds the partial unique index
``uq_vendor_change_requests_one_pending`` on ``(vendor_id, change_type) WHERE
status = 'pending'``, refuses (changing nothing) when a tenant already holds
duplicate pending rows, a re-run is harmless, it reverses, and the control plane
is untouched.

The realdb harness builds each tenant with ``create_all``, so the index already
exists there; the test drops it to stand at the previous revision and always
leaves it upgraded so later tests see the current schema.
"""

from __future__ import annotations

import importlib.util
import uuid
from pathlib import Path

import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import create_async_engine

REVISION = Path(__file__).resolve().parents[1] / "alembic/versions/0160_vcr_one_pending.py"
INDEX = "uq_vendor_change_requests_one_pending"


def _load():
    spec = importlib.util.spec_from_file_location("_mig_0160", REVISION)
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


async def _indexdef(engine) -> str | None:
    async with engine.connect() as conn:
        return (
            await conn.execute(
                text("SELECT indexdef FROM pg_indexes WHERE indexname = :n"), {"n": INDEX}
            )
        ).scalar()


async def _insert_request(conn, vendor_id, change_type: str, status: str = "pending"):
    await conn.execute(
        text(
            "INSERT INTO vendor_change_requests "
            "(id, vendor_id, organization_id, change_type, status, proposed_value, "
            " created_at, updated_at) "
            "VALUES (:id, :v, :o, :t, :s, '{}'::jsonb, now(), now())"
        ),
        {"id": uuid.uuid4(), "v": vendor_id, "o": uuid.uuid4(), "t": change_type, "s": status},
    )


async def _a_vendor_id(engine):
    from sqlalchemy.ext.asyncio import AsyncSession

    from app.models.vendor import Vendor

    async with AsyncSession(engine) as session:
        vendor_id = uuid.uuid4()
        session.add(
            Vendor(id=vendor_id, name="Migration 0160 vendor", organization_id=uuid.uuid4())
        )
        await session.commit()
        return vendor_id


@pytest.mark.asyncio
async def test_0160_adds_the_one_pending_index_on_a_tenant(realdb):
    from app.database import _make_tenant_url

    mig = _load()
    assert mig.revision == "0160_vcr_one_pending"
    assert mig.down_revision == "0159_intake_editor_ids"
    assert len(mig.revision) <= 32

    engine = create_async_engine(_make_tenant_url(realdb.info("a").db_name))
    try:
        built_by_create_all = await _indexdef(engine)
        assert built_by_create_all is not None

        await _run(engine, mig.downgrade)
        assert await _indexdef(engine) is None
        await _run(engine, mig.downgrade)  # idempotent down

        await _run(engine, mig.upgrade)
        await _run(engine, mig.upgrade)  # idempotent
        assert await _indexdef(engine) == built_by_create_all
        assert "UNIQUE" in built_by_create_all
        assert "WHERE" in built_by_create_all and "pending" in built_by_create_all

        vendor_id = await _a_vendor_id(engine)
        async with engine.begin() as conn:
            await conn.execute(text("DELETE FROM vendor_change_requests"))
            # One pending row per type, and any number of decided ones.
            for change_type in ("bank_details", "tax_id", "email"):
                await _insert_request(conn, vendor_id, change_type)
                await _insert_request(conn, vendor_id, change_type, "approved")
                await _insert_request(conn, vendor_id, change_type, "rejected")
        for change_type in ("bank_details", "tax_id", "email"):
            with pytest.raises(IntegrityError):
                async with engine.begin() as conn:
                    await _insert_request(conn, vendor_id, change_type)
    finally:
        async with engine.begin() as conn:
            await conn.execute(text("DELETE FROM vendor_change_requests"))
            await conn.execute(text("DELETE FROM vendors WHERE name = 'Migration 0160 vendor'"))
        await _run(engine, mig.upgrade)
        await engine.dispose()


@pytest.mark.asyncio
async def test_0160_refuses_a_tenant_with_duplicate_pending_requests(realdb):
    """Duplicates are a reviewer's call, so the migration stops, names the
    count and the remedy, and changes nothing."""
    from app.database import _make_tenant_url

    mig = _load()
    engine = create_async_engine(_make_tenant_url(realdb.info("a").db_name))
    try:
        await _run(engine, mig.downgrade)
        vendor_id = await _a_vendor_id(engine)
        async with engine.begin() as conn:
            await conn.execute(text("DELETE FROM vendor_change_requests"))
            await _insert_request(conn, vendor_id, "bank_details")
            await _insert_request(conn, vendor_id, "bank_details")
            await _insert_request(conn, vendor_id, "tax_id")

        with pytest.raises(RuntimeError) as exc:
            await _run(engine, mig.upgrade)
        message = str(exc.value)
        assert "1 (vendor, change type) pair(s)" in message
        assert "/reject" in message
        assert f"{vendor_id}/bank_details" in message
        assert await _indexdef(engine) is None
        async with engine.connect() as conn:
            pending = (
                await conn.execute(
                    text("SELECT count(*) FROM vendor_change_requests WHERE status = 'pending'")
                )
            ).scalar()
        assert pending == 3  # nothing resolved on anyone's behalf
    finally:
        async with engine.begin() as conn:
            await conn.execute(text("DELETE FROM vendor_change_requests"))
            await conn.execute(text("DELETE FROM vendors WHERE name = 'Migration 0160 vendor'"))
        await _run(engine, mig.upgrade)
        await engine.dispose()


@pytest.mark.asyncio
async def test_0160_is_a_no_op_on_the_control_plane(realdb):
    mig = _load()
    engine = create_async_engine(realdb.control_db_url())
    try:
        await _run(engine, mig.upgrade)
        assert await _indexdef(engine) is None
    finally:
        await engine.dispose()

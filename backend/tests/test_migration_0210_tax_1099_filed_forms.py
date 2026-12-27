"""Migration 0210 against a real tenant: the table, a re-run, no backfill for a
filing already stored, the cascade, and a no-op on the control plane (decisions
§984). Whole-schema equality with the model is ``test_schema_build_parity.py``'s
job. Always left upgraded so later tests see the current schema.
"""

from __future__ import annotations

import importlib.util
import uuid
from pathlib import Path

import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import create_async_engine

REVISION = Path(__file__).resolve().parents[1] / "alembic/versions/0210_tax_1099_filed_forms.py"
TABLE = "tax_1099_filed_forms"


def _load():
    spec = importlib.util.spec_from_file_location("_mig_0210", REVISION)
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


async def _exists(engine) -> bool:
    async with engine.connect() as conn:
        return await conn.scalar(text(f"SELECT to_regclass('public.{TABLE}') IS NOT NULL"))


def test_0210_follows_0209():
    mig = _load()
    assert mig.revision == "0210_tax_1099_filed_forms"
    assert mig.down_revision == "0209_invoice_entered_review_at"
    assert len(mig.revision) <= 32


@pytest.mark.asyncio
async def test_0210_creates_the_table_and_fills_nothing_in(realdb):
    from app.database import _make_tenant_url

    mig = _load()
    engine = create_async_engine(_make_tenant_url(realdb.info("a").db_name))
    filing, vendor = uuid.uuid4(), uuid.uuid4()
    form = text(
        f"INSERT INTO {TABLE} (id, filing_id, vendor_id, form_type, amount, box_amounts) "
        "VALUES (gen_random_uuid(), :f, :v, '1099-NEC', 900.55, '{\"NEC-1\": \"900.55\"}')"
    )
    try:
        await _run(engine, mig.downgrade)
        await _run(engine, mig.downgrade)
        assert await _exists(engine) is False
        async with engine.begin() as conn:
            await conn.execute(
                text(
                    "INSERT INTO tax_1099_filings (id, organization_id, tax_year, provider, "
                    "idempotency_key, status, submitted_count, accepted_count, rejected_count, "
                    "result) VALUES (:id, :org, 2026, 'mock', 'old', 'accepted', 1, 1, 0, "
                    "CAST(:result AS jsonb))"
                ),
                {
                    "id": filing,
                    "org": realdb.info("a").org_id,
                    "result": f'{{"box_breakdown": [{{"vendor_id": "{vendor}"}}]}}',
                },
            )

        await _run(engine, mig.upgrade)
        await _run(engine, mig.upgrade)
        async with engine.begin() as conn:
            assert await conn.scalar(text(f"SELECT count(*) FROM {TABLE}")) == 0
            await conn.execute(form, {"f": filing, "v": vendor})
        with pytest.raises(IntegrityError):
            async with engine.begin() as conn:
                await conn.execute(form, {"f": filing, "v": vendor})
        async with engine.begin() as conn:
            await conn.execute(text("DELETE FROM tax_1099_filings WHERE id = :f"), {"f": filing})
            assert await conn.scalar(text(f"SELECT count(*) FROM {TABLE}")) == 0
    finally:
        await _run(engine, mig.upgrade)
        await engine.dispose()


@pytest.mark.asyncio
async def test_0210_is_a_no_op_on_the_control_plane(realdb):
    mig = _load()
    engine = create_async_engine(realdb.control_db_url())
    try:
        await _run(engine, mig.upgrade)
        assert await _exists(engine) is False
    finally:
        await engine.dispose()

"""Migration 0211 — which values an ERP sync supplied (decisions §1040). Rows
from before it cannot be attributed, so each one an ERP may have written is
marked unknown, and nothing else is."""

from __future__ import annotations

import importlib.util
import uuid
from decimal import Decimal
from pathlib import Path

from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine

from app.database import _make_tenant_url
from app.models.gl_account import GLAccount
from app.models.invoice import Invoice
from app.models.vendor import Vendor

VERSIONS = Path(__file__).resolve().parents[1] / "alembic/versions"


def _load(name: str):
    spec = importlib.util.spec_from_file_location(f"_mig_{name}", VERSIONS / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_the_two_revisions_chain():
    fields, clock = _load("0211_erp_field_origins"), _load("0212_erp_data_deletions")
    assert clock.down_revision == fields.revision
    assert max(len(fields.revision), len(clock.revision)) <= 32


async def _run(engine, fn) -> None:
    from alembic.operations import Operations
    from alembic.runtime.migration import MigrationContext

    async with engine.begin() as conn:

        def _do(sync_conn):
            with Operations.context(MigrationContext.configure(sync_conn)):
                fn()

        await conn.run_sync(_do)


async def test_existing_rows_an_erp_may_have_written_are_marked_and_no_others(realdb):
    mig = _load("0211_erp_field_origins")
    org_id = realdb.info("a").org_id
    engine = create_async_engine(_make_tenant_url(realdb.info("a").db_name))
    try:
        async with realdb.sessionmaker("a")() as s:
            s.add_all(
                [
                    Vendor(name="Linked", organization_id=org_id, erp_vendor_id="1"),
                    Vendor(name="Typed", organization_id=org_id),
                    GLAccount(code="1", name="L", organization_id=org_id, erp_account_id="1"),
                    GLAccount(code="2", name="T", organization_id=org_id),
                    Invoice(
                        id=uuid.uuid4(),
                        organization_id=org_id,
                        invoice_number="OLD",
                        vendor_name="Who Knows",
                        amount=Decimal("1.00"),
                        currency="USD",
                    ),
                ]
            )
            await s.commit()
        await _run(engine, mig.downgrade)
        await _run(engine, mig.upgrade)
        await _run(engine, mig.upgrade)  # idempotent
        async with engine.connect() as conn:

            async def rows(sql: str) -> dict:
                return dict((await conn.execute(text(sql))).all())

            assert await rows("SELECT name, erp_origin FROM vendors") == {
                "Linked": {"unknown": True},
                "Typed": None,
            }
            assert await rows("SELECT code, erp_origin FROM gl_accounts") == {
                "1": {"unknown": True},
                "2": None,
            }
            assert await rows("SELECT invoice_number, vendor_name_origin FROM invoices") == {
                "OLD": "unknown"
            }
            default = await conn.scalar(
                text(
                    "SELECT column_default FROM information_schema.columns "
                    "WHERE table_name = 'invoices' AND column_name = 'vendor_name_origin'"
                )
            )
            assert "given" in default
    finally:
        await _run(engine, mig.upgrade)
        await engine.dispose()

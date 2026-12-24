"""Migration 0195 against a real tenant: the idempotency key is unique over
filings in force only, a re-run, the downgrade and its refusal, and a no-op on
the control plane (decisions §911).

The realdb harness builds a tenant with ``create_all``, so the partial index
exists there without the revision ever running. Always left upgraded so later
tests see the current schema. Whole-schema equality with the model is
``test_schema_build_parity.py``'s job.
"""

from __future__ import annotations

import importlib.util
import uuid
from pathlib import Path

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine

REVISION = Path(__file__).resolve().parents[1] / "alembic/versions/0195_tax_filing_key_in_force.py"
INDEX = "uq_tax_1099_filing_key_in_force"
OLD = "uq_tax_1099_filing_idempotency"


def _load():
    spec = importlib.util.spec_from_file_location("_mig_0195", REVISION)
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


async def _unique_indexes(engine) -> dict[str, str]:
    """Every unique index on the table but its primary key: name -> definition."""
    async with engine.connect() as conn:
        rows = await conn.execute(
            text(
                "SELECT c.relname, pg_get_indexdef(i.indexrelid) FROM pg_index i "
                "JOIN pg_class c ON c.oid = i.indexrelid "
                "WHERE i.indrelid = to_regclass('public.tax_1099_filings') "
                "AND i.indisunique AND NOT i.indisprimary"
            )
        )
        return {name: definition for name, definition in rows}


async def _insert(engine, org_id: uuid.UUID, key: str, status: str) -> None:
    async with engine.begin() as conn:
        await conn.execute(
            text(
                "INSERT INTO tax_1099_filings (id, organization_id, tax_year, provider, "
                "idempotency_key, status, submitted_count, accepted_count, rejected_count) "
                "VALUES (:id, :org, 2026, 'mock', :key, :status, 0, 0, 0)"
            ),
            {"id": uuid.uuid4(), "org": org_id, "key": key, "status": status},
        )


def test_0195_follows_0194():
    mig = _load()
    assert mig.revision == "0195_tax_filing_key_in_force"
    assert mig.down_revision == "0194_payment_erp_writeback"
    assert len(mig.revision) <= 32


def test_0195_builds_the_index_the_model_declares():
    """A fresh tenant comes from ``create_all``: the same columns and predicate."""
    from sqlalchemy.dialects import postgresql
    from sqlalchemy.schema import CreateIndex

    from app.models.tax_filing import Tax1099Filing

    index = next(i for i in Tax1099Filing.__table__.indexes if i.name == INDEX)
    declared = " ".join(str(CreateIndex(index).compile(dialect=postgresql.dialect())).split())
    assert declared == _load().CREATE_INDEX.replace("IF NOT EXISTS ", "")


@pytest.mark.asyncio
async def test_0195_swaps_the_constraint_for_the_partial_index_idempotently(realdb):
    from sqlalchemy.exc import IntegrityError

    from app.database import _make_tenant_url

    mig = _load()
    org_id = realdb.info("a").org_id
    engine = create_async_engine(_make_tenant_url(realdb.info("a").db_name))
    try:
        await _run(engine, mig.downgrade)
        await _run(engine, mig.downgrade)
        assert set(await _unique_indexes(engine)) == {OLD}
        # Under the old constraint a rejected filing holds its key.
        await _insert(engine, org_id, "k", "rejected")
        with pytest.raises(IntegrityError):
            await _insert(engine, org_id, "k", "accepted")

        await _run(engine, mig.upgrade)
        await _run(engine, mig.upgrade)
        indexes = await _unique_indexes(engine)
        assert set(indexes) == {INDEX}
        assert "(organization_id, idempotency_key)" in indexes[INDEX]
        assert "WHERE ((status)::text <> 'rejected'::text)" in indexes[INDEX]
        # The rejected row was kept and no longer holds the key; the filing
        # that follows it does.
        await _insert(engine, org_id, "k", "rejected")
        await _insert(engine, org_id, "k", "accepted")
        for status in ("pending", "accepted", "partial"):
            with pytest.raises(IntegrityError):
                await _insert(engine, org_id, "k", status)

        # The old constraint cannot hold these rows, and the downgrade says so
        # instead of deleting a filing.
        with pytest.raises(mig.ReusedFilingKey) as refused:
            await _run(engine, mig.downgrade)
        assert "Nothing was changed" in str(refused.value)
        assert set(await _unique_indexes(engine)) == {INDEX}
    finally:
        await _run(engine, mig.upgrade)
        await engine.dispose()


@pytest.mark.asyncio
async def test_0195_is_a_no_op_on_the_control_plane(realdb):
    mig = _load()
    engine = create_async_engine(realdb.control_db_url())
    try:
        await _run(engine, mig.upgrade)
        await _run(engine, mig.downgrade)
        assert await _unique_indexes(engine) == {}
    finally:
        await engine.dispose()

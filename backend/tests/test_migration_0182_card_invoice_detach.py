"""Migration 0182 runs against a real tenant database: down, up, and up again.

The realdb harness builds tenants with ``create_all``, so the columns and the
check exist there without the revision ever executing; that is the
fresh-tenant half of the parity this pins (decisions §810). The other half: the
revision brings a tenant at the previous schema to the same shape, re-runs
harmlessly, refuses to downgrade over a detached card (it would have to delete
the record a late clearing needs), and no-ops on the control plane. Always left
upgraded so later tests see the current schema.
"""

from __future__ import annotations

import importlib.util
import uuid
from decimal import Decimal
from pathlib import Path

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine

from app.models.virtual_card import VirtualCard

REVISION = Path(__file__).resolve().parents[1] / "alembic/versions/0182_card_invoice_detach.py"
CONSTRAINT = "ck_virtual_cards_detached_cancelled"
COLUMNS = ("invoice_deleted_at", "invoice_deleted_by_id", "deleted_invoice_id")


def _load():
    spec = importlib.util.spec_from_file_location("_mig_0182", REVISION)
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
        cols = dict(
            (
                await conn.execute(
                    text(
                        "SELECT column_name, is_nullable FROM information_schema.columns "
                        "WHERE table_schema = 'public' AND table_name = 'virtual_cards'"
                    )
                )
            ).all()
        )
        check = (
            await conn.execute(
                text(
                    "SELECT pg_get_constraintdef(oid) FROM pg_constraint "
                    "WHERE conname = :n AND conrelid = 'public.virtual_cards'::regclass"
                ),
                {"n": CONSTRAINT},
            )
        ).scalar_one_or_none()
    return {
        "invoice_id_nullable": cols.get("invoice_id"),
        "columns": sorted(c for c in COLUMNS if c in cols),
        "check": check,
    }


def test_the_revision_and_the_model_agree():
    mig = _load()
    assert mig.CONSTRAINT == CONSTRAINT
    table = VirtualCard.__table__
    assert table.c.invoice_id.nullable is True
    for col in COLUMNS:
        assert table.c[col].nullable is True
    (model_check,) = [c for c in table.constraints if c.name == CONSTRAINT]
    assert str(model_check.sqltext) == mig.CHECK


def test_the_revision_is_squawk_shaped():
    """The CHECK is added NOT VALID and then validated, and each deliberate
    exception names its rule on the first line of its statement, the
    convention `scripts/check_migrations.py` lints under (database.md §
    Migration safety checks). `_shape` below reads `pg_get_constraintdef`,
    which says NOT VALID on an unvalidated constraint, so the realdb test pins
    that the VALIDATE really ran."""
    src = REVISION.read_text()
    assert ") NOT VALID" in src
    assert "VALIDATE CONSTRAINT {CONSTRAINT}" in src
    assert '"-- squawk-ignore ban-drop-not-null\\n"\n' in src
    assert '"-- squawk-ignore constraint-missing-not-valid\\n"\n' in src


@pytest.mark.asyncio
async def test_0182_shapes_a_tenant_and_reverses(realdb):
    from app.database import _make_tenant_url

    mig = _load()
    engine = create_async_engine(_make_tenant_url(realdb.info("a").db_name))
    try:
        fresh = await _shape(engine)  # create_all built it
        assert fresh["invoice_id_nullable"] == "YES"
        assert fresh["columns"] == sorted(COLUMNS)
        assert fresh["check"] is not None and "NOT VALID" not in fresh["check"]

        await _run(engine, mig.downgrade)
        down = await _shape(engine)
        assert down == {"invoice_id_nullable": "NO", "columns": [], "check": None}
        await _run(engine, mig.downgrade)  # a second downgrade is a no-op

        await _run(engine, mig.upgrade)
        assert await _shape(engine) == fresh
        await _run(engine, mig.upgrade)  # a second upgrade changes nothing
        assert await _shape(engine) == fresh
    finally:
        await _run(engine, mig.upgrade)
        await engine.dispose()


@pytest.mark.asyncio
async def test_0182_refuses_to_downgrade_over_a_detached_row(realdb):
    from app.database import _make_tenant_url

    mig = _load()
    org_id = realdb.info("a").org_id
    mk = realdb.sessionmaker("a")
    row_id = uuid.uuid4()
    async with mk() as s:
        s.add(
            VirtualCard(
                id=row_id,
                invoice_id=None,
                card_provider="mock",
                provider_card_id=f"card_{uuid.uuid4().hex[:8]}",
                amount_limit=Decimal("10.00"),
                status="cancelled",
                organization_id=org_id,
                invoice_deleted_at=text("now()"),
                deleted_invoice_id=uuid.uuid4(),
            )
        )
        await s.commit()

    engine = create_async_engine(_make_tenant_url(realdb.info("a").db_name))
    try:
        with pytest.raises(RuntimeError, match="cannot be downgraded"):
            await _run(engine, mig.downgrade)
        assert (await _shape(engine))["columns"] == sorted(COLUMNS)
    finally:
        await _run(engine, mig.upgrade)
        await engine.dispose()


@pytest.mark.asyncio
async def test_0182_is_a_no_op_on_the_control_plane(realdb):
    mig = _load()
    engine = create_async_engine(realdb.control_db_url())
    try:
        await _run(engine, mig.upgrade)
        await _run(engine, mig.downgrade)
        await _run(engine, mig.upgrade)
        async with engine.connect() as conn:
            assert (
                await conn.execute(
                    text(
                        "SELECT 1 FROM information_schema.tables "
                        "WHERE table_schema = 'public' AND table_name = 'virtual_cards'"
                    )
                )
            ).scalar() is None
    finally:
        await engine.dispose()

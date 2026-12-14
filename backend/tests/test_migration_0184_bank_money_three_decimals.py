"""Migration 0184 runs against a real tenant database: down, up, and up again.

The statement / reconciliation columns (bank statements and transactions,
Positive Pay totals, vendor-statement runs and lines) widen from
``numeric(18,2)`` to ``numeric(21,3)``. The realdb harness builds tenants with
``create_all``, so they are already ``numeric(21,3)`` there (the fresh-tenant
half of the parity); the revision brings an old tenant to the same shape,
re-runs harmlessly, refuses to downgrade over a fils amount, and no-ops on the
control plane (decisions §826). Always left upgraded.
"""

from __future__ import annotations

import importlib.util
import uuid
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine

REVISION = (
    Path(__file__).resolve().parents[1] / "alembic/versions/0184_bank_money_three_decimals.py"
)


def _load():
    spec = importlib.util.spec_from_file_location("_mig_0184", REVISION)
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


async def _shapes(engine, mig) -> set[tuple[str, str, int, int]]:
    async with engine.connect() as conn:
        rows = (
            await conn.execute(
                text(
                    "SELECT table_name, column_name, numeric_precision, numeric_scale "
                    "FROM information_schema.columns WHERE table_schema = 'public' "
                    "AND data_type = 'numeric'"
                )
            )
        ).all()
    listed = {(t, c) for t, cols in mig.MONEY_COLUMNS.items() for c in cols}
    return {(t, c, p, s) for t, c, p, s in rows if (t, c) in listed}


def test_the_revision_is_squawk_shaped():
    src = REVISION.read_text()
    assert "-- squawk-ignore changing-column-type\\n" in src
    assert 'down_revision = "0183_money_three_decimals"' in src
    assert len(_load().revision) <= 32


@pytest.mark.asyncio
async def test_0184_shapes_a_tenant_and_reverses(realdb):
    from app.database import _make_tenant_url

    mig = _load()
    listed = {(t, c) for t, cols in mig.MONEY_COLUMNS.items() for c in cols}
    engine = create_async_engine(_make_tenant_url(realdb.info("a").db_name))
    try:
        fresh = await _shapes(engine, mig)
        assert {(t, c) for t, c, _, _ in fresh} == listed
        assert {(p, s) for _, _, p, s in fresh} == {(21, 3)}

        await _run(engine, mig.downgrade)
        assert {(p, s) for _, _, p, s in await _shapes(engine, mig)} == {(18, 2)}
        await _run(engine, mig.downgrade)  # a second downgrade is a no-op

        await _run(engine, mig.upgrade)
        assert await _shapes(engine, mig) == fresh
        await _run(engine, mig.upgrade)  # a second upgrade changes nothing
        assert await _shapes(engine, mig) == fresh
    finally:
        await _run(engine, mig.upgrade)
        await engine.dispose()


@pytest.mark.asyncio
async def test_a_kwd_bank_line_keeps_its_fils_and_blocks_the_downgrade(realdb):
    """A KWD bank transaction of 1.234 is stored and read back whole, a USD
    one is rounded to the cent by the flush as the old column did, and the
    downgrade refuses while the fils figure exists (decisions §826)."""
    from app.database import _make_tenant_url
    from app.models.bank_reconciliation import BankStatement, BankTransaction

    mig = _load()
    mk = realdb.sessionmaker("a")
    org_id = realdb.info("a").org_id
    stmt_id = uuid.uuid4()
    kwd_id, usd_id = uuid.uuid4(), uuid.uuid4()
    async with mk() as s:
        s.add(
            BankStatement(
                id=stmt_id,
                organization_id=org_id,
                account_identifier="Operating ****0184",
                currency="KWD",
                period_start=date(2026, 12, 1),
                period_end=date(2026, 12, 31),
                source_format="csv",
                opening_balance=Decimal("1000.125"),
                closing_balance=Decimal("998.891"),
            )
        )
        await s.flush()
        s.add_all(
            [
                BankTransaction(
                    id=kwd_id,
                    statement_id=stmt_id,
                    organization_id=org_id,
                    transaction_date=date(2026, 12, 2),
                    amount=Decimal("-1.234"),
                    currency="KWD",
                    direction="debit",
                ),
                BankTransaction(
                    id=usd_id,
                    statement_id=stmt_id,
                    organization_id=org_id,
                    transaction_date=date(2026, 12, 2),
                    amount=Decimal("-1.235"),
                    currency="USD",
                    direction="debit",
                ),
            ]
        )
        await s.commit()

    async with mk() as s:
        kwd = await s.get(BankTransaction, kwd_id)
        usd = await s.get(BankTransaction, usd_id)
        st = await s.get(BankStatement, stmt_id)
        assert str(kwd.amount) == "-1.234"
        assert str(usd.amount) == "-1.24"
        assert st.closing_balance == Decimal("998.891")

    engine = create_async_engine(_make_tenant_url(realdb.info("a").db_name))
    try:
        with pytest.raises(RuntimeError, match="cannot be downgraded"):
            await _run(engine, mig.downgrade)
        assert {(p, s) for _, _, p, s in await _shapes(engine, mig)} == {(21, 3)}
    finally:
        async with engine.begin() as conn:
            await conn.execute(
                text("DELETE FROM bank_transactions WHERE statement_id = :i"), {"i": stmt_id}
            )
            await conn.execute(text("DELETE FROM bank_statements WHERE id = :i"), {"i": stmt_id})
        await _run(engine, mig.upgrade)
        await engine.dispose()


@pytest.mark.asyncio
async def test_0184_is_a_no_op_on_the_control_plane(realdb):
    mig = _load()
    engine = create_async_engine(realdb.control_db_url())
    try:
        await _run(engine, mig.upgrade)
        await _run(engine, mig.downgrade)
        await _run(engine, mig.upgrade)
        assert await _shapes(engine, mig) == set()
    finally:
        await engine.dispose()

"""Migration 0183 runs against a real tenant database: down, up, and up again.

The realdb harness builds tenants with ``create_all``, so the columns are
already ``numeric(18,3)`` there; that is the fresh-tenant half of the parity.
The other half: the revision brings a tenant at ``numeric(15,2)`` to the same
shape, re-runs harmlessly, refuses to downgrade over a fils amount (it would
round a recorded figure), and no-ops on the control plane (decisions §823).
Always left upgraded so later tests see the current schema.
"""

from __future__ import annotations

import importlib.util
import uuid
from decimal import Decimal
from pathlib import Path

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine

REVISION = Path(__file__).resolve().parents[1] / "alembic/versions/0183_money_three_decimals.py"


def _load():
    spec = importlib.util.spec_from_file_location("_mig_0183", REVISION)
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
    assert 'down_revision = "0182_card_invoice_detach"' in src
    assert len(_load().revision) <= 32


@pytest.mark.asyncio
async def test_0183_shapes_a_tenant_and_reverses(realdb):
    from app.database import _make_tenant_url

    mig = _load()
    listed = {(t, c) for t, cols in mig.MONEY_COLUMNS.items() for c in cols}
    engine = create_async_engine(_make_tenant_url(realdb.info("a").db_name))
    try:
        fresh = await _shapes(engine, mig)
        assert {(t, c) for t, c, _, _ in fresh} == listed
        assert {(p, s) for _, _, p, s in fresh} == {(18, 3)}

        await _run(engine, mig.downgrade)
        assert {(p, s) for _, _, p, s in await _shapes(engine, mig)} == {(15, 2)}
        await _run(engine, mig.downgrade)  # a second downgrade is a no-op

        await _run(engine, mig.upgrade)
        assert await _shapes(engine, mig) == fresh
        await _run(engine, mig.upgrade)  # a second upgrade changes nothing
        assert await _shapes(engine, mig) == fresh
    finally:
        await _run(engine, mig.upgrade)
        await engine.dispose()


@pytest.mark.asyncio
async def test_0183_refuses_to_downgrade_over_a_fils_amount(realdb):
    """A KWD card limit stored whole is the figure a downgrade would round."""
    from app.database import _make_tenant_url
    from app.models.virtual_card import VirtualCard

    mig = _load()
    mk = realdb.sessionmaker("a")
    memo_id = uuid.uuid4()
    async with mk() as s:
        # A cancelled, detached card: the one row shape needing no parent.
        s.add(
            VirtualCard(
                id=memo_id,
                invoice_id=None,
                card_provider="mock",
                provider_card_id=f"card_{memo_id.hex[:8]}",
                amount_limit=Decimal("1.234"),
                currency="KWD",
                status="cancelled",
                organization_id=realdb.info("a").org_id,
                invoice_deleted_at=text("now()"),
                deleted_invoice_id=uuid.uuid4(),
            )
        )
        await s.commit()

    engine = create_async_engine(_make_tenant_url(realdb.info("a").db_name))
    try:
        async with engine.connect() as conn:
            stored = (
                await conn.execute(
                    text("SELECT amount_limit FROM virtual_cards WHERE id = :i"), {"i": memo_id}
                )
            ).scalar_one()
        assert stored == Decimal("1.234")
        with pytest.raises(RuntimeError, match="cannot be downgraded"):
            await _run(engine, mig.downgrade)
        assert {(p, s) for _, _, p, s in await _shapes(engine, mig)} == {(18, 3)}
    finally:
        async with engine.begin() as conn:
            await conn.execute(text("DELETE FROM virtual_cards WHERE id = :i"), {"i": memo_id})
        await _run(engine, mig.upgrade)
        await engine.dispose()


@pytest.mark.asyncio
async def test_0183_is_a_no_op_on_the_control_plane(realdb):
    mig = _load()
    engine = create_async_engine(realdb.control_db_url())
    try:
        await _run(engine, mig.upgrade)
        await _run(engine, mig.downgrade)
        await _run(engine, mig.upgrade)
        assert await _shapes(engine, mig) == set()
    finally:
        await engine.dispose()

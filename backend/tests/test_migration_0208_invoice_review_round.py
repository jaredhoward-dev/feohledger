"""Migration 0208 runs against a real tenant: it adds ``invoices.review_round``,
copies each workflow instance's review round onto its invoice exactly as
``email_action_token.round_from_state_data`` reads it (so no outstanding
approval link's digest changes on deploy), leaves an invoice with no instance
at 0, a re-run is harmless, it reverses, and the control plane is untouched
(decisions §956).

The realdb harness builds each tenant with ``create_all``, so the column already
exists there: the rows are written through the models first, the test then
downgrades to stand at the previous revision, and it always leaves the column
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

REVISION = Path(__file__).resolve().parents[1] / "alembic/versions/0208_invoice_review_round.py"

#: ``state_data`` per invoice number, each beside the round
#: ``round_from_state_data`` reads from it.
_HELD = {
    "MIG208-SUM": ({"rejection_count": 2, "recall_count": 1, "chain_reset_count": 1}, 4),
    "MIG208-ONE": ({"recall_count": 1, "approval_levels": []}, 1),
    # Malformed counters read as 0, in Python and in the backfill alike.
    "MIG208-BAD": ({"rejection_count": "2", "recall_count": True, "chain_reset_count": -1}, 0),
    "MIG208-FLT": ({"rejection_count": 1.5, "recall_count": 1}, 1),
    "MIG208-NUL": (None, 0),
}


def _load():
    spec = importlib.util.spec_from_file_location("_mig_0208", REVISION)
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


async def _has_column(engine) -> bool:
    async with engine.connect() as conn:
        return (
            await conn.execute(
                text(
                    "SELECT 1 FROM information_schema.columns "
                    "WHERE table_name = 'invoices' AND column_name = 'review_round'"
                )
            )
        ).scalar() is not None


async def _rounds(engine) -> dict[str, int]:
    async with engine.connect() as conn:
        return dict(
            (
                await conn.execute(
                    text(
                        "SELECT invoice_number, review_round FROM invoices "
                        "WHERE invoice_number LIKE 'MIG208-%'"
                    )
                )
            ).all()
        )


async def _seed(realdb) -> None:
    from app.models.invoice import Invoice, InvoiceStatus
    from app.models.workflow import WorkflowDefinition, WorkflowInstance

    org_id = realdb.info("a").org_id
    async with realdb.sessionmaker("a")() as s:
        definition = WorkflowDefinition(
            name=f"MIG208-{uuid.uuid4().hex[:6]}",
            steps_config={"steps": []},
            is_active=False,
            organization_id=org_id,
        )
        s.add(definition)
        await s.flush()
        for number in (*_HELD, "MIG208-NONE"):
            invoice = Invoice(
                invoice_number=number,
                vendor_name="Harbour",
                amount=Decimal("100.00"),
                currency="USD",
                status=InvoiceStatus.ready_for_review,
                organization_id=org_id,
            )
            s.add(invoice)
            await s.flush()
            if number in _HELD:
                s.add(
                    WorkflowInstance(
                        definition_id=definition.id,
                        invoice_id=invoice.id,
                        state_data=_HELD[number][0],
                    )
                )
        await s.commit()


@pytest.mark.asyncio
async def test_0208_copies_each_instance_round_onto_its_invoice(realdb):
    from app.database import _make_tenant_url
    from app.services.email_action_token import round_from_state_data

    mig = _load()
    assert mig.revision == "0208_invoice_review_round"
    assert len(mig.revision) <= 32
    # The revision's copy of the counters is the module's.
    from app.services.email_action_token import ROUND_COUNTERS

    assert mig._COUNTERS == ROUND_COUNTERS
    for state_data, expected in _HELD.values():
        assert round_from_state_data(state_data) == expected

    await _seed(realdb)
    engine = create_async_engine(_make_tenant_url(realdb.info("a").db_name))
    try:
        await _run(engine, mig.downgrade)
        assert not await _has_column(engine)
        await _run(engine, mig.downgrade)  # idempotent down

        await _run(engine, mig.upgrade)
        expected = {number: held[1] for number, held in _HELD.items()}
        expected["MIG208-NONE"] = 0
        assert await _rounds(engine) == expected

        await _run(engine, mig.upgrade)  # idempotent: nothing raised twice
        assert await _rounds(engine) == expected

        # The backfill only raises a row: one already ahead of its instance
        # (counted by this release) keeps its own count on a re-run.
        async with engine.begin() as conn:
            await conn.execute(
                text("UPDATE invoices SET review_round = 9 WHERE invoice_number = 'MIG208-ONE'")
            )
        await _run(engine, mig.upgrade)
        assert (await _rounds(engine))["MIG208-ONE"] == 9

        async with engine.connect() as conn:
            nullable, default = (
                await conn.execute(
                    text(
                        "SELECT is_nullable, column_default FROM information_schema.columns "
                        "WHERE table_name = 'invoices' AND column_name = 'review_round'"
                    )
                )
            ).one()
        assert (nullable, default) == ("NO", "0")
    finally:
        await _run(engine, mig.upgrade)
        async with engine.begin() as conn:
            await conn.execute(
                text(
                    "DELETE FROM workflow_instances WHERE invoice_id IN "
                    "(SELECT id FROM invoices WHERE invoice_number LIKE 'MIG208-%')"
                )
            )
            await conn.execute(text("DELETE FROM invoices WHERE invoice_number LIKE 'MIG208-%'"))
            await conn.execute(text("DELETE FROM workflow_definitions WHERE name LIKE 'MIG208-%'"))
        await engine.dispose()


@pytest.mark.asyncio
async def test_0208_is_a_no_op_on_the_control_plane(realdb):
    mig = _load()
    engine = create_async_engine(realdb.control_db_url())
    try:
        await _run(engine, mig.upgrade)
        assert not await _has_column(engine)
    finally:
        await engine.dispose()

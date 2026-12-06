"""Real-DB coverage for the vendor billing-drift warnings (`new_charge_line`,
`fee_increase`) through `refresh_warnings` (issue #803).

What the pure tests in `test_billing_drift.py` cannot see: which invoices the
history query admits. Only the SAME vendor, the SAME entity, approved-or-beyond
and earlier than this invoice count, and the whole check costs two statements
however long the vendor's history is.
"""

from __future__ import annotations

import uuid
from decimal import Decimal

import pytest
from sqlalchemy import select

from app.models.entity import Entity
from app.models.invoice import Invoice, InvoiceLineItem, InvoiceStatus
from app.models.vendor import Vendor
from app.services.billing_drift import billing_drift_warnings
from app.services.invoice_warnings import refresh_warnings
from tests.query_counter import QueryCounter

TENANT = "a"

# Only the two drift rules, so the assertions read nothing else.
_ONLY_DRIFT = {
    "fraud_rules": {
        "round_amount_enabled": False,
        "future_date_enabled": False,
        "bank_change_enabled": False,
        "stat_anomaly_enabled": False,
        "rush_payment_enabled": False,
        "new_vendor_large_enabled": False,
        "personal_email_enabled": False,
        "price_variance_enabled": False,
        "line_total_mismatch_enabled": False,
        "structuring_enabled": False,
    }
}


async def _default_entity_id(s):
    return (await s.execute(select(Entity.id).where(Entity.is_default))).scalar_one()


async def _vendor(mk, org_id) -> uuid.UUID:
    async with mk() as s:
        v = Vendor(organization_id=org_id, name="Fleet Cards Co", status="active")
        s.add(v)
        await s.commit()
        return v.id


async def _invoice(mk, org_id, vendor_id, lines, *, status, currency="USD", entity_id=None):
    """One invoice with `lines` = [(description, total)]. Returns its id."""
    async with mk() as s:
        ent = entity_id or await _default_entity_id(s)
        inv = Invoice(
            organization_id=org_id,
            entity_id=ent,
            vendor_id=vendor_id,
            vendor_name="Fleet Cards Co",
            invoice_number=f"INV-{uuid.uuid4().hex[:8]}",
            amount=sum((Decimal(t) for _, t in lines), Decimal("0")),
            currency=currency,
            status=status,
        )
        s.add(inv)
        await s.flush()
        for n, (desc, total) in enumerate(lines, start=1):
            s.add(
                InvoiceLineItem(
                    invoice_id=inv.id,
                    line_number=n,
                    description=desc,
                    quantity=Decimal("1"),
                    unit_price=Decimal(total),
                    total=Decimal(total),
                )
            )
        await s.commit()
        return inv.id


async def _refresh(mk, invoice_id, settings=_ONLY_DRIFT) -> list[dict]:
    async with mk() as s:
        inv = await s.get(Invoice, invoice_id)
        warnings = await refresh_warnings(s, inv, org_settings=settings)
        await s.commit()
    return [w for w in warnings if w["type"] == "billing_drift"]


async def _history(mk, org_id, vendor_id, n=3, fee="10.00"):
    for month in ("Jan", "Feb", "Mar", "Apr", "May", "Jun")[:n]:
        await _invoice(
            mk,
            org_id,
            vendor_id,
            [(f"Fuel cards - {month} 2026", "1000.00"), ("Admin fee", fee)],
            status=InvoiceStatus.paid,
        )


@pytest.mark.asyncio
async def test_new_fee_line_and_fee_increase_are_flagged(realdb):
    org_id = realdb.info(TENANT).org_id
    mk = realdb.sessionmaker(TENANT)
    vendor_id = await _vendor(mk, org_id)
    await _history(mk, org_id, vendor_id)

    inv_id = await _invoice(
        mk,
        org_id,
        vendor_id,
        [
            ("Fuel cards - Jul 2026", "1000.00"),
            ("Admin Fee", "12.50"),
            ("Fraud Protection Program", "49.00"),
        ],
        status=InvoiceStatus.ready_for_review,
    )
    drift = await _refresh(mk, inv_id)

    by_code = {w["code"]: w for w in drift}
    assert set(by_code) == {"new_charge_line", "fee_increase"}, drift
    assert by_code["new_charge_line"]["params"] == {"item": "Fraud Protection Program"}
    assert by_code["new_charge_line"]["severity"] == "warning"
    assert by_code["fee_increase"]["params"] == {
        "item": "Admin Fee",
        "deltaPct": "+25.0",
        "amount": "12.50",
        "previousAmount": "10.00",
        "currency": "USD",
    }

    # Warning only: no exception-queue row is raised for either.
    from app.models.exception import Exception as APException

    async with mk() as s:
        rows = (
            (await s.execute(select(APException).where(APException.invoice_id == inv_id)))
            .scalars()
            .all()
        )
    assert rows == []


@pytest.mark.asyncio
async def test_history_admits_only_approved_same_entity_same_currency(realdb):
    org_id = realdb.info(TENANT).org_id
    mk = realdb.sessionmaker(TENANT)
    vendor_id = await _vendor(mk, org_id)
    async with mk() as s:
        other = Entity(organization_id=org_id, name="Sib", slug=f"sib-{uuid.uuid4().hex[:6]}")
        s.add(other)
        await s.commit()
        other_id = other.id

    # Two approved invoices here; a third that does NOT count each way.
    await _history(mk, org_id, vendor_id, n=2)
    for kw in (
        {"status": InvoiceStatus.rejected},
        {"status": InvoiceStatus.ready_for_review},
        {"status": InvoiceStatus.paid, "entity_id": other_id},
    ):
        await _invoice(mk, org_id, vendor_id, [("Fuel cards", "1"), ("Admin fee", "1")], **kw)

    inv_id = await _invoice(
        mk,
        org_id,
        vendor_id,
        [("Fraud Protection Program", "49.00")],
        status=InvoiceStatus.ready_for_review,
    )
    # Two qualifying prior invoices < the default three: no new-line warning.
    assert await _refresh(mk, inv_id) == []

    # An EUR fee is never a USD fee's baseline.
    await _invoice(
        mk, org_id, vendor_id, [("Admin fee", "1.00")], status=InvoiceStatus.paid, currency="EUR"
    )
    fee_id = await _invoice(
        mk, org_id, vendor_id, [("Admin fee", "10.00")], status=InvoiceStatus.ready_for_review
    )
    assert await _refresh(mk, fee_id) == []


@pytest.mark.asyncio
async def test_switches_and_thresholds_are_per_tenant(realdb):
    org_id = realdb.info(TENANT).org_id
    mk = realdb.sessionmaker(TENANT)
    vendor_id = await _vendor(mk, org_id)
    await _history(mk, org_id, vendor_id, n=2)
    inv_id = await _invoice(
        mk,
        org_id,
        vendor_id,
        [("Fraud Protection Program", "49.00"), ("Admin fee", "10.40")],
        status=InvoiceStatus.ready_for_review,
    )
    lowered = {
        **_ONLY_DRIFT,
        "enrichment": {"new_charge_min_prior_invoices": 2, "fee_increase_tolerance_pct": "3"},
    }
    assert {w["code"] for w in await _refresh(mk, inv_id, lowered)} == {
        "new_charge_line",
        "fee_increase",
    }
    off = {
        "fraud_rules": {
            **_ONLY_DRIFT["fraud_rules"],
            "new_charge_line_enabled": False,
            "fee_increase_enabled": False,
        },
        "enrichment": lowered["enrichment"],
    }
    assert await _refresh(mk, inv_id, off) == []


@pytest.mark.asyncio
async def test_two_statements_whatever_the_history(realdb):
    org_id = realdb.info(TENANT).org_id
    mk = realdb.sessionmaker(TENANT)
    counts = []
    for n in (1, 6):
        vendor_id = await _vendor(mk, org_id)
        await _history(mk, org_id, vendor_id, n=n)
        inv_id = await _invoice(
            mk,
            org_id,
            vendor_id,
            [("Admin fee", "11"), ("New thing", "1")],
            status=InvoiceStatus.ready_for_review,
        )
        async with mk() as s:
            inv = await s.get(Invoice, inv_id)
            with QueryCounter() as qc:
                await billing_drift_warnings(
                    s, inv, None, new_charge_enabled=True, fee_increase_enabled=True
                )
        # The SAVEPOINT / RELEASE around the reads are not reads.
        counts.append(qc.count_matching(r"^SELECT"))
    assert counts == [2, 2]


@pytest.mark.asyncio
async def test_a_failed_read_is_rolled_back_to_its_savepoint(realdb, monkeypatch, caplog):
    """The reads run in a SAVEPOINT: a failing statement is skipped with its
    class logged, and the caller's transaction still works and commits."""
    import re

    from sqlalchemy import text

    from app.services import billing_drift

    async def _boom(db, invoice):
        await db.execute(text("SELECT 1 / 0"))

    org_id = realdb.info(TENANT).org_id
    mk = realdb.sessionmaker(TENANT)
    vendor_id = await _vendor(mk, org_id)
    await _history(mk, org_id, vendor_id, n=1)
    inv_id = await _invoice(
        mk, org_id, vendor_id, [("Admin fee", "50.00")], status=InvoiceStatus.ready_for_review
    )
    monkeypatch.setattr(billing_drift, "_lines_and_history", _boom)
    async with mk() as s:
        inv = await s.get(Invoice, inv_id)
        with caplog.at_level("WARNING", logger="app.services.billing_drift"):
            out = await billing_drift_warnings(
                s, inv, None, new_charge_enabled=True, fee_increase_enabled=True
            )
        assert out == []
        assert (await s.execute(text("SELECT 1"))).scalar_one() == 1
        inv.notes = "still writable"
        await s.commit()
    logged = [r.getMessage() for r in caplog.records]
    assert any(
        re.fullmatch(r"billing-drift check failed for invoice; skipped \(\w+\)", m) for m in logged
    ), logged

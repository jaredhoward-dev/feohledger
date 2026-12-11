"""`GET /api/payments/runs/` reports what reached the accounting system
(`payments_recorded` / `payments_recordable`, decisions §777) from the run's
ACTIVE settled payments that FeohLedger itself made — and makes no claim for a
tenant with no accounting system configured."""

import uuid
from datetime import UTC, datetime
from decimal import Decimal

from app.models.invoice import Invoice, InvoiceStatus
from app.models.organization import Organization
from app.models.payment import Payment, PaymentRun
from app.services.external_payment import EXTERNAL_PAYMENT_PROVIDER

SETTLED_AT = datetime(2026, 10, 2, 15, 0, tzinfo=UTC)


async def _set_erp(realdb, configured: bool) -> None:
    async with realdb.control_sessionmaker()() as s:
        org = await s.get(Organization, realdb.info("a").org_id)
        settings = dict(org.settings or {})
        if configured:
            settings["erp"] = {"type": "quickbooks_online", "integration_method": "direct"}
        else:
            settings.pop("erp", None)
        org.settings = settings
        await s.commit()


async def _seed_run(realdb) -> uuid.UUID:
    """One run, five payments, four of them active:

    - A: completed, invoice `paid`               -> recorded
    - B: completed, invoice `payment_scheduled`  -> recordable, stranded
    - X: completed, invoice `paid`, SUPERSEDED by Y (a retry) -> excluded
    - Y: processing (the live attempt for X's invoice) -> not settled
    - D: processing                              -> not settled
    - E: completed, `provider = external`, invoice `paid` -> excluded both ways
    """
    info = realdb.info("a")
    run_id = uuid.uuid4()
    async with realdb.sessionmaker("a")() as s:
        s.add(PaymentRun(id=run_id, status="completed", organization_id=info.org_id))

        def invoice(status):
            inv = Invoice(
                id=uuid.uuid4(),
                correlation_id=uuid.uuid4(),
                invoice_number=f"REC-{uuid.uuid4().hex[:6]}",
                vendor_name="Vendor Co",
                amount=Decimal("100.00"),
                currency="USD",
                status=status,
                organization_id=info.org_id,
            )
            s.add(inv)
            return inv

        inv_a = invoice(InvoiceStatus.paid)
        inv_b = invoice(InvoiceStatus.payment_scheduled)
        inv_x = invoice(InvoiceStatus.paid)
        inv_d = invoice(InvoiceStatus.payment_scheduled)
        inv_e = invoice(InvoiceStatus.paid)
        await s.flush()

        def payment(inv, status, **extra):
            return Payment(
                id=uuid.uuid4(),
                invoice_id=inv.id,
                payment_run_id=run_id,
                amount=Decimal("100.00"),
                method="ach",
                status=status,
                completed_at=SETTLED_AT if status == "completed" else None,
                **extra,
            )

        x = payment(inv_x, "completed")
        s.add_all(
            [
                payment(inv_a, "completed"),
                payment(inv_b, "completed"),
                x,
                payment(inv_d, "processing"),
                payment(inv_e, "completed", provider=EXTERNAL_PAYMENT_PROVIDER),
            ]
        )
        await s.flush()
        s.add(payment(inv_x, "processing", retry_of_payment_id=x.id))
        await s.commit()
    return run_id


async def _run_item(realdb, run_id: uuid.UUID) -> dict:
    async with realdb.client(key="a") as c:
        resp = await c.get("/api/payments/runs/")
    assert resp.status_code == 200, resp.text
    items = [r for r in resp.json()["items"] if r["id"] == str(run_id)]
    assert len(items) == 1, resp.text
    return items[0]


async def test_recorded_counts_only_active_settled_feohledger_payments(realdb):
    await _set_erp(realdb, configured=True)
    run_id = await _seed_run(realdb)
    item = await _run_item(realdb, run_id)
    # A and B are recordable; A alone is recorded. X is superseded, Y and D are
    # not settled, E was paid outside FeohLedger.
    assert item["payments_recordable"] == 2
    assert item["payments_recorded"] == 1
    # The outcome tallies keep counting the external leg as settled.
    assert item["payments_completed"] == 3


async def test_no_accounting_system_means_no_claim(realdb):
    await _set_erp(realdb, configured=False)
    run_id = await _seed_run(realdb)
    item = await _run_item(realdb, run_id)
    assert item["payments_recorded"] is None
    assert item["payments_recordable"] == 2

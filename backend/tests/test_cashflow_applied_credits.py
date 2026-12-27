"""The cash forecast takes out what a payment run would pay.

An applied credit memo lowers what a run pays on its invoice
(`payment_runs.net_payable_amounts`), so the commitment rows behind the
forecast, the cash position, the shortfall alert and the copilot's plan must
carry the net, not the face amount. Decisions §1022.
"""

from __future__ import annotations

import uuid
from datetime import date, timedelta
from decimal import Decimal

from app.models.credit_memo import CreditMemo
from app.models.invoice import Invoice, InvoiceStatus
from app.models.vendor import Vendor
from app.services.ap_commitments import commitment_rows
from app.services.cash_flow_plan import assemble_plan
from app.services.discount_optimizer import OfferOpportunity, optimize
from app.services.payment_runs import net_payable_amounts
from app.utils.dates import utc_today


async def _seed(s, org_id, *, amount, credits=(), currency="USD", due_in=10, **locked) -> Invoice:
    """An approved invoice with one credit memo per `(amount, status)`."""
    vendor = Vendor(organization_id=org_id, name=f"V-{uuid.uuid4().hex[:8]}", status="active")
    s.add(vendor)
    await s.flush()
    inv = Invoice(
        organization_id=org_id,
        invoice_number=f"CR-{uuid.uuid4().hex[:8]}",
        vendor_id=vendor.id,
        vendor_name=vendor.name,
        amount=Decimal(amount),
        currency=currency,
        status=InvoiceStatus.approved,
        invoice_date=utc_today() - timedelta(days=5),
        due_date=utc_today() + timedelta(days=due_in),
        **locked,
    )
    s.add(inv)
    await s.flush()
    for value, status in credits:
        s.add(
            CreditMemo(
                organization_id=org_id,
                memo_number=f"CM-{uuid.uuid4().hex[:8]}",
                vendor_id=vendor.id,
                invoice_id=inv.id if status != "open" else None,
                amount=Decimal(value),
                currency=currency,
                status=status,
            )
        )
    await s.flush()
    return inv


async def _rows(s) -> dict[str, dict]:
    rows = await commitment_rows(
        s, today=utc_today(), horizon_days=30, include_pending=True, reporting_currency="USD"
    )
    return {r["invoice_id"]: r for r in rows}


async def test_a_commitment_is_the_invoice_less_its_applied_credits(realdb):
    org_id = realdb.info("a").org_id
    async with realdb.sessionmaker("a")() as s:
        credited = await _seed(
            s,
            org_id,
            amount="1000.00",
            # Only `applied` memos lower a payment.
            credits=[("300.00", "applied"), ("100.00", "applied"), ("50.00", "void")],
        )
        plain = await _seed(s, org_id, amount="500.00", credits=[("40.00", "open")])
        await s.commit()
        rows = await _rows(s)
        net = await net_payable_amounts(s, [credited, plain])

    assert rows[str(credited.id)]["amount"] == Decimal("600.00")
    assert rows[str(plain.id)]["amount"] == Decimal("500.00")
    # The forecast and the run builder answer with one figure.
    assert {k: r["amount"] for k, r in rows.items()} == {str(k): v for k, v in net.items()}


async def test_a_credit_on_a_foreign_invoice_is_taken_out_at_its_locked_rate(realdb):
    org_id = realdb.info("a").org_id
    async with realdb.sessionmaker("a")() as s:
        locked = await _seed(
            s,
            org_id,
            amount="1000.00",
            currency="EUR",
            credits=[("250.00", "applied")],
            reporting_amount=Decimal("1100.00"),
            reporting_currency="USD",
        )
        unlocked = await _seed(
            s, org_id, amount="1000.00", currency="GBP", credits=[("250.00", "applied")]
        )
        await s.commit()
        rows = await _rows(s)

    # 75% of the invoice is left to pay: 75% of its locked USD 1,100.
    assert rows[str(locked.id)]["amount"] == Decimal("825.00")
    assert rows[str(locked.id)]["unconverted"] is False
    # No rate to use: the net at face value, still counted as unconverted.
    assert rows[str(unlocked.id)]["amount"] == Decimal("750.00")
    assert rows[str(unlocked.id)]["unconverted"] is True


async def test_a_fully_credited_invoice_takes_no_cash_and_stays_counted(realdb):
    """The row stays, at zero: the dashboard's overdue count and the /cfo
    overdue card count the same invoices (decisions §449, §471)."""
    org_id = realdb.info("a").org_id
    async with realdb.sessionmaker("a")() as s:
        await _seed(s, org_id, amount="1000.00", credits=[("1000.00", "applied")], due_in=-3)
        await _seed(s, org_id, amount="200.00", due_in=-3)
        await s.commit()

    async with realdb.client(key="a", role="cfo") as c:
        forecast = (await c.get("/api/analytics/cashflow_forecast?horizon_days=30")).json()
        position = (
            await c.get(
                "/api/analytics/cash_position"
                "?horizon_days=30&opening_balance=900&min_balance_threshold=500"
            )
        ).json()
        dashboard = (await c.get("/api/dashboard")).json()

    assert forecast["totals"]["overdue_amount"] == "200.00"
    assert forecast["totals"]["overdue_count"] == dashboard["overdue_count"] == 2
    # 900 less the 200 still owed is 700, above the 500 floor: no false alarm.
    assert position["periods"][0]["closing"] == "700.00"
    assert position["breaches"] == []


def test_a_retimed_plan_row_pays_the_net_less_the_savings():
    """Moving an invoice to its discount deadline must not bring the credited
    part back: the offer is priced on the whole invoice, the run pays the net
    less the savings."""
    today = date(2026, 6, 1)
    opportunity = OfferOpportunity(
        offer_id="offer",
        invoice_id="inv",
        vendor_id="v",
        vendor_name="Acme",
        invoice_number="INV-1",
        base_amount=Decimal("1000.00"),
        currency="USD",
        tier_days=10,
        discount_percent=Decimal("2"),
        pay_by=date(2026, 6, 11),
        due_date=date(2026, 7, 1),
    )
    result = optimize(
        [opportunity],
        cost_of_capital_pct=Decimal("8"),
        today=today,
        cash_budget=None,
        reporting_currency="USD",
    )
    assert [r.selected for r in result.recommendations] == [True]
    plan = assemble_plan(
        [
            {
                "invoice_id": "inv",
                "due_date": date(2026, 7, 1),
                "amount": Decimal("600.00"),
                "committed": True,
                "discount_date": None,
                "discount_percent": None,
            }
        ],
        optimizer_result=result,
        opening_balance=Decimal("5000"),
        min_balance_threshold=None,
        granularity="month",
        horizon_days=60,
        today=today,
    )
    assert sum(p.outflow for p in plan.periods) == Decimal("580.00")

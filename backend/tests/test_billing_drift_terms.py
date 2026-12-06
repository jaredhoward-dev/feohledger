"""Billing drift against the payment record and the contract's terms (#803).

`services/billing_drift_terms.py`: a late fee on an invoice whose previous
invoice was paid on time (`late_fee_on_time_payment`), and a charge the linked
contract does not list (`charge_not_in_contract`). The pure helpers are tested
directly; the rest runs `refresh_warnings` against real tenant databases, since
both checks are defined by their queries (which previous invoice, which payment
counts as paid, which contract lines).
"""

from __future__ import annotations

import re
import uuid
from datetime import UTC, date, datetime
from decimal import Decimal

import pytest
from sqlalchemy import select

from app.models.contract import Contract, ContractLineItem
from app.models.entity import Entity
from app.models.invoice import Invoice, InvoiceLineItem, InvoiceStatus
from app.models.payment import Payment
from app.models.vendor import Vendor
from app.services.billing_drift_terms import (
    charge_in_contract,
    charge_words,
    is_late_fee_line,
    paid_on_time,
)
from app.services.invoice_warnings import DEFAULT_FRAUD_RULES, refresh_warnings

TENANT = "a"

# ---------------------------------------------------------------------------
# Pure helpers
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "text",
    [
        "Late fee",
        "LATE PAYMENT CHARGE - invoice 1042",
        "Finance charge 1.5%",
        "Interest on overdue balance",
        "Past due fee",
        "Delinquency charge",
        "Late payment penalty",
    ],
)
def test_late_fee_line_recognised(text):
    assert is_late_fee_line(text)


@pytest.mark.parametrize(
    "text", [None, "", "Consulting services", "Interesting widgets", "Platelet counter"]
)
def test_ordinary_line_is_not_a_late_fee(text):
    assert not is_late_fee_line(text)


def test_charge_words_drop_digits_punctuation_and_connectors():
    assert charge_words("Support & Maintenance fee - Nov 2026 (12 of 12)") == frozenset(
        {"support", "maintenance", "fee", "nov"}
    )
    assert charge_words(None) == frozenset()


def test_charge_matches_contract_line_by_words_or_item_code():
    contract = [
        {"item_code": "SUP-1", "description": "Monthly support fee"},
        {"item_code": None, "description": "Hosting"},
    ]
    assert charge_in_contract({"description": "Support fee, monthly - Nov 2026"}, contract, [])
    assert charge_in_contract({"item_code": " sup-1 ", "description": "Retainer"}, contract, [])
    assert charge_in_contract({"description": "Hosting (EU region)"}, contract, [])
    assert not charge_in_contract({"description": "Platform surcharge"}, contract, [])


def test_allowed_charges_cover_a_line_and_ignore_junk_entries():
    assert charge_in_contract({"description": "Travel expenses, Nov"}, [], ["Travel expenses"])
    assert not charge_in_contract({"description": "Travel expenses"}, [], [None, 3, ""])


def test_paid_on_time_reads_the_last_completed_payment_as_a_utc_date():
    due = date(2026, 10, 31)
    on_due_day = datetime(2026, 10, 31, 23, 0, tzinfo=UTC)
    assert paid_on_time(status="paid", due_date=due, last_completed_at=on_due_day) == due
    late = datetime(2026, 11, 1, 1, 0, tzinfo=UTC)
    assert paid_on_time(status="paid", due_date=due, last_completed_at=late) is None
    assert paid_on_time(status="done", due_date=due, last_completed_at=late, grace_days=1) == date(
        2026, 11, 1
    )


@pytest.mark.parametrize(
    "status,due,completed",
    [
        ("payment_scheduled", date(2026, 10, 31), datetime(2026, 10, 1, tzinfo=UTC)),
        ("approved", date(2026, 10, 31), datetime(2026, 10, 1, tzinfo=UTC)),
        ("paid", None, datetime(2026, 10, 1, tzinfo=UTC)),
        ("paid", date(2026, 10, 31), None),
    ],
)
def test_paid_on_time_is_none_whenever_it_cannot_be_measured(status, due, completed):
    assert paid_on_time(status=status, due_date=due, last_completed_at=completed) is None


def test_rules_have_safe_defaults():
    assert DEFAULT_FRAUD_RULES["late_fee_on_time_enabled"] is True
    assert DEFAULT_FRAUD_RULES["late_fee_grace_days"] == 0
    assert DEFAULT_FRAUD_RULES["charge_not_in_contract_enabled"] is True


# ---------------------------------------------------------------------------
# refresh_warnings against real tenant databases
# ---------------------------------------------------------------------------


def _codes(warnings: list[dict], code: str) -> list[dict]:
    return [w for w in warnings if w.get("code") == code]


async def _entity(s) -> uuid.UUID:
    return (await s.execute(select(Entity.id).where(Entity.is_default))).scalar_one()


async def _vendor(mk, org_id) -> uuid.UUID:
    async with mk() as s:
        v = Vendor(organization_id=org_id, name="Fleet Card Co", status="active")
        s.add(v)
        await s.commit()
        return v.id


async def _previous_invoice(
    mk,
    org_id,
    vendor_id,
    *,
    status=InvoiceStatus.paid,
    payments: tuple[tuple[str, datetime, str], ...] = (),
    currency="USD",
) -> None:
    """The vendor's October invoice, due 31 Oct, with ``(amount, completed_at,
    status)`` payments."""
    async with mk() as s:
        inv = Invoice(
            organization_id=org_id,
            entity_id=await _entity(s),
            vendor_id=vendor_id,
            vendor_name="Fleet Card Co",
            invoice_number="FC-OCT",
            amount=Decimal("100.00"),
            currency=currency,
            invoice_date=date(2026, 10, 1),
            due_date=date(2026, 10, 31),
            status=status,
        )
        s.add(inv)
        await s.flush()
        for amount, completed_at, pay_status in payments:
            s.add(
                Payment(
                    invoice_id=inv.id,
                    entity_id=inv.entity_id,
                    amount=Decimal(amount),
                    method="ach",
                    status=pay_status,
                    completed_at=completed_at,
                )
            )
        await s.commit()


async def _refresh(
    mk,
    org_id,
    vendor_id,
    lines: list[tuple[str, str]],
    *,
    contract_id=None,
    org_settings=None,
) -> list[dict]:
    async with mk() as s:
        inv = Invoice(
            organization_id=org_id,
            entity_id=await _entity(s),
            vendor_id=vendor_id,
            vendor_name="Fleet Card Co",
            invoice_number=f"FC-{uuid.uuid4().hex[:6]}",
            amount=sum((Decimal(t) for _, t in lines), Decimal("0")),
            currency="USD",
            invoice_date=date(2026, 11, 1),
            due_date=date(2026, 11, 30),
            status=InvoiceStatus.ready_for_review,
            contract_id=contract_id,
        )
        s.add(inv)
        await s.flush()
        for n, (description, total) in enumerate(lines, start=1):
            s.add(
                InvoiceLineItem(
                    invoice_id=inv.id, line_number=n, description=description, total=Decimal(total)
                )
            )
        await s.flush()
        warnings = await refresh_warnings(s, inv, org_settings=org_settings)
        await s.commit()
        return warnings


_ON_TIME = datetime(2026, 10, 30, 15, 0, tzinfo=UTC)
_LATE = datetime(2026, 11, 3, 15, 0, tzinfo=UTC)


@pytest.mark.asyncio
async def test_late_fee_after_an_on_time_payment_is_flagged(realdb):
    org_id = realdb.info(TENANT).org_id
    mk = realdb.sessionmaker(TENANT)
    vendor_id = await _vendor(mk, org_id)
    await _previous_invoice(mk, org_id, vendor_id, payments=(("100.00", _ON_TIME, "completed"),))

    warnings = await _refresh(
        mk, org_id, vendor_id, [("Fuel", "400.00"), ("Late payment fee", "25.00")]
    )

    [finding] = _codes(warnings, "late_fee_on_time_payment")
    assert finding["type"] == "billing_drift"
    assert finding["severity"] == "warning"
    assert finding["params"] == {
        "item": "Late payment fee",
        "amount": "25.00",
        "currency": "USD",
        "previousInvoiceNumber": "FC-OCT",
        "paidOn": "2026-10-30",
        "dueDate": "2026-10-31",
    }


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "status,payments",
    [
        # Paid after the due date: the fee may be owed.
        (InvoiceStatus.paid, (("100.00", _LATE, "completed"),)),
        # An attempt that failed on time, its retry completed late: paid late.
        (InvoiceStatus.paid, (("100.00", _ON_TIME, "failed"), ("100.00", _LATE, "completed"))),
        # Part paid on time and the invoice still owing: not paid in full.
        (InvoiceStatus.approved, (("60.00", _ON_TIME, "completed"),)),
        # A scheduled payment is not a paid one.
        (InvoiceStatus.payment_scheduled, (("100.00", _ON_TIME, "pending"),)),
        # A voided payment moved no money.
        (InvoiceStatus.paid, (("100.00", _ON_TIME, "voided"),)),
    ],
)
async def test_late_fee_is_not_flagged_unless_paid_in_full_on_time(realdb, status, payments):
    org_id = realdb.info(TENANT).org_id
    mk = realdb.sessionmaker(TENANT)
    vendor_id = await _vendor(mk, org_id)
    await _previous_invoice(mk, org_id, vendor_id, status=status, payments=payments)

    warnings = await _refresh(mk, org_id, vendor_id, [("Finance charge", "12.00")])

    assert _codes(warnings, "late_fee_on_time_payment") == []


@pytest.mark.asyncio
async def test_late_fee_grace_days_and_the_off_switch(realdb):
    org_id = realdb.info(TENANT).org_id
    mk = realdb.sessionmaker(TENANT)
    vendor_id = await _vendor(mk, org_id)
    await _previous_invoice(mk, org_id, vendor_id, payments=(("100.00", _LATE, "completed"),))
    lines = [("Late fee", "25.00")]

    grace = {"fraud_rules": {"late_fee_grace_days": 3}}
    assert (
        len(
            _codes(
                await _refresh(mk, org_id, vendor_id, lines, org_settings=grace),
                "late_fee_on_time_payment",
            )
        )
        == 1
    )

    off = {"fraud_rules": {"late_fee_on_time_enabled": False, "late_fee_grace_days": 3}}
    assert (
        _codes(
            await _refresh(mk, org_id, vendor_id, lines, org_settings=off),
            "late_fee_on_time_payment",
        )
        == []
    )


@pytest.mark.asyncio
async def test_previous_invoice_in_another_currency_is_not_compared(realdb):
    org_id = realdb.info(TENANT).org_id
    mk = realdb.sessionmaker(TENANT)
    vendor_id = await _vendor(mk, org_id)
    await _previous_invoice(
        mk, org_id, vendor_id, currency="EUR", payments=(("100.00", _ON_TIME, "completed"),)
    )

    warnings = await _refresh(mk, org_id, vendor_id, [("Late fee", "25.00")])

    assert _codes(warnings, "late_fee_on_time_payment") == []


async def _contract(mk, org_id, vendor_id, *, lines, terms=None, currency="USD") -> uuid.UUID:
    async with mk() as s:
        c = Contract(
            organization_id=org_id,
            entity_id=await _entity(s),
            vendor_id=vendor_id,
            contract_number="MSA-7",
            currency=currency,
            terms=terms,
        )
        s.add(c)
        await s.flush()
        for code, description in lines:
            s.add(ContractLineItem(contract_id=c.id, item_code=code, description=description))
        await s.commit()
        return c.id


@pytest.mark.asyncio
async def test_charge_not_in_contract_flags_only_the_unlisted_line(realdb):
    org_id = realdb.info(TENANT).org_id
    mk = realdb.sessionmaker(TENANT)
    vendor_id = await _vendor(mk, org_id)
    contract_id = await _contract(
        mk,
        org_id,
        vendor_id,
        lines=[("SUP-1", "Monthly support fee")],
        terms={"allowed_charges": ["Travel expenses"]},
    )

    warnings = await _refresh(
        mk,
        org_id,
        vendor_id,
        [
            ("Support fee - monthly, Nov 2026", "1000.00"),
            ("Travel expenses Nov", "120.00"),
            ("Platform surcharge", "35.00"),
            ("Credit: Platform surcharge", "-35.00"),
        ],
        contract_id=contract_id,
    )

    [finding] = _codes(warnings, "charge_not_in_contract")
    assert finding["type"] == "billing_drift"
    assert finding["severity"] == "warning"
    assert finding["params"] == {
        "item": "Platform surcharge",
        "amount": "35.00",
        "currency": "USD",
        "contractNumber": "MSA-7",
    }


@pytest.mark.asyncio
async def test_charge_not_in_contract_needs_contract_lines_and_its_currency(realdb):
    org_id = realdb.info(TENANT).org_id
    mk = realdb.sessionmaker(TENANT)
    vendor_id = await _vendor(mk, org_id)
    lines = [("Platform surcharge", "35.00")]

    no_lines = await _contract(mk, org_id, vendor_id, lines=[])
    warnings = await _refresh(mk, org_id, vendor_id, lines, contract_id=no_lines)
    assert _codes(warnings, "charge_not_in_contract") == []

    in_eur = await _contract(mk, org_id, vendor_id, lines=[(None, "Hosting")], currency="EUR")
    warnings = await _refresh(mk, org_id, vendor_id, lines, contract_id=in_eur)
    assert _codes(warnings, "charge_not_in_contract") == []

    usd = await _contract(mk, org_id, vendor_id, lines=[(None, "Hosting")])
    off = {"fraud_rules": {"charge_not_in_contract_enabled": False}}
    warnings = await _refresh(mk, org_id, vendor_id, lines, contract_id=usd, org_settings=off)
    assert _codes(warnings, "charge_not_in_contract") == []


@pytest.mark.asyncio
async def test_late_fee_inside_the_grace_period_says_paid_on_and_due_not_by(realdb):
    """With `late_fee_grace_days`, a payment AFTER the due date counts as on
    time, so the sentence must not claim it was paid "by its due date": it
    states both dates and leaves the comparison to the reader."""
    org_id = realdb.info(TENANT).org_id
    mk = realdb.sessionmaker(TENANT)
    vendor_id = await _vendor(mk, org_id)
    # Due 31 Oct, paid 3 Nov: three days late, inside a 3-day grace.
    await _previous_invoice(mk, org_id, vendor_id, payments=(("100.00", _LATE, "completed"),))

    warnings = await _refresh(
        mk,
        org_id,
        vendor_id,
        [("Late fee", "25.00")],
        org_settings={"fraud_rules": {"late_fee_grace_days": 3}},
    )

    [finding] = _codes(warnings, "late_fee_on_time_payment")
    assert finding["params"]["paidOn"] == "2026-11-03"
    assert finding["params"]["dueDate"] == "2026-10-31"
    assert finding["message"] == (
        "Late fee (25.00 USD) looks like a late or finance charge, but this vendor's "
        "previous invoice FC-OCT was paid on 2026-11-03 (due 2026-10-31)"
    )
    assert "by its due date" not in finding["message"]


@pytest.mark.asyncio
async def test_a_failed_read_skips_the_check_without_poisoning_the_transaction(
    realdb, monkeypatch, caplog
):
    """The reads run in a SAVEPOINT: a statement that fails there is rolled back
    to it, the check is skipped with the exception's class logged, and the
    invoice save it is part of still commits."""
    from sqlalchemy import text

    from app.services import billing_drift_terms

    async def _boom(db, invoice):
        await db.execute(text("SELECT 1 / 0"))

    monkeypatch.setattr(billing_drift_terms, "_invoice_lines", _boom)
    org_id = realdb.info(TENANT).org_id
    mk = realdb.sessionmaker(TENANT)
    vendor_id = await _vendor(mk, org_id)
    await _previous_invoice(mk, org_id, vendor_id, payments=(("100.00", _ON_TIME, "completed"),))

    with caplog.at_level("WARNING", logger="app.services.billing_drift_terms"):
        warnings = await _refresh(mk, org_id, vendor_id, [("Late fee", "25.00")])

    assert _codes(warnings, "late_fee_on_time_payment") == []
    logged = [r.getMessage() for r in caplog.records]
    assert any(
        re.fullmatch(r"billing-drift terms check failed for invoice; skipped \(\w+\)", m)
        for m in logged
    ), logged

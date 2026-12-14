"""Every money request body takes its currency's own minor units (decisions §824).

Migration 0183 stores money to three places and the invoice body already holds
each figure to its currency (§823). These are the other bodies: payments,
credit memos, expenses, invoice line items, contracts and the POs drawn from
them, and approve-with-corrections. Each field takes up to three places; a
model validator (when the body names its currency) or the handler (when only
the parent record knows it) then holds the figure to ``input_places``: a KWD
value keeps its fils, a USD one with a third place is still a 422.

The pure halves run without a database; the ``realdb`` tests drive the routes
and read back what was stored.
"""

from __future__ import annotations

from decimal import Decimal
from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from pydantic import ValidationError
from sqlalchemy import select

from app.api.contracts import _refuse_places_beyond_contract_currency
from app.api.invoices import _LineItemInput
from app.api.refusals import refuse_places_beyond
from app.models.contract import Contract
from app.models.credit_memo import CreditMemo
from app.models.expense import Expense
from app.models.invoice import Invoice, InvoiceLineItem, InvoiceStatus
from app.models.vendor import Vendor
from app.schemas.contract import ContractCreate, ContractCreatePORequest, ContractRenew
from app.schemas.credit_memo import CreditMemoCreate, CreditMemoUpdate
from app.schemas.expense import (
    CorporateCardTransactionCreate,
    ExpenseCreate,
    ExpensePreapprovalCreate,
    ExpenseUpdate,
)
from app.schemas.payment import PaymentCreate, RecordPaymentOutsideRequest
from app.schemas.workflow import ApproveRequest

# --- bodies that name their currency: the schema judges --------------------


def test_an_expense_keeps_kwd_fils_and_refuses_a_third_cent():
    body = {"expense_date": "2026-06-01", "amount": "12.345"}
    assert ExpenseCreate(**body, currency="KWD").amount == Decimal("12.345")
    with pytest.raises(ValidationError, match="more decimal places"):
        ExpenseCreate(**body, currency="USD")
    with pytest.raises(ValidationError, match="more decimal places"):
        ExpenseCreate(**body)  # the USD default


def test_a_card_transaction_and_a_preapproval_follow_their_currency():
    txn = {"txn_date": "2026-06-01", "amount": "-1.005"}
    assert CorporateCardTransactionCreate(**txn, currency="BHD").amount == Decimal("-1.005")
    with pytest.raises(ValidationError, match="more decimal places"):
        CorporateCardTransactionCreate(**txn, currency="EUR")
    pre = {"title": "Trip", "estimated_amount": "500.125"}
    assert ExpensePreapprovalCreate(**pre, currency="OMR").estimated_amount == Decimal("500.125")
    with pytest.raises(ValidationError, match="more decimal places"):
        ExpensePreapprovalCreate(**pre, currency="USD")


def test_a_contract_holds_header_and_lines_to_its_currency():
    body = {
        "contract_number": "C-1",
        "vendor_id": "v",
        "total_value": "1000.125",
        "line_items": [{"unit_price": "1.001", "total": "10.010"}],
    }
    kwd = ContractCreate(**body, currency="KWD")
    assert kwd.total_value == Decimal("1000.125")
    assert kwd.line_items[0].unit_price == Decimal("1.001")
    with pytest.raises(ValidationError, match="total_value has more decimal places"):
        ContractCreate(**body, currency="USD")
    usd_line = {**body, "total_value": "1000.12"}
    with pytest.raises(ValidationError, match=r"line_items\.0\.unit_price"):
        ContractCreate(**usd_line, currency="USD")


def test_four_places_are_refused_everywhere():
    for build in (
        lambda: ExpenseCreate(expense_date="2026-06-01", amount="1.2345", currency="KWD"),
        lambda: ContractCreate(
            contract_number="C", vendor_id="v", currency="KWD", spend_limit="1.2345"
        ),
        lambda: _LineItemInput(total="1.2345"),
        lambda: ApproveRequest(amount="1.2345"),
        lambda: PaymentCreate(invoice_id="x", amount="1.2345"),
        lambda: CreditMemoCreate(memo_number="M", vendor_id=_UUID, amount="1.2345"),
    ):
        with pytest.raises(ValidationError):
            build()


# --- bodies without their currency: three places pass, the handler judges -


_UUID = "00000000-0000-0000-0000-000000000001"


def test_bodies_without_a_currency_take_three_places_at_the_field():
    assert _LineItemInput(unit_price="1.234", tax="0.001", total="1.235").total == Decimal("1.235")
    assert ApproveRequest(amount="1.234").amount == Decimal("1.234")
    assert PaymentCreate(invoice_id="x", amount="1.234").amount == Decimal("1.234")
    outside = RecordPaymentOutsideRequest(
        invoice_id=_UUID, method="ach", reference="r", paid_on="2026-06-01", amount="1.234"
    )
    assert outside.amount == Decimal("1.234")
    assert CreditMemoCreate(memo_number="M", vendor_id=_UUID, amount="1.234").amount == Decimal(
        "1.234"
    )
    assert CreditMemoUpdate(amount="1.234").amount == Decimal("1.234")
    assert ExpenseUpdate(amount="1.234").amount == Decimal("1.234")
    assert ContractRenew(end_date="2027-01-01", total_value="1.234").total_value == Decimal("1.234")
    assert ContractCreatePORequest(total="1.234").total == Decimal("1.234")


def test_the_handler_refusal_names_the_field_and_the_currency():
    refuse_places_beyond((("amount", Decimal("1.234")),), "KWD")
    refuse_places_beyond((("amount", Decimal("1.230")),), "USD")  # a trailing zero
    refuse_places_beyond((("amount", None),), "USD")
    with pytest.raises(HTTPException) as exc:
        refuse_places_beyond((("0.total", Decimal("1.234")),), "USD")
    assert exc.value.status_code == 422
    assert exc.value.detail[0]["loc"] == ["body", "0.total"]
    assert "USD" in exc.value.detail[0]["msg"]


def test_a_contract_re_coded_off_its_grid_is_refused_with_the_field_named():
    line = SimpleNamespace(unit_price=Decimal("1.000"), total=Decimal("2.345"))
    contract = SimpleNamespace(
        currency="KWD",
        total_value=Decimal("1000.000"),
        spend_limit=None,
        line_items=[line],
    )
    body = SimpleNamespace(line_items=None)
    # Re-coded to another three-decimal currency: nothing loses a place.
    _refuse_places_beyond_contract_currency(contract, {"currency": "BHD"}, body)
    with pytest.raises(HTTPException) as exc:
        _refuse_places_beyond_contract_currency(contract, {"currency": "USD"}, body)
    assert exc.value.detail[0]["loc"] == ["body", "line_items.0.total"]
    # The same re-code stating the lines on the cent grid goes through.
    restated = SimpleNamespace(line_items=[SimpleNamespace(unit_price=None, total=Decimal("2.35"))])
    _refuse_places_beyond_contract_currency(
        contract, {"currency": "USD", "line_items": [{}]}, restated
    )
    # No re-code: only the figures the edit sends are judged.
    _refuse_places_beyond_contract_currency(contract, {"title": "x"}, body)


# --- through the routes ------------------------------------------------------


async def _vendor(mk, org_id) -> str:
    async with mk() as s:
        v = Vendor(organization_id=org_id, name="Gulf Supplies")
        s.add(v)
        await s.commit()
        await s.refresh(v)
        return str(v.id)


async def _invoice(mk, org_id, *, currency: str, number: str, status=InvoiceStatus.new) -> str:
    async with mk() as s:
        inv = Invoice(
            organization_id=org_id,
            invoice_number=number,
            vendor_name="Gulf Supplies",
            amount=Decimal("100.125") if currency == "KWD" else Decimal("100.12"),
            currency=currency,
            status=status,
        )
        s.add(inv)
        await s.commit()
        await s.refresh(inv)
        return str(inv.id)


@pytest.mark.asyncio
async def test_an_extracted_kwd_line_echoed_back_is_kept_and_a_usd_third_place_is_not(realdb):
    """The nearer trigger: every edit of a KWD invoice's lines echoes the
    extracted fils back. It used to 422; now it is stored exactly."""
    mk = realdb.sessionmaker("a")
    org_id = realdb.info("a").org_id
    kwd = await _invoice(mk, org_id, currency="KWD", number="KWD-LINES")
    usd = await _invoice(mk, org_id, currency="USD", number="USD-LINES")
    line = {"description": "Cable", "quantity": "1", "unit_price": "100.125", "total": "100.125"}
    async with realdb.client(key="a", role="admin") as c:
        kept = await c.put(f"/api/invoices/{kwd}/line-items", json=[line])
        assert kept.status_code == 200, kept.text
        refused = await c.put(f"/api/invoices/{usd}/line-items", json=[line])
        assert refused.status_code == 422, refused.text
        assert refused.json()["detail"][0]["loc"] == ["body", "0.unit_price"]
    async with mk() as s:
        totals = (
            await s.execute(
                select(InvoiceLineItem.invoice_id, InvoiceLineItem.total).where(
                    InvoiceLineItem.invoice_id.in_([kwd, usd])
                )
            )
        ).all()
    assert [(str(i), t) for i, t in totals] == [(kwd, Decimal("100.125"))]


@pytest.mark.asyncio
async def test_an_approval_correction_follows_the_invoice_currency(realdb):
    mk = realdb.sessionmaker("a")
    org_id = realdb.info("a").org_id
    usd = await _invoice(
        mk, org_id, currency="USD", number="USD-APPROVE", status=InvoiceStatus.ready_for_review
    )
    async with realdb.client(key="a", role="admin") as c:
        refused = await c.post(f"/api/invoices/{usd}/approve", json={"amount": "100.125"})
    assert refused.status_code == 422, refused.text
    assert refused.json()["detail"][0]["loc"] == ["body", "amount"]
    async with mk() as s:
        stored = (await s.execute(select(Invoice).where(Invoice.id == usd))).scalar_one()
    assert (stored.status, stored.amount) == (InvoiceStatus.ready_for_review, Decimal("100.12"))


@pytest.mark.asyncio
async def test_a_kwd_approval_correction_is_not_refused_for_its_fils(realdb):
    mk = realdb.sessionmaker("a")
    org_id = realdb.info("a").org_id
    kwd = await _invoice(
        mk, org_id, currency="KWD", number="KWD-APPROVE", status=InvoiceStatus.ready_for_review
    )
    async with realdb.client(key="a", role="admin") as c:
        resp = await c.post(f"/api/invoices/{kwd}/approve", json={"amount": "100.126"})
    # Whatever else the approval path decides, it is never the places rule.
    assert "decimal places" not in resp.text
    if resp.status_code == 200:
        async with mk() as s:
            stored = (await s.execute(select(Invoice.amount).where(Invoice.id == kwd))).scalar_one()
        assert stored == Decimal("100.126")


@pytest.mark.asyncio
async def test_a_payment_cross_check_follows_the_invoice_currency(realdb):
    mk = realdb.sessionmaker("a")
    org_id = realdb.info("a").org_id
    usd = await _invoice(
        mk, org_id, currency="USD", number="USD-PAY", status=InvoiceStatus.approved
    )
    kwd = await _invoice(
        mk, org_id, currency="KWD", number="KWD-PAY", status=InvoiceStatus.approved
    )
    async with realdb.client(key="a", role="admin") as c:
        refused = await c.post("/api/payments", json={"invoice_id": usd, "amount": "100.125"})
        assert refused.status_code == 422, refused.text
        assert refused.json()["detail"][0]["loc"] == ["body", "amount"]
        kwd_resp = await c.post("/api/payments", json={"invoice_id": kwd, "amount": "100.125"})
        assert "decimal places" not in kwd_resp.text
        outside = await c.post(
            "/api/payments/record-outside",
            json={
                "invoice_id": usd,
                "method": "ach",
                "reference": "WIRE-1",
                "paid_on": "2026-06-01",
                "amount": "100.125",
            },
        )
        assert outside.status_code == 422, outside.text
        assert outside.json()["detail"][0]["loc"] == ["body", "amount"]


@pytest.mark.asyncio
async def test_a_credit_memo_keeps_its_fils_and_a_re_code_off_the_grid_is_refused(realdb):
    mk = realdb.sessionmaker("a")
    org_id = realdb.info("a").org_id
    vendor_id = await _vendor(mk, org_id)
    body = {"memo_number": "CM-KWD", "vendor_id": vendor_id, "amount": "12.345"}
    async with realdb.client(key="a", role="admin") as c:
        kwd = await c.post("/api/credit-memos", json={**body, "currency": "KWD"})
        assert kwd.status_code == 201, kwd.text
        usd = await c.post(
            "/api/credit-memos", json={**body, "memo_number": "CM-USD", "currency": "USD"}
        )
        assert usd.status_code == 422, usd.text
        memo_id = kwd.json()["id"]
        recoded = await c.patch(f"/api/credit-memos/{memo_id}", json={"currency": "USD"})
        assert recoded.status_code == 422, recoded.text
        assert recoded.json()["detail"][0]["loc"] == ["body", "amount"]
        async with mk() as s:
            memo = (
                await s.execute(select(CreditMemo).where(CreditMemo.id == memo_id))
            ).scalar_one()
        assert (memo.currency, memo.amount) == ("KWD", Decimal("12.345"))
        restated = await c.patch(
            f"/api/credit-memos/{memo_id}", json={"currency": "USD", "amount": "12.35"}
        )
        assert restated.status_code == 200, restated.text


@pytest.mark.asyncio
async def test_a_contract_keeps_its_fils_and_a_re_code_off_the_grid_is_refused(realdb):
    mk = realdb.sessionmaker("a")
    org_id = realdb.info("a").org_id
    vendor_id = await _vendor(mk, org_id)
    async with realdb.client(key="a", role="admin") as c:
        created = await c.post(
            "/api/contracts",
            json={
                "contract_number": "C-KWD-FILS",
                "vendor_id": vendor_id,
                "currency": "KWD",
                "total_value": "1000.125",
                "line_items": [{"description": "Lease", "unit_price": "1.001", "total": "1.001"}],
            },
        )
        assert created.status_code == 201, created.text
        cid = created.json()["id"]
        recoded = await c.patch(f"/api/contracts/{cid}", json={"currency": "USD"})
        assert recoded.status_code == 422, recoded.text
        assert recoded.json()["detail"][0]["loc"] == ["body", "total_value"]
        po = await c.post(f"/api/contracts/{cid}/create-po", json={"total": "1.0015"})
        assert po.status_code == 422, po.text
    async with mk() as s:
        contract = (await s.execute(select(Contract).where(Contract.id == cid))).scalar_one()
    assert (contract.currency, contract.total_value) == ("KWD", Decimal("1000.125"))


@pytest.mark.asyncio
async def test_an_expense_keeps_its_fils_and_a_re_code_off_the_grid_is_refused(realdb):
    mk = realdb.sessionmaker("a")
    async with realdb.client(key="a", role="admin") as c:
        created = await c.post(
            "/api/expenses",
            json={"expense_date": "2026-06-01", "amount": "12.345", "currency": "KWD"},
        )
        assert created.status_code == 201, created.text
        eid = created.json()["id"]
        recoded = await c.patch(f"/api/expenses/{eid}", json={"currency": "USD"})
        assert recoded.status_code == 422, recoded.text
        assert recoded.json()["detail"][0]["loc"] == ["body", "amount"]
        usd = await c.post(
            "/api/expenses",
            json={"expense_date": "2026-06-01", "amount": "12.345", "currency": "USD"},
        )
        assert usd.status_code == 422, usd.text
    async with mk() as s:
        stored = (await s.execute(select(Expense).where(Expense.id == eid))).scalar_one()
    assert (stored.currency, stored.amount) == ("KWD", Decimal("12.345"))

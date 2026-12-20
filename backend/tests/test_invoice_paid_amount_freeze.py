"""An invoice with a payment row keeps its amounts and lines (decisions §857).

Every door that changes an existing invoice's money asks
`api/invoices.refuse_money_edit_with_payments`: a payment in any status, a
voided one included, freezes the header money and the lines' figures the way
§849 freezes the currency. Non-money edits (notes, descriptions, GL coding)
stay open. The last test walks `app/` so a new writer of those fields cannot
skip the helper unnoticed.
"""

from __future__ import annotations

import ast
import pathlib
import uuid
from decimal import Decimal

import pytest

from app.models import Invoice, InvoiceLineItem, Payment

CODE = "invoice_amounts_have_payments"


async def _seed(realdb, *, paid: bool):
    """A recalled invoice back in review with two lines and, when ``paid``, a
    voided payment row (the paid-then-voided-then-recalled shape)."""
    from sqlalchemy import select

    from app.models.entity import Entity
    from app.models.invoice import InvoiceStatus

    mk = realdb.sessionmaker("a")
    async with mk() as s:
        ent = (await s.execute(select(Entity.id).where(Entity.is_default))).scalar_one()
        inv = Invoice(
            organization_id=realdb.info("a").org_id,
            entity_id=ent,
            invoice_number=f"FRZ-{uuid.uuid4().hex[:8]}",
            vendor_name="Freeze Vendor",
            amount=Decimal("150.00"),
            currency="USD",
            status=InvoiceStatus.ready_for_review,
        )
        s.add(inv)
        await s.flush()
        s.add_all(
            [
                InvoiceLineItem(
                    invoice_id=inv.id,
                    line_number=1,
                    description="Widgets",
                    quantity=Decimal("2"),
                    unit_price=Decimal("50.00"),
                    total=Decimal("100.00"),
                ),
                InvoiceLineItem(
                    invoice_id=inv.id,
                    line_number=2,
                    description="Freight",
                    quantity=Decimal("1"),
                    unit_price=Decimal("50.00"),
                    total=Decimal("50.00"),
                ),
            ]
        )
        if paid:
            s.add(
                Payment(
                    invoice_id=inv.id,
                    entity_id=ent,
                    amount=Decimal("150.00"),
                    status="voided",
                )
            )
        await s.commit()
        return inv.id


def _lines(**override):
    rows = [
        {
            "line_number": 1,
            "description": "Widgets",
            "quantity": "2",
            "unit_price": "50.00",
            "total": "100.00",
        },
        {
            "line_number": 2,
            "description": "Freight",
            "quantity": "1",
            "unit_price": "50.00",
            "total": "50.00",
        },
    ]
    rows[0].update(override)
    return rows


async def _amount(realdb, inv_id):
    from sqlalchemy import select

    async with realdb.sessionmaker("a")() as s:
        return (await s.execute(select(Invoice.amount).where(Invoice.id == inv_id))).scalar_one()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "body",
    [
        {"amount": "175.00"},
        {"tax_amount": "12.00"},
        {"subtotal": "140.00"},
        {"amount": None},
    ],
)
async def test_patch_refuses_money_on_an_invoice_with_a_voided_payment(realdb, body):
    inv_id = await _seed(realdb, paid=True)
    async with realdb.client(key="a", role="admin") as c:
        r = await c.patch(f"/api/invoices/{inv_id}", json=body)
    assert r.status_code == 409, r.text
    assert r.json()["detail"]["code"] == CODE
    assert await _amount(realdb, inv_id) == Decimal("150.00")


@pytest.mark.asyncio
async def test_patch_allows_echoed_money_and_non_money_edits_with_a_payment(realdb):
    inv_id = await _seed(realdb, paid=True)
    async with realdb.client(key="a", role="admin") as c:
        r = await c.patch(
            f"/api/invoices/{inv_id}",
            json={"amount": "150.00", "description": "Corrected note"},
        )
    assert r.status_code == 200, r.text
    assert await _amount(realdb, inv_id) == Decimal("150.00")


@pytest.mark.asyncio
async def test_patch_changes_money_without_a_payment(realdb):
    inv_id = await _seed(realdb, paid=False)
    async with realdb.client(key="a", role="admin") as c:
        r = await c.patch(f"/api/invoices/{inv_id}", json={"amount": "175.00"})
    assert r.status_code == 200, r.text
    assert await _amount(realdb, inv_id) == Decimal("175.00")


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "lines",
    [
        _lines(quantity="3", total="150.00"),
        _lines(unit_price="49.00"),
        _lines()[:1],
        [*_lines(), {"line_number": 3, "description": "Extra", "total": "1.00"}],
    ],
    ids=["quantity", "unit_price", "removed", "added"],
)
async def test_line_items_refuse_money_with_a_voided_payment(realdb, lines):
    from sqlalchemy import func, select

    inv_id = await _seed(realdb, paid=True)
    async with realdb.client(key="a", role="admin") as c:
        r = await c.put(f"/api/invoices/{inv_id}/line-items", json=lines)
    assert r.status_code == 409, r.text
    assert r.json()["detail"]["code"] == CODE
    async with realdb.sessionmaker("a")() as s:
        total = (
            await s.execute(
                select(func.sum(InvoiceLineItem.total)).where(InvoiceLineItem.invoice_id == inv_id)
            )
        ).scalar_one()
    assert total == Decimal("150.00")


@pytest.mark.asyncio
async def test_line_items_allow_descriptions_order_and_gl_with_a_payment(realdb):
    """Same figures, re-ordered, re-described and GL-coded: not a money change."""
    from sqlalchemy import select

    inv_id = await _seed(realdb, paid=True)
    lines = list(reversed(_lines(description="Blue widgets")))
    async with realdb.client(key="a", role="admin") as c:
        r = await c.put(f"/api/invoices/{inv_id}/line-items", json=lines)
    assert r.status_code == 200, r.text
    async with realdb.sessionmaker("a")() as s:
        descs = set(
            (
                await s.execute(
                    select(InvoiceLineItem.description).where(InvoiceLineItem.invoice_id == inv_id)
                )
            ).scalars()
        )
    assert descs == {"Blue widgets", "Freight"}


@pytest.mark.asyncio
async def test_line_items_change_money_without_a_payment(realdb):
    inv_id = await _seed(realdb, paid=False)
    async with realdb.client(key="a", role="admin") as c:
        r = await c.put(
            f"/api/invoices/{inv_id}/line-items", json=_lines(quantity="3", total="150.00")
        )
    assert r.status_code == 200, r.text


@pytest.mark.asyncio
async def test_approve_with_an_amount_correction_is_refused_with_a_voided_payment(realdb):
    inv_id = await _seed(realdb, paid=True)
    async with realdb.client(key="a", role="admin") as c:
        r = await c.post(f"/api/invoices/{inv_id}/approve", json={"amount": "175.00"})
    assert r.status_code == 409, r.text
    assert r.json()["detail"]["code"] == CODE
    assert await _amount(realdb, inv_id) == Decimal("150.00")


@pytest.mark.asyncio
async def test_the_helper_refuses_a_correction_only_when_a_payment_exists(realdb):
    """`review.approve_invoice`'s corrections reach the helper with the
    approver's values: refused with a payment, passed without, and an echoed
    amount passes either way."""
    from fastapi import HTTPException
    from sqlalchemy import select

    from app.api.invoices import refuse_money_edit_with_payments

    paid_id = await _seed(realdb, paid=True)
    open_id = await _seed(realdb, paid=False)
    async with realdb.sessionmaker("a")() as s:
        paid = (await s.execute(select(Invoice).where(Invoice.id == paid_id))).scalar_one()
        unpaid = (await s.execute(select(Invoice).where(Invoice.id == open_id))).scalar_one()
        with pytest.raises(HTTPException) as refused:
            await refuse_money_edit_with_payments(s, paid, header={"amount": Decimal("1")})
        assert refused.value.status_code == 409
        assert refused.value.detail["code"] == CODE
        await refuse_money_edit_with_payments(s, paid, header={"amount": Decimal("150")})
        await refuse_money_edit_with_payments(s, paid, header={"gl_account": "6000"})
        await refuse_money_edit_with_payments(s, unpaid, header={"amount": Decimal("1")})


# --- every writer of an existing invoice's money asks the helper -------------

_HEADER_MONEY = {
    "amount",
    "subtotal",
    "tax_amount",
    "discount_amount",
    "shipping_amount",
    "tax_rate",
}

#: (file, function) → why it may write invoice money without the helper. A
#: function that calls ``refuse_money_edit_with_payments`` needs no entry.
_EXEMPT = {
    ("app/api/portal.py", "flip_purchase_order"): "creates a new invoice's lines",
    ("app/services/currency_conversion.py", "materialize_reporting_amount"): (
        "writes the reporting-currency lock fields, never the invoice's own money"
    ),
    ("app/services/extraction.py", "run_extraction"): (
        "a read is never applied over a payment row (decisions §853)"
    ),
    ("app/services/extraction.py", "_apply_extraction"): "reached only from run_extraction (§853)",
    ("app/services/vendor_priors.py", "apply_priors_to_invoice"): (
        "reached only from run_extraction (§853)"
    ),
    ("app/services/exception_agents/resolvers/amount_mismatch.py", "apply"): (
        "re-points the caller's reference after review.approve_invoice's corrections, "
        "which ask the helper"
    ),
}


def _writers():
    """(file, function) for every function under app/ that assigns an invoice
    money attribute, ``setattr``s on an invoice, or builds an InvoiceLineItem."""
    root = pathlib.Path(__file__).resolve().parents[1]
    found: dict[tuple[str, str], ast.AST] = {}
    for path in sorted((root / "app").rglob("*.py")):
        rel = path.relative_to(root).as_posix()
        for fn in ast.walk(ast.parse(path.read_text())):
            if not isinstance(fn, ast.FunctionDef | ast.AsyncFunctionDef):
                continue
            for node in ast.walk(fn):
                hit = False
                if isinstance(node, ast.Assign | ast.AugAssign):
                    targets = node.targets if isinstance(node, ast.Assign) else [node.target]
                    hit = any(
                        isinstance(t, ast.Attribute)
                        and t.attr in _HEADER_MONEY
                        and isinstance(t.value, ast.Name)
                        and "inv" in t.value.id.lower()
                        for t in targets
                    )
                elif isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
                    if node.func.id == "setattr" and node.args:
                        first = node.args[0]
                        hit = isinstance(first, ast.Name) and "inv" in first.id.lower()
                    elif node.func.id == "InvoiceLineItem":
                        hit = True
                if hit:
                    found[(rel, fn.name)] = fn
                    break
    return found


def test_every_invoice_money_writer_asks_the_helper_or_says_why_not():
    writers = _writers()
    missing = [
        key
        for key, fn in writers.items()
        if key not in _EXEMPT
        and not any(
            isinstance(n, ast.Name | ast.Attribute)
            and getattr(n, "id", getattr(n, "attr", None)) == "refuse_money_edit_with_payments"
            for n in ast.walk(fn)
        )
    ]
    assert not missing, (
        "These functions write an invoice's money without "
        "`api/invoices.refuse_money_edit_with_payments` (decisions §857); call it, or add "
        f"an `_EXEMPT` entry saying why it cannot reach an invoice with a payment: {missing}"
    )
    stale = sorted(set(_EXEMPT) - set(writers))
    assert not stale, f"_EXEMPT names functions that no longer write invoice money: {stale}"
    for door in (
        ("app/api/invoices.py", "update_invoice"),
        ("app/api/invoices.py", "save_invoice_line_items"),
        ("app/services/review.py", "approve_invoice"),
    ):
        assert door in writers and door not in _EXEMPT, door

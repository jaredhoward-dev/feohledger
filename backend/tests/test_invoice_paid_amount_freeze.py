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


async def _seed(realdb, *, paid: bool, currency: str = "USD", amount: str = "150.00", **header):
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
            amount=Decimal(amount),
            currency=currency,
            status=InvoiceStatus.ready_for_review,
            **header,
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
        {"tax_rate": "7.50"},
        {"discount_amount": "5.00"},
        {"shipping_amount": "9.00"},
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
        _lines(tax="4.00"),
        _lines(total="99.00"),
        _lines()[:1],
        [*_lines(), {"line_number": 3, "description": "Extra", "total": "1.00"}],
    ],
    ids=["quantity", "unit_price", "tax", "total", "removed", "added"],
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
async def test_line_items_refuse_swapping_figures_between_lines_with_a_payment(realdb):
    """The same figures moved to the other line are a change: each line keeps
    its own, keyed by line number, not the set's multiset."""
    inv_id = await _seed(realdb, paid=True)
    lines = _lines(quantity="1", total="50.00")
    lines[1].update(quantity="2", total="100.00")
    async with realdb.client(key="a", role="admin") as c:
        r = await c.put(f"/api/invoices/{inv_id}/line-items", json=lines)
    assert r.status_code == 409, r.text
    assert r.json()["detail"]["code"] == CODE


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "override",
    [{"quantity": "2.0000"}, {"unit_price": "50.000"}, {"total": "100"}],
    ids=["quantity-four-places", "unit_price-three-places", "total-no-places"],
)
async def test_line_items_echoed_at_another_scale_save_with_a_payment(realdb, override):
    inv_id = await _seed(realdb, paid=True)
    async with realdb.client(key="a", role="admin") as c:
        r = await c.put(f"/api/invoices/{inv_id}/line-items", json=_lines(**override))
    assert r.status_code == 200, r.text


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("currency", "stored", "echo"),
    [("USD", "150.00", "150.0"), ("JPY", "2470", "2470.000"), ("KWD", "113.275", "113.2750")],
)
async def test_header_echoed_at_another_scale_saves_with_a_payment(realdb, currency, stored, echo):
    inv_id = await _seed(realdb, paid=True, currency=currency, amount=stored, tax_rate=Decimal("8"))
    async with realdb.client(key="a", role="admin") as c:
        r = await c.patch(
            f"/api/invoices/{inv_id}",
            json={"amount": echo, "tax_rate": "8.0", "notes": "echo"},
        )
    assert r.status_code == 200, r.text
    assert await _amount(realdb, inv_id) == Decimal(stored)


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

#: Every frozen column name, header and line (decisions §857). The walk below
#: flags an assignment to any of them on ANY object, since a variable's name
#: says nothing about what it holds; the exemptions say what it really is.
_FROZEN = {
    "amount",
    "subtotal",
    "tax_amount",
    "discount_amount",
    "shipping_amount",
    "tax_rate",
    "quantity",
    "unit_price",
    "tax",
    "total",
}
_STATEMENTS = {"update", "delete", "sa_update", "sa_delete"}
_TABLES = {"Invoice", "InvoiceLineItem"}

_NOT_AN_INVOICE = "writes a figure of another model, never an invoice's or its lines'"
#: (file, function) → why it may write one of those names without the helper.
#: A function that calls ``refuse_money_edit_with_payments`` needs no entry.
_EXEMPT = {
    ("app/api/portal.py", "flip_purchase_order"): "creates a new invoice's lines",
    ("app/api/invoices.py", "_delete_invoice_cascade"): (
        "deletes the invoice itself and clears a mirror link, not a figure of it"
    ),
    ("app/services/audit_summary.py", "get_or_build_summary"): (
        "an UPDATE of the summary cache (`meta`) only"
    ),
    ("app/services/currency_conversion.py", "materialize_reporting_amount"): (
        "writes the reporting-currency lock fields, never the invoice's own money"
    ),
    ("app/services/extraction.py", "run_extraction"): (
        "a read is never applied over a payment row (decisions §853)"
    ),
    ("app/services/extraction.py", "_apply_extraction"): "reached only from run_extraction (§853)",
    ("app/services/extraction.py", "drop_itemised_shipping"): (
        "edits an extraction result before it is applied (§853)"
    ),
    ("app/services/vendor_priors.py", "apply_priors_to_invoice"): (
        "reached only from run_extraction (§853)"
    ),
    ("app/services/exception_agents/resolvers/amount_mismatch.py", "apply"): (
        "re-points the caller's reference after review.approve_invoice's corrections, "
        "which ask the helper"
    ),
    ("app/api/cards.py", "_record_further_clearing"): _NOT_AN_INVOICE,
    ("app/api/purchase_orders.py", "_refresh_po_lines"): _NOT_AN_INVOICE,
    ("app/api/purchase_orders.py", "sync_pos_from_erp"): _NOT_AN_INVOICE,
    ("app/services/catalog_service.py", "apply_returned_cart"): _NOT_AN_INVOICE,
    ("app/services/e_invoice/cii.py", "_parse_line"): _NOT_AN_INVOICE,
    ("app/services/e_invoice/ubl.py", "_parse_line"): _NOT_AN_INVOICE,
    ("app/services/erp_adapters/netsuite.py", "_credit_sign_flipped"): _NOT_AN_INVOICE,
    ("app/services/extraction_adapters/aws_textract.py", "extract"): _NOT_AN_INVOICE,
    ("app/services/requisition_service.py", "recompute_total"): _NOT_AN_INVOICE,
}


def _hits(node) -> bool:
    if isinstance(node, ast.Assign | ast.AugAssign | ast.AnnAssign):
        targets = node.targets if isinstance(node, ast.Assign) else [node.target]
        flat = [e for t in targets for e in (t.elts if isinstance(t, ast.Tuple) else [t])]
        return any(isinstance(t, ast.Attribute) and t.attr in _FROZEN for t in flat)
    if not isinstance(node, ast.Call):
        return False
    name = node.func.id if isinstance(node.func, ast.Name) else getattr(node.func, "attr", None)
    first = node.args[0] if node.args else None
    if name == "InvoiceLineItem":
        return True
    if name in _STATEMENTS:
        return isinstance(first, ast.Name) and first.id in _TABLES
    if name == "setattr" and len(node.args) > 1:
        second = node.args[1]
        return (isinstance(first, ast.Name) and "inv" in first.id.lower()) or (
            isinstance(second, ast.Constant) and second.value in _FROZEN
        )
    return False


def _writers():
    """(file, function) for every function under app/ that assigns a frozen
    column name on any object, ``setattr``s on an invoice or a frozen name,
    builds an InvoiceLineItem, or runs an UPDATE / DELETE on Invoice or
    InvoiceLineItem."""
    root = pathlib.Path(__file__).resolve().parents[1]
    found: dict[tuple[str, str], ast.AST] = {}
    for src in sorted((root / "app").rglob("*.py")):
        rel = src.relative_to(root).as_posix()
        for fn in ast.walk(ast.parse(src.read_text())):
            if isinstance(fn, ast.FunctionDef | ast.AsyncFunctionDef) and any(
                _hits(n) for n in ast.walk(fn)
            ):
                found[(rel, fn.name)] = fn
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

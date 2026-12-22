"""Paid-invoice freezes: what an invoice with a payment row keeps.

A payment states what was sent for an invoice and to whom. Once a payment row
exists, in any status (a voided one included), the invoice's currency
(decisions §849), its amounts and lines, and its payee (§857) stay as the
payment recorded them; a correction goes through a credit memo or a new
invoice. These are the checks every writer of those fields calls: the invoice
router's ``PATCH`` and ``PUT /line-items``, and an approver's corrections in
``services/review``. They live in a service so the review service need not
import the router (``tests/test_services_do_not_import_routers.py``).
"""

from __future__ import annotations

import uuid
from collections import Counter
from decimal import ROUND_HALF_UP, Decimal

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.refusals import (
    INVOICE_AMOUNTS_HAVE_PAYMENTS,
    INVOICE_CURRENCY_HAS_PAYMENTS,
    INVOICE_PAYEE_HAS_PAYMENTS,
    coded_refusal,
)
from app.models.invoice import Invoice, InvoiceLineItem
from app.models.payment import Payment
from app.utils.minor_units import input_step

#: The header money an invoice's currency governs (decisions §823), as the
#: invoice router's ``_HEADER_MONEY`` names it.
_HEADER_MONEY = ("amount", "subtotal", "tax_amount", "discount_amount", "shipping_amount")


async def invoice_has_payment(db: AsyncSession, invoice_id: uuid.UUID) -> bool:
    """Whether a payment row exists for the invoice, in any status (a void one
    included). The one question both payment refusals below ask (§849, §857)."""
    return (
        await db.execute(select(Payment.id).where(Payment.invoice_id == invoice_id).limit(1))
    ).first() is not None


def amounts_refusal() -> dict:
    """The coded refusal for changing a paid invoice's money (decisions §857):
    what :func:`refuse_money_edit_with_payments` answers, and the
    ``edit_amounts`` verdict of ``GET /review-actions`` (§863)."""
    return coded_refusal(
        INVOICE_AMOUNTS_HAVE_PAYMENTS,
        "This invoice has a payment on record, so its amounts and line items cannot be "
        "changed: the payment states what was paid for it. Correct it with a credit memo "
        "or a new invoice.",
    )


def payee_refusal() -> dict:
    """The coded refusal for moving a paid invoice's payee (decisions §857):
    what :func:`refuse_payee_change_with_payments` answers, and the
    ``edit_payee`` verdict of ``GET /review-actions`` (§863)."""
    return coded_refusal(
        INVOICE_PAYEE_HAS_PAYMENTS,
        "This invoice has a payment on record, so its vendor, remittance address and "
        "payment method cannot be changed: the payment states who was paid. A different "
        "payee needs a new invoice.",
    )


async def paid_edit_verdicts(db: AsyncSession, invoice: Invoice) -> dict:
    """``{"edit_amounts", "edit_payee"}`` for ``GET /review-actions``: each
    ``None``, or the coded refusal ``PATCH`` / ``PUT /line-items`` / an
    approval's corrections answer a change to that part of an invoice with a
    payment row (decisions §857, §863). One question, asked once, so the edit
    screens grey the money, line figures, currency and payee before a save is
    refused, and leave GL coding, notes and descriptions open. The currency
    follows ``edit_amounts``: §849 refuses re-coding it on the same fact.

    These say only whether the payment freeze holds; the role, entry window
    and approval lock are the ``edit_financials`` verdict's, which a client
    reads first."""
    if not await invoice_has_payment(db, invoice.id):
        return {"edit_amounts": None, "edit_payee": None}
    return {"edit_amounts": amounts_refusal(), "edit_payee": payee_refusal()}


#: The header money an invoice with a payment row keeps (decisions §857): the
#: figures a payment was sent for. ``tax_rate`` is not money but it states how
#: ``tax_amount`` was reached, so it freezes with it.
PAID_HEADER_MONEY = (*_HEADER_MONEY, "tax_rate")
#: The line columns that state money; ``line_number``, ``item_code``,
#: ``description`` and ``gl_account`` do not, and stay editable.
PAID_LINE_MONEY = ("quantity", "unit_price", "tax", "total")


#: What each frozen figure is stored at, so a submitted echo is compared on
#: the column's own grid: ``quantity`` ``Numeric(12, 4)``, ``tax_rate``
#: ``Numeric(5, 2)``; money is put on its currency's grid by the flush hook
#: (``models/money_grid.round_money_on``), or kept at three places when the
#: invoice has no code (decisions §846).
_FIXED_STEPS = {"quantity": Decimal("0.0001"), "tax_rate": Decimal("0.01")}


def _as_stored(name: str, value, currency: str | None):
    """``value`` on the grid its column stores it at; None stays None."""
    if value is None:
        return None
    try:
        value = Decimal(value)
    except (ArithmeticError, TypeError, ValueError):
        return value
    if not value.is_finite():
        return value
    step = _FIXED_STEPS.get(name) or (input_step(currency) if currency else Decimal("0.001"))
    return value.quantize(step, rounding=ROUND_HALF_UP)


def _line_money(rows, currency: str | None) -> Counter:
    """The lines' money keyed by line number: ``(line_number, quantity,
    unit_price, tax, total)`` per line. Re-ordering or re-describing the same
    lines is not a change; a changed figure, an added or removed line, or a
    figure moved to another line number (a swap) is. ``rows`` are
    ``(line_number, *PAID_LINE_MONEY)`` tuples."""
    return Counter(
        (number, *(_as_stored(n, v, currency) for n, v in zip(PAID_LINE_MONEY, money, strict=True)))
        for number, *money in rows
    )


async def refuse_money_edit_with_payments(
    db: AsyncSession,
    invoice: Invoice,
    *,
    header: dict | None = None,
    lines: list | None = None,
) -> None:
    """409 ``invoice_amounts_have_payments`` when an edit changes the money of
    an invoice that has a payment row in any status (decisions §857).

    ``header`` is the edit's field → value map (``PATCH``'s body, the
    approver's corrections); only a value that differs from the stored one
    counts, so a save that echoes the figures back is not refused. ``lines`` is
    the full replacement line set (``PUT /line-items``), compared with the
    stored lines line number by line number on :data:`PAID_LINE_MONEY` alone.
    Both sides are put on the grid the column stores, so an echo written with
    more or fewer places than the stored figure is not a change.

    A payment states what was sent for this invoice. Changing its amount or
    lines afterwards would leave the payment's record and the invoice it paid
    telling two stories; a correction goes through a credit memo or a new
    invoice. Every writer of those fields on an existing invoice calls this;
    ``tests/test_invoice_paid_amount_freeze.py`` keeps it so."""
    changed = False
    if header:
        changed = any(
            name in header
            and _as_stored(name, header[name], invoice.currency)
            != _as_stored(name, getattr(invoice, name), invoice.currency)
            for name in PAID_HEADER_MONEY
        )
    if not changed and lines is not None:
        stored = (
            await db.execute(
                select(
                    InvoiceLineItem.line_number,
                    *(getattr(InvoiceLineItem, n) for n in PAID_LINE_MONEY),
                ).where(InvoiceLineItem.invoice_id == invoice.id)
            )
        ).all()
        # A submitted line with no number is saved as its position (1-based),
        # exactly as `PUT /line-items` numbers it.
        submitted = [
            (
                li.line_number if li.line_number is not None else i + 1,
                *(getattr(li, n) for n in PAID_LINE_MONEY),
            )
            for i, li in enumerate(lines)
        ]
        changed = _line_money(stored, invoice.currency) != _line_money(submitted, invoice.currency)
    if not changed or not await invoice_has_payment(db, invoice.id):
        return
    raise HTTPException(status_code=409, detail=amounts_refusal())


#: Who an invoice with a payment row pays, frozen like its money (decisions
#: §857): the linked vendor (``vendor_id``, which the payment run reads the
#: bank details through), the remittance address and the payment rail. The
#: vendor NAME is not here: a re-typed name that resolves to the same vendor
#: is a spelling fix, and one that resolves elsewhere moves ``vendor_id``.
PAID_PAYEE = ("vendor_id", "remit_to_address", "payment_method")


def payee_of(invoice: Invoice) -> dict:
    """The invoice's :data:`PAID_PAYEE` as stored now, to hand back to
    :func:`refuse_payee_change_with_payments` once an edit is applied."""
    return {name: getattr(invoice, name) for name in PAID_PAYEE}


def _payee_value(value):
    """A payee value as compared: text trimmed with blank read as none (a
    blank optional text field is stored NULL), an id as itself."""
    if isinstance(value, str):
        return value.strip() or None
    return value


async def refuse_payee_change_with_payments(
    db: AsyncSession, invoice: Invoice, before: dict
) -> None:
    """409 ``invoice_payee_has_payments`` when an applied edit moved the payee
    of an invoice that has a payment row in any status (decisions §857).

    Called after the edit is applied and the vendor re-linked, because only
    the link says whether a re-typed name names another vendor; the refusal
    rolls the request's transaction back with everything it applied. ``before``
    is :func:`payee_of` taken before the edit. A payment was sent to this
    payee; a different payee is a new invoice."""
    moved = any(
        _payee_value(before.get(name)) != _payee_value(getattr(invoice, name))
        for name in PAID_PAYEE
    )
    if not moved or not await invoice_has_payment(db, invoice.id):
        return
    raise HTTPException(status_code=409, detail=payee_refusal())


async def refuse_recode_with_payments(
    db: AsyncSession, invoice: Invoice, update_data: dict
) -> None:
    """409 ``invoice_currency_has_payments`` when the edit changes the
    currency of an invoice that has a payment row in any status.

    A payment's ``amount`` is what was sent, in the invoice's currency; a void
    payment keeps its row as that record. Re-coding the invoice would restate
    every such payment (and a run's total and label) in a currency it was
    never paid in, so the money stays as recorded and the re-code is refused
    (decisions §849)."""
    if "currency" not in update_data or update_data["currency"] == invoice.currency:
        return
    if await invoice_has_payment(db, invoice.id):
        raise HTTPException(
            status_code=409,
            detail=coded_refusal(
                INVOICE_CURRENCY_HAS_PAYMENTS,
                "This invoice has a payment on record, so its currency cannot be changed: "
                "the payment states what was paid in the invoice's current currency.",
            ),
        )

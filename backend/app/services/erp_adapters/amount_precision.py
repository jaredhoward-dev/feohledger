"""How many decimal places an ERP stores on a bill, and the refusal past them.

The one mechanism every direct adapter uses (decisions §837, §844). Each
adapter states :attr:`ErpAdapter.bill_amount_places`: the most decimal places
its bill API stores on a line amount and a total, as its vendor's own API
reference states it, or ``None`` when that reference shows it stores the
currency's own places (ISO 4217 minor units, ``utils/minor_units``). Where the
reference is silent or ambiguous the adapter states 2 and says so beside the
attribute, with the page checked: failing closed refuses a fils amount it
cannot prove the ERP keeps.

An amount finer than those places is refused before any call, with
``line_amount_precision``, never rounded: rounding a three-decimal amount
(KWD, BHD, OMR, JOD, TND, ...) to the cent would book a different sum than the
one approved. The limit is the currency's own places narrowed by the cap, so
the refusal meets a three-decimal amount the ERP keeps to the cent, and a
zero-decimal amount entered with cents (``100.50`` JPY, which §823 admits).

The write-backs that send money after the bill (a payment, an early-payment
discount booked as a vendor credit) run the same check on their amount with
:func:`writeback_precision_refusal`, on the same places: a payment of 115.005
KWD to an ERP that keeps two places would be booked as 115.01 or 115.00, and
the bill left over- or under-paid there (decisions §848).

Not an adapter itself; it registers nothing.
"""

from __future__ import annotations

from collections.abc import Iterable
from decimal import Decimal

from app.services.erp_adapters.base import (
    ErpAdapter,
    ErpPostResult,
    InvoicePayload,
    erp_preflight_refusal,
)
from app.services.erp_adapters.bill_allocation import BillRefusal, allocate_bill_lines
from app.utils.minor_units import exponent_for

#: The shared refusal code (``base.ERP_REFUSAL_CODES``).
LINE_AMOUNT_PRECISION = "line_amount_precision"


def finer_than(amount: Decimal | None, places: int) -> bool:
    """Whether ``amount`` has a non-zero digit past ``places`` decimal places."""
    if amount is None:
        return False
    scale = Decimal(1).scaleb(-places)
    return amount.quantize(scale) != amount


def stored_places(places: int | None, currency: str | None) -> int:
    """The places an ERP keeps for ``currency``: the currency's own, narrowed by its stated cap.

    A cap only ever narrows. A zero-decimal currency (JPY) keeps no places in an
    ERP that keeps two for USD, and §823 lets a JPY amount carry two places on
    entry (``100.50``), so ``min`` refuses that before the call rather than
    letting the ERP round it to whole yen (decisions §844).
    """
    own = exponent_for(currency)
    return own if places is None else min(places, own)


def bill_amounts(payload: InvoicePayload) -> Iterable[Decimal | None]:
    """Every money amount a bill push can put on the wire for ``payload``.

    The header figures, each line's stated total and tax, and each allocated
    bill line's gross, tax and net (what ``bill_allocation`` derives, which is
    what an adapter actually sends). A line's unit price is not a booked amount
    (several ERPs keep it to more places than the currency) and is not checked;
    the line amount it yields is. An allocation that refuses is not checked
    here: the adapter refuses it with its own code.
    """
    yield payload.amount
    yield payload.subtotal
    yield payload.tax_amount
    yield payload.discount_amount
    yield payload.shipping_amount
    for item in payload.line_items:
        yield item.total
        yield item.tax
    try:
        allocation = allocate_bill_lines(payload)
    except BillRefusal:
        return
    yield allocation.tax_total
    for line in allocation.lines:
        yield line.gross
        yield line.tax
        yield line.net


def exceeds_stored_places(payload: InvoicePayload, places: int | None) -> bool:
    """Whether any amount of ``payload`` is finer than the ERP stores for its currency."""
    limit = stored_places(places, payload.currency)
    return any(finer_than(amount, limit) for amount in bill_amounts(payload))


def writeback_precision_refusal(
    adapter: ErpAdapter, amount: Decimal | None, currency: str | None, provider: str
) -> ErpPostResult | None:
    """The pre-flight refusal for a write-back amount finer than the ERP stores, else None.

    Every adapter's ``post_payment`` and ``post_discount_credit`` calls this
    after its lookup for our own earlier write and before anything is created
    (decisions §848): a write left unconfirmed may already stand in the ERP,
    and the resume must find it (idempotent on the payment id), never refuse
    it and drop its record. Checked on
    :attr:`ErpAdapter.bill_amount_places` narrowed to the currency's own
    places, exactly as a bill push is checked (§844). The refusal is
    ``line_amount_precision`` and ``not_posted``: the write-back records it
    (``payment.erp_post_failed`` / ``payment.erp_discount_credit_failed`` and
    an ``erp_reconciliation`` exception) and drops its reservation, since
    this attempt created nothing; it is never retried as a transient failure.
    """
    if finer_than(amount, stored_places(adapter.bill_amount_places, currency)):
        return erp_preflight_refusal(provider, LINE_AMOUNT_PRECISION)
    return None

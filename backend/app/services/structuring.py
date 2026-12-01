"""Same-vendor rolling-window spend aggregation — the structuring guard.

Approval thresholds (`max_invoice_amount` / `require_cfo_above`) were only
ever evaluated per-invoice, so a payable could be split into several
under-threshold invoices for the same vendor (distinct invoice numbers, so
the exact-match duplicate detector in `invoice_warnings.py` never fires) and
each would individually clear every gate. This module sums a vendor's OTHER
recent invoices so `services.review._enforce_approval_thresholds` can
escalate on the aggregate even when no single invoice crosses it alone.

Config lives under `Organization.settings.fraud_rules` alongside the other
fraud-rule knobs (`invoice_warnings.DEFAULT_FRAUD_RULES`), not a separate
settings block.

The window is keyed off `Invoice.created_at` (server-stamped, non-null),
never `invoice_date` (nullable, and echoed straight from the vendor's own
bill or AI extraction) — a structuring vendor is exactly the party who'd
omit or backdate that field to keep a split payable off this aggregate. The
sum is scoped to the evaluated invoice's entity, same as `budget_service`'s
rollups: a subsidiary's spend must never bleed into a sibling's.

It is NOT scoped to the invoice's currency. Unlike face values are never added
together, but a vendor billing USD 6,000 and GBP 6,000 in one week owes over
10,000 of reporting currency all the same, and a currency filter let both
slip under a 10,000 CFO gate. So :func:`vendor_window_spend` reads every
currency in the window, and :func:`structuring_gate_amount` expresses each
row in the org's reporting currency at the rate LOCKED on that row — the
`approval_chain.reporting_gate_amount` rule every approval gate uses, never a
rate fetched now. A row that cannot be expressed (no lock, a lock for another
currency pair, no currency at all) makes the aggregate inexpressible, which
every gate reads as fail-closed: a human, and for the CFO gate a CFO, decides.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import TYPE_CHECKING

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.invoice import Invoice
from app.services.invoice_warnings import DEFAULT_FRAUD_RULES
from app.tenant import apply_entity_scope

if TYPE_CHECKING:
    from app.services.approval_chain import GateAmount

# Statuses that never represented real spend — excluded from the aggregate.
# Everything else counts, INCLUDING still-pending invoices: the structuring
# pattern is submitting several invoices in quick succession, not necessarily
# ones that have already cleared review.
_EXCLUDED_STATUSES = ("rejected", "failed")


def get_structuring_config(org_settings: dict | None) -> dict:
    """Merge org overrides over the structuring defaults. Mirrors
    `invoice_warnings._fraud_config`'s per-key override pattern."""
    overrides = (org_settings or {}).get("fraud_rules") or {}
    return {
        "enabled": overrides.get("structuring_enabled", DEFAULT_FRAUD_RULES["structuring_enabled"]),
        "window_days": overrides.get(
            "structuring_window_days", DEFAULT_FRAUD_RULES["structuring_window_days"]
        ),
    }


@dataclass(frozen=True)
class WindowRow:
    """One group of a vendor's other recent invoices sharing a currency and a
    locked reporting rate: ``amount`` is the group's face sum."""

    amount: Decimal
    currency: str | None
    reporting_currency: str | None
    reporting_source_currency: str | None
    reporting_fx_rate: Decimal | None


async def vendor_window_spend(
    db: AsyncSession,
    *,
    vendor_id: uuid.UUID,
    exclude_invoice_id: uuid.UUID | None,
    window_days: int,
    entity_id: uuid.UUID | None = None,
) -> list[WindowRow]:
    """This vendor's OTHER invoices over the trailing window, in every
    currency, grouped by currency and locked rate.

    Excludes `exclude_invoice_id` (the invoice currently being evaluated) and
    invoices that never represented real spend (rejected/failed), and is scoped
    to `entity_id` (never let a sibling subsidiary's spend inflate this one's
    aggregate). Grouping by the lock keeps one rate per group, so converting a
    group's sum is converting each of its rows.
    """
    query = (
        select(
            func.sum(Invoice.amount),
            Invoice.currency,
            Invoice.reporting_currency,
            Invoice.reporting_source_currency,
            Invoice.reporting_fx_rate,
        )
        .where(
            Invoice.vendor_id == vendor_id,
            Invoice.status.notin_(_EXCLUDED_STATUSES),
            Invoice.created_at >= datetime.now(UTC) - timedelta(days=window_days),
        )
        .group_by(
            Invoice.currency,
            Invoice.reporting_currency,
            Invoice.reporting_source_currency,
            Invoice.reporting_fx_rate,
        )
    )
    query = apply_entity_scope(query, Invoice, entity_id)
    if exclude_invoice_id is not None:
        query = query.where(Invoice.id != exclude_invoice_id)
    result = await db.execute(query)
    return [
        WindowRow(
            amount=Decimal(str(total or 0)),
            currency=cur,
            reporting_currency=rep_cur,
            reporting_source_currency=rep_src,
            reporting_fx_rate=rate,
        )
        for total, cur, rep_cur, rep_src, rate in result.all()
    ]


async def vendor_recent_spend(
    db: AsyncSession,
    *,
    vendor_id: uuid.UUID,
    exclude_invoice_id: uuid.UUID | None,
    window_days: int,
    currency: str = "USD",
    entity_id: uuid.UUID | None = None,
) -> Decimal:
    """The face sum of this vendor's OTHER recent invoices billed in
    `currency` — the same-currency slice of :func:`vendor_window_spend`. The
    gates do not compare this alone (see :func:`structuring_gate_amount`); it
    is the figure a refusal states when the whole window is in the invoice's
    own currency."""
    from app.services.payment_runs import payable_currency_code

    want = payable_currency_code(currency)
    rows = await vendor_window_spend(
        db,
        vendor_id=vendor_id,
        exclude_invoice_id=exclude_invoice_id,
        window_days=window_days,
        entity_id=entity_id,
    )
    return sum(
        (r.amount for r in rows if payable_currency_code(r.currency) == want),
        Decimal(0),
    )


@dataclass(frozen=True)
class StructuringAggregate:
    """The structuring aggregate as the approval gates measure it.

    * ``gate`` — this invoice plus the window, in the reporting currency
      (``approval_chain.GateAmount``); ``expressible=False`` when this invoice
      or any window row could not be expressed there (fail closed).
    * ``mixed`` — the window holds a currency other than the invoice's own.
    * ``recent_face`` — the window's face sum when it is all in the invoice's
      own currency (what a single-currency refusal states); with ``mixed`` it
      is the same-currency slice only.
    * ``recent_reporting`` — the whole window in the reporting currency (what
      a mixed-currency refusal states), counting only the rows it could
      express.
    * ``known`` — this invoice plus every window row that COULD be expressed;
      ``expressible`` is this invoice's own. What the human gates measure, so
      one unconvertible sibling (a NULL-currency row, decisions §473, or one
      with no locked rate) does not make every other invoice of the vendor
      unmeasurable.
    * ``window_inexpressible`` — some window row could not be expressed, so
      ``known`` is a lower bound. The human path escalates that to the CFO
      gate; the unattended path reads ``gate`` and fails closed.
    """

    gate: GateAmount
    mixed: bool
    recent_face: Decimal
    recent_reporting: Decimal
    known: GateAmount
    window_inexpressible: bool = False


async def structuring_gate_amount(
    db: AsyncSession,
    invoice,
    *,
    amount: Decimal,
    window_days: int,
    org_settings: dict | None,
) -> StructuringAggregate:
    """``amount`` (this invoice's, in its own currency) plus the vendor's other
    recent spend in every currency, expressed in the reporting currency at each
    row's locked rate. The one aggregate the human approval gates
    (``review._enforce_approval_thresholds``) and the unattended auto-approve
    gates (``extraction.resolve_gate_aggregate``) both compare."""
    from app.services.approval_chain import GateAmount, reporting_gate_amount
    from app.services.currency_conversion import (
        reporting_amount_at_locked_rate,
        resolve_reporting_currency,
    )
    from app.services.payment_runs import payable_currency_code

    own = payable_currency_code(getattr(invoice, "currency", None))
    rows = await vendor_window_spend(
        db,
        vendor_id=invoice.vendor_id,
        exclude_invoice_id=invoice.id,
        window_days=window_days,
        entity_id=getattr(invoice, "entity_id", None),
    )
    same: list[WindowRow] = []
    other: list[WindowRow] = []
    for r in rows:
        (same if own is not None and payable_currency_code(r.currency) == own else other).append(r)
    recent_face = sum((r.amount for r in same), Decimal(0))

    # The invoice and its same-currency window at the INVOICE's lock, exactly
    # as before; each other-currency group at its own.
    head = reporting_gate_amount(invoice, amount=amount + recent_face, org_settings=org_settings)
    reporting_currency = resolve_reporting_currency(org_settings)
    other_total = Decimal(0)
    window_inexpressible = False
    for r in other:
        converted, unconverted = reporting_amount_at_locked_rate(
            amount=r.amount,
            currency=r.currency,
            reporting_currency=reporting_currency,
            persisted_reporting_currency=r.reporting_currency,
            persisted_reporting_source_currency=r.reporting_source_currency,
            persisted_fx_rate=r.reporting_fx_rate,
        )
        if unconverted:
            window_inexpressible = True
        else:
            other_total += converted
    own_reporting = reporting_gate_amount(invoice, amount=amount, org_settings=org_settings)
    known = GateAmount(
        amount=head.amount + other_total,
        currency=head.currency,
        expressible=head.expressible,
    )
    return StructuringAggregate(
        gate=GateAmount(
            amount=known.amount,
            currency=known.currency,
            expressible=known.expressible and not window_inexpressible,
        ),
        mixed=bool(other),
        recent_face=recent_face,
        recent_reporting=head.amount + other_total - own_reporting.amount,
        known=known,
        window_inexpressible=window_inexpressible,
    )

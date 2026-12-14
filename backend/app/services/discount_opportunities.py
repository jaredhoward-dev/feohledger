"""Discount-offer helpers shared by the discounts router, the payment paths and
the assistant tools.

These lived as private helpers in ``app/api/discounts.py`` (``name_maps``,
``build_opportunity``) and ``app/api/payments.py`` (``capture_discount_offers``)
while services imported them from the routers. They are moved here verbatim;
behaviour is unchanged. See ``backend/docs/dynamic-discounting.md``.
"""

from __future__ import annotations

import logging
import uuid
from datetime import date, datetime

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.discount import OFFER_SCOPE_VENDOR, DiscountOffer
from app.models.invoice import Invoice
from app.models.invoice_status import OPEN_AP_STATUSES
from app.models.organization import Organization
from app.models.payment import Payment
from app.models.vendor import Vendor
from app.services import discount_offers as offers_svc
from app.services.discount_auto_trigger import (
    _resolve_due_date,
    _tier_deadline,
    settled_invoice_status,
)
from app.services.discount_optimizer import OfferOpportunity
from app.services.payment_runs import payable_currency_code
from app.tenant import apply_entity_scope
from app.utils.currency_code import iso_currency_or_none

logger = logging.getLogger(__name__)


async def name_maps(
    db: AsyncSession, offers: list[DiscountOffer]
) -> tuple[dict[uuid.UUID, str], dict[uuid.UUID, tuple[str, str | None]]]:
    """Batch-resolve vendor names + invoice (number, vendor_name) for a page."""
    vendor_ids = {o.vendor_id for o in offers if o.vendor_id}
    invoice_ids = {o.invoice_id for o in offers if o.invoice_id}
    vmap: dict[uuid.UUID, str] = {}
    imap: dict[uuid.UUID, tuple[str, str | None]] = {}
    if vendor_ids:
        rows = await db.execute(select(Vendor.id, Vendor.name).where(Vendor.id.in_(vendor_ids)))
        vmap = {vid: name for vid, name in rows.all()}
    if invoice_ids:
        rows = await db.execute(
            select(Invoice.id, Invoice.invoice_number, Invoice.vendor_name).where(
                Invoice.id.in_(invoice_ids)
            )
        )
        imap = {iid: (num, vname) for iid, num, vname in rows.all()}
    return vmap, imap


async def vendor_open_currencies(
    db: AsyncSession, vendor_id: uuid.UUID, entity_id: uuid.UUID | None
) -> set[str | None]:
    """The currencies of a vendor's open invoices in one entity, each as a run
    may pay it (``payable_currency_code``; ``None`` for a missing or malformed
    code). Empty when the vendor has no open invoice there."""
    rows = await db.execute(
        apply_entity_scope(
            select(Invoice.currency)
            .where(Invoice.vendor_id == vendor_id, Invoice.status.in_(OPEN_AP_STATUSES))
            .distinct(),
            Invoice,
            entity_id,
        )
    )
    return {payable_currency_code(cur) for (cur,) in rows.all()}


def currency_unproven_against(currency: str | None, open_currencies: set[str | None]) -> bool:
    """A vendor-wide offer's currency is unproven when its vendor has open
    invoices and none of them is in it (decisions §831). A vendor with none
    proves nothing either way, so its offer is not flagged — the same predicate
    ``POST /offers`` refuses a named currency by."""
    if not open_currencies:
        return False
    code = payable_currency_code(currency)
    return code is None or code not in open_currencies


async def vendor_offer_currency_unproven(db: AsyncSession, offer: DiscountOffer) -> bool:
    """Read-time flag for a vendor-wide offer whose currency none of its
    vendor's open invoices (in the offer's entity) is in — chiefly offers made
    before §656, which took the organisation's currency. Never written to the
    row: the vendor's open invoices change, and the flag follows them."""
    if offer.scope != OFFER_SCOPE_VENDOR or offer.vendor_id is None:
        return False
    open_currencies = await vendor_open_currencies(db, offer.vendor_id, offer.entity_id)
    return currency_unproven_against(offer.currency, open_currencies)


async def build_opportunity(
    db: AsyncSession, offer: DiscountOffer, *, today: date
) -> OfferOpportunity | None:
    """Turn an open offer into a ranked optimizer opportunity (best tier today).

    Returns ``None`` when no tier is still achievable, or the offer's invoice is
    already paid / done. Reuses the sweep's
    deadline / due-date economics so router and background sweep agree.
    """
    tier = offers_svc.best_tier_for_date(
        offer.tiers or [],
        today,
        offer.valid_until,
        reference_date=offers_svc.offer_reference_date(offer),
    )
    if tier is None:
        return None
    # An offer whose invoice is already paid / done can never be taken, so it is
    # not an opportunity: ranking it inflated `/optimize`'s totals, the
    # dashboard's `projected_savings` and the copilot's plan by savings nobody
    # can realize — the same gate every accept path refuses on.
    if await settled_invoice_status(db, offer) is not None:
        return None
    pay_by = _tier_deadline(offer, tier, today)
    # `pay_by` is deliberately NOT the last fallback. It used to be, and it made
    # `days_accelerated` exactly 0 for any offer with no schedule/invoice due
    # date and no `valid_until` — every bulk negotiation — producing an ROI that
    # contradicted itself: a 0.00 % APR and `worthwhile: false` beside a
    # positive `net_benefit`, so the offer was permanently unrecommendable.
    # `None` means "no horizon"; the optimizer reports it as unrankable rather
    # than ranking it at zero.
    due_date = await _resolve_due_date(db, offer) or offer.valid_until
    return OfferOpportunity(
        offer_id=str(offer.id),
        invoice_id=str(offer.invoice_id) if offer.invoice_id else None,
        vendor_id=str(offer.vendor_id) if offer.vendor_id else None,
        vendor_name=None,
        invoice_number=None,
        base_amount=offer.base_amount,
        # `base_amount`'s own currency. The optimizer's totals are sums, and a
        # sum across currencies is not a number — see `optimize`'s
        # `reporting_currency` guard. A missing or malformed code is `None`,
        # never a guessed USD: `optimize` reads it as unconvertible, so the
        # offer keeps its (currency-free) ROI but joins no total and is never
        # spent against a cash budget (decisions §473).
        currency=iso_currency_or_none(offer.currency),
        # A vendor-wide offer whose currency its vendor's open invoices do not
        # prove (§831): `optimize` reads it as unconvertible, so it joins no
        # total and no cash budget, while its row keeps the code it states.
        currency_unproven=await vendor_offer_currency_unproven(db, offer),
        tier_days=int(tier["days"]),
        discount_percent=offers_svc.tier_percent(tier),
        pay_by=pay_by,
        due_date=due_date,
    )


async def capture_discount_offers(
    db: AsyncSession,
    *,
    org: Organization,
    payment: Payment,
    actor_id: uuid.UUID | None,
    now: datetime,
    invoice: Invoice | None = None,
) -> None:
    """Recognize `payment` settling an invoice that took an accepted discount
    and capture that `DiscountOffer` — the wiring
    `discount_offers.mark_captured` was missing (issue #280): without a
    caller, `captured_amount`/`captured_at` never got set and the
    captured-savings KPI always read 0 even when discounts were genuinely
    accepted and paid at the discounted amount.

    Called from every path a `Payment` reaches `completed` — the synchronous
    adapter/card leg (`_execute_single_payment`) and the async webhook-driven
    completion (`payment_webhook`) — so a discount is recognized whether the
    rail confirms instantly or days later. Both callers already hold the
    `Invoice` and pass it in; `invoice=None` falls back to resolving it from
    `payment.invoice_id` for any future caller that doesn't. No invoice found
    is a no-op (nothing to match against). A payment BOOKED with a discount
    (`Payment.discount_offer_id`, migration 0104) captures exactly that offer
    for exactly `Payment.discount_amount`; one booked without captures the
    offer an applied credit memo on the invoice names
    (`CreditMemo.discount_offer_id`, decisions §520) — never one matched on an
    amount (see `discount_capture.capture_offer_for_settled_payment`).

    NOT called when the settlement verifier flagged a discrepancy — the
    capture rests on OUR authorized amount, which a divergent settlement has
    just contradicted. See the call site in `payment_webhook`.

    Best-effort, like the vendor card-notify email below: this labels a
    payment that already, definitely settled with a bookkeeping fact
    (realized discount savings) — it must never be the reason a payment
    that DID move money fails to record that it moved (or, on the webhook
    path, the reason a webhook delivery 5xxs and gets needlessly retried).
    The invoice lookup lives INSIDE the try for exactly that reason. A
    failure here is logged (class only — no invoice/vendor PII) and
    swallowed rather than propagated, mirroring `notify_vendor_of_card`'s
    own safety net.

    **The capture runs in a SAVEPOINT** (decisions §620 follow-up, round 56).
    Swallowing the exception is only safe if the session survives it: a DB
    error (a lock timeout on the offer row, a constraint) aborts the Postgres
    transaction, and the caller's later ``commit()`` is then answered with a
    ROLLBACK: the settlement written before the capture is silently lost. On
    the reconciler sweep the payment stayed ``submitted`` and was re-polled
    and re-settled every tick; on the webhook a settled payment went
    unrecorded while the delivery was acknowledged. Rolling back to the savepoint drops only
    the capture (and its audit row) and keeps the caller's transaction
    healthy. The caller's own pending writes are flushed BEFORE the savepoint
    opens and outside the ``try``: ``begin_nested()`` flushes them anyway, and
    a failure there is the caller's write failing, which must propagate, not
    be logged as a discount problem.
    """
    await db.flush()
    try:
        async with db.begin_nested():
            await _capture_discount_offers_in_savepoint(
                db, org=org, payment=payment, actor_id=actor_id, now=now, invoice=invoice
            )
    except Exception as exc:  # noqa: BLE001
        # Log the exception CLASS only, never the message (PII-out-of-logs
        # invariant — mirrors payment_erp_sync.py's own discipline). Never
        # `payment.invoice_id` either — best-effort but still no PII risk.
        logger.warning(
            "discount-offer capture failed for payment=%s: %s; payment settlement unaffected",
            payment.id,
            exc.__class__.__name__,
        )


async def _capture_discount_offers_in_savepoint(
    db: AsyncSession,
    *,
    org: Organization,
    payment: Payment,
    actor_id: uuid.UUID | None,
    now: datetime,
    invoice: Invoice | None,
) -> None:
    """The body of :func:`capture_discount_offers`, run inside its savepoint."""
    if invoice is None:
        inv_result = await db.execute(select(Invoice).where(Invoice.id == payment.invoice_id))
        invoice = inv_result.scalar_one_or_none()
    if invoice is None:
        return

    from app.services.discount_capture import capture_offer_for_settled_payment

    captured = await capture_offer_for_settled_payment(
        db,
        payment=payment,
        invoice_currency=invoice.currency,
        now=now,
    )
    if not captured:
        return

    from app.services.audit_dispatch import dispatch_audit

    for offer in captured:
        await dispatch_audit(
            db,
            correlation_id=payment.correlation_id or invoice.id,
            organization_id=org.id,
            actor_id=actor_id,
            action="discount_offer.captured",
            entity_type="discount_offer",
            entity_id=offer.id,
            details={
                "invoice_id": str(invoice.id),
                "payment_id": str(payment.id),
                "captured_amount": str(offer.captured_amount),
                "payment_amount": str(payment.amount),
            },
        )

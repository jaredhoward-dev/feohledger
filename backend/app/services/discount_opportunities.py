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
from collections.abc import Iterable
from datetime import date, datetime

from sqlalchemy import Select, any_, literal, select
from sqlalchemy.dialects.postgresql import ARRAY, UUID
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.discount import OFFER_SCOPE_VENDOR, DiscountOffer
from app.models.invoice import Invoice
from app.models.invoice_status import OPEN_AP_STATUSES
from app.models.organization import Organization
from app.models.payment import Payment
from app.models.vendor import Vendor
from app.services import discount_offers as offers_svc
from app.services.discount_auto_trigger import (
    _tier_deadline,
    offer_due_dates,
    settled_invoice_statuses,
)
from app.services.discount_capture import invoices_with_agreed_discount
from app.services.discount_optimizer import OfferOpportunity
from app.services.payment_runs import payable_currency_code
from app.tenant import apply_entity_scope
from app.utils.currency_code import iso_currency_or_none

logger = logging.getLogger(__name__)


def _uuid_array_any(ids: Iterable[uuid.UUID]):
    """``= ANY(:ids)`` over ONE array parameter, not an expanding ``IN`` that
    binds a parameter per id towards asyncpg's 32 767 ceiling (§841)."""
    return any_(literal(sorted(ids), ARRAY(UUID(as_uuid=True))))


async def name_maps(
    db: AsyncSession, offers: list[DiscountOffer]
) -> tuple[dict[uuid.UUID, str], dict[uuid.UUID, tuple[str, str | None]]]:
    """Batch-resolve vendor names + invoice (number, vendor_name) for a page
    or an optimizer run. The ids travel as one array parameter each, as in
    ``OfferCurrencyProof.load``: a run names every open offer (decisions §845)."""
    vendor_ids = {o.vendor_id for o in offers if o.vendor_id}
    invoice_ids = {o.invoice_id for o in offers if o.invoice_id}
    vmap: dict[uuid.UUID, str] = {}
    imap: dict[uuid.UUID, tuple[str, str | None]] = {}
    if vendor_ids:
        rows = await db.execute(
            select(Vendor.id, Vendor.name).where(Vendor.id == _uuid_array_any(vendor_ids))
        )
        vmap = {vid: name for vid, name in rows.all()}
    if invoice_ids:
        rows = await db.execute(
            select(Invoice.id, Invoice.invoice_number, Invoice.vendor_name).where(
                Invoice.id == _uuid_array_any(invoice_ids)
            )
        )
        imap = {iid: (num, vname) for iid, num, vname in rows.all()}
    return vmap, imap


def _open_invoice_currencies() -> Select:
    """A vendor's open invoices, as (vendor, entity, currency) — the ONE
    statement of "open invoice" both currency reads below are built on, so the
    single read and the grouped read cannot come to mean different rows."""
    return select(Invoice.vendor_id, Invoice.entity_id, Invoice.currency).where(
        Invoice.status.in_(OPEN_AP_STATUSES)
    )


async def vendor_open_currencies(
    db: AsyncSession, vendor_id: uuid.UUID, entity_id: uuid.UUID | None
) -> set[str | None]:
    """The currencies of a vendor's open invoices in one entity, each as a run
    may pay it (``payable_currency_code``; ``None`` for a missing or malformed
    code). Empty when the vendor has no open invoice there."""
    rows = await db.execute(
        apply_entity_scope(
            _open_invoice_currencies().where(Invoice.vendor_id == vendor_id).distinct(),
            Invoice,
            entity_id,
        )
    )
    return {payable_currency_code(cur) for _vendor, _entity, cur in rows.all()}


def currency_unproven_against(currency: str | None, open_currencies: set[str | None]) -> bool:
    """A vendor-wide offer's currency is unproven when its vendor has open
    invoices and none of them is in it (decisions §831). A vendor with none
    proves nothing either way, so its offer is not flagged — the same predicate
    ``POST /offers`` refuses a named currency by."""
    if not open_currencies:
        return False
    code = payable_currency_code(currency)
    return code is None or code not in open_currencies


def offer_needs_currency_proof(offer: DiscountOffer) -> bool:
    """Only a vendor-wide offer is proven against its vendor's invoices: an
    invoice-scoped one takes its invoice's own currency (§656)."""
    return offer.scope == OFFER_SCOPE_VENDOR and offer.vendor_id is not None


def offer_currency_unproven(offer: DiscountOffer, open_currencies: set[str | None]) -> bool:
    """The rule behind every ``currency_unproven`` flag: a vendor-wide offer
    whose currency none of its vendor's open invoices (in the offer's entity)
    is in — chiefly offers made before §656, which took the organisation's
    currency. Never written to the row: the vendor's open invoices change, and
    the flag follows them.

    ``open_currencies`` is that set, however it was fetched: one vendor's by
    ``vendor_open_currencies`` (what ``POST /offers`` refuses on), or a whole
    list's by ``OfferCurrencyProof``. Both answer through here, so they cannot
    come to disagree (decisions §841)."""
    if not offer_needs_currency_proof(offer):
        return False
    return currency_unproven_against(offer.currency, open_currencies)


class OfferCurrencyProof:
    """The open-invoice currencies of every vendor a list of offers names, read
    in ONE statement, so a page of offers or an optimizer run proves each
    offer's currency without a query per offer (decisions §841).

    Rows are kept per (vendor, invoice entity) and narrowed per offer in
    ``open_currencies``, which mirrors ``apply_entity_scope`` as
    ``vendor_open_currencies`` applies it: an offer with an entity sees that
    entity's invoices only, an offer with none sees the vendor's invoices in
    every entity."""

    def __init__(self, by_vendor: dict[uuid.UUID, dict[uuid.UUID | None, set[str | None]]]) -> None:
        self._by_vendor = by_vendor

    @classmethod
    async def load(cls, db: AsyncSession, offers: Iterable[DiscountOffer]) -> OfferCurrencyProof:
        vendor_ids = sorted({o.vendor_id for o in offers if offer_needs_currency_proof(o)})
        by_vendor: dict[uuid.UUID, dict[uuid.UUID | None, set[str | None]]] = {}
        if not vendor_ids:
            return cls(by_vendor)
        # The ids travel as ONE array parameter, not an `IN (:id_1 … :id_n)`:
        # the optimizer walks every open offer, and an expanding IN grows a
        # bind per vendor until asyncpg's 32 767-parameter ceiling refuses it.
        rows = await db.execute(
            _open_invoice_currencies()
            .where(Invoice.vendor_id == _uuid_array_any(vendor_ids))
            .distinct()
        )
        for vendor_id, entity_id, cur in rows.all():
            by_vendor.setdefault(vendor_id, {}).setdefault(entity_id, set()).add(
                payable_currency_code(cur)
            )
        return cls(by_vendor)

    def open_currencies(self, offer: DiscountOffer) -> set[str | None]:
        """What ``vendor_open_currencies(db, offer.vendor_id, offer.entity_id)``
        would return, from the grouped read."""
        by_entity = self._by_vendor.get(offer.vendor_id, {})
        if offer.entity_id is None:
            return set().union(*by_entity.values())
        return set(by_entity.get(offer.entity_id, ()))

    def unproven(self, offer: DiscountOffer) -> bool:
        return offer_currency_unproven(offer, self.open_currencies(offer))


class OfferInvoiceFacts:
    """Each offer's invoice status, net due date and whether that invoice's
    discount is already agreed, read for a whole list of offers in three
    statements, so an optimizer run ranks N offers without a query per offer
    (decisions §845, §1016).

    The first two come from the same rules the single-offer reads use, which delegate to
    them: ``settled_invoice_statuses`` (the gate every accept path refuses on)
    and ``offer_due_dates`` (the sweep's ``_resolve_due_date``: the invoice's
    current schedule, else its own due date). Asking about an offer the facts
    were not loaded for raises ``KeyError``: a silent ``None`` would read as
    "not settled, no due date" and rank an offer nobody can take."""

    def __init__(
        self,
        settled: dict[uuid.UUID, str | None],
        due_dates: dict[uuid.UUID, date | None],
        agreed: dict[uuid.UUID, bool],
    ) -> None:
        self._settled = settled
        self._due_dates = due_dates
        self._agreed = agreed

    @classmethod
    async def load(
        cls, db: AsyncSession, offers: Iterable[DiscountOffer], *, as_of: date
    ) -> OfferInvoiceFacts:
        offers = list(offers)
        agreed = await invoices_with_agreed_discount(
            db, {o.invoice_id for o in offers if o.invoice_id is not None}, as_of=as_of
        )
        return cls(
            await settled_invoice_statuses(db, offers),
            await offer_due_dates(db, offers),
            {o.id: o.invoice_id in agreed for o in offers},
        )

    def discount_agreed(self, offer: DiscountOffer) -> bool:
        """An accepted offer already holds this open offer's invoice
        (``discount_capture.invoices_with_agreed_discount``)."""
        return self._agreed[offer.id]

    def settled_status(self, offer: DiscountOffer) -> str | None:
        """``settled_invoice_status(db, offer)``, from the grouped read."""
        return self._settled[offer.id]

    def due_date(self, offer: DiscountOffer) -> date | None:
        """``_resolve_due_date(db, offer)``, from the grouped read."""
        return self._due_dates[offer.id]


def build_opportunity(
    offer: DiscountOffer,
    *,
    today: date,
    currency_proof: OfferCurrencyProof,
    invoice_facts: OfferInvoiceFacts,
) -> OfferOpportunity | None:
    """Turn an open offer into a ranked optimizer opportunity (best tier today).

    ``currency_proof`` and ``invoice_facts`` are loaded once by the caller over
    every offer it is about to rank (``OfferCurrencyProof.load``,
    ``OfferInvoiceFacts.load``), and are required: an optional one would let a
    new caller fall back to a query per offer (decisions §841, §845). With both
    in hand it reads nothing itself, so it takes no session.

    Returns ``None`` when no tier is still achievable, or the offer's invoice is
    already paid / done, or has its discount agreed through another accepted
    offer. Reuses the sweep's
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
    if invoice_facts.settled_status(offer) is not None:
        return None
    # One invoice takes one discount, and a run takes the accepted one: this
    # offer's savings would be promised a second time (decisions §1016).
    if invoice_facts.discount_agreed(offer):
        return None
    pay_by = _tier_deadline(offer, tier, today)
    # `pay_by` is deliberately NOT the last fallback. It used to be, and it made
    # `days_accelerated` exactly 0 for any offer with no schedule/invoice due
    # date and no `valid_until` — every bulk negotiation — producing an ROI that
    # contradicted itself: a 0.00 % APR and `worthwhile: false` beside a
    # positive `net_benefit`, so the offer was permanently unrecommendable.
    # `None` means "no horizon"; the optimizer reports it as unrankable rather
    # than ranking it at zero.
    due_date = invoice_facts.due_date(offer) or offer.valid_until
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
        currency_unproven=currency_proof.unproven(offer),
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

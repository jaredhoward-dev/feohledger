"""Dynamic discounting & early-payment optimization endpoints.

Surfaces the supplier-offered discount lifecycle (create / accept / decline),
the per-invoice ROI calculator, the cash-constrained optimizer, bulk vendor
negotiations, and the captured/missed/projected-savings dashboard.

All money is ``Decimal`` end-to-end; every mutation is RBAC-gated and writes an
audit row. Reads are entity-scoped (multi-entity). The ROI economics (days
accelerated = tier deadline → net due date) are shared verbatim with the
auto-capture sweep via ``discount_auto_trigger._tier_deadline`` /
``_resolve_due_date``. See ``backend/docs/dynamic-discounting.md``.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import UTC, date, datetime
from decimal import Decimal

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import (
    ROLE_ADMIN,
    ROLE_AP_CLERK,
    ROLE_AP_MANAGER,
    ROLE_CFO,
    get_org_id,
    holds_any_role,
    require_roles,
)
from app.api.openapi_refusals import refusal_responses
from app.api.pagination import PaginationParams, paginated, pagination_params
from app.api.refusals import ActionRefusal, coded_refusal, role_not_permitted
from app.models.discount import (
    OFFER_SCOPE_INVOICE,
    OFFER_SCOPE_VENDOR,
    OFFER_STATUS_CAPTURED,
    OFFER_STATUS_DECLINED,
    OFFER_STATUS_EXPIRED,
    OFFER_STATUS_OFFERED,
    DiscountOffer,
)
from app.models.invoice import Invoice
from app.models.invoice_status import OPEN_AP_STATUSES
from app.models.organization import Organization
from app.models.user import User
from app.models.vendor import Vendor
from app.schemas.discount import (
    AcceptOfferRequest,
    BulkNegotiationRequest,
    DiscountDashboard,
    DiscountOfferCreate,
    DiscountOfferResponse,
    DiscountROIResponse,
    DiscountTier,
    OptimizerRecommendation,
    OptimizerRequest,
    OptimizerResponse,
)
from app.services import discount_offers as offers_svc
from app.services.audit_dispatch import dispatch_audit
from app.services.currency_conversion import resolve_reporting_currency
from app.services.discount_auto_trigger import (
    _tier_deadline,
    settled_invoice_statuses,
)
from app.services.discount_opportunities import (
    OfferCurrencyProof,
    OfferInvoiceFacts,
    build_opportunity,
    currency_unproven_against,
    name_maps,
    vendor_open_currencies,
)
from app.services.discount_optimizer import optimize
from app.services.discount_roi import compute_roi, days_between
from app.services.payment_runs import payable_currency_code
from app.services.payment_schedules import latest_schedule
from app.tenant import (
    apply_entity_scope,
    get_entity_id,
    get_tenant,
    get_tenant_db,
    get_write_entity_id,
)
from app.utils.dates import utc_today
from app.utils.minor_units import quantize_money

#: An invoice-scoped offer on an invoice that records no usable currency (NULL,
#: blank or malformed — `payment_runs.payable_currency_code`, the predicate the
#: run builder and the credit-memo guard read), whether or not the body names
#: one. The offer prices a payable in no stated currency, and an accepted offer
#: in a caller-named code would later all but decide the invoice's currency for
#: it — the same reasoning as `credit_memo_invoice_currency_unknown` (§473).
DISCOUNT_OFFER_INVOICE_CURRENCY_UNKNOWN = "discount_offer_invoice_currency_unknown"
#: An invoice-scoped offer naming a currency other than its invoice's. Such an
#: offer can never be deducted by a run (`discount_capture.applicable_discounts`)
#: nor captured, so it was a promise the ledger could only break.
DISCOUNT_OFFER_INVOICE_CURRENCY_MISMATCH = "discount_offer_invoice_currency_mismatch"
#: A scale that cannot be stored: two rungs for one day, or a percent that
#: rounds onto 0 or 100 (422, decisions §1016).
DISCOUNT_TIERS_INVALID = "discount_tiers_invalid"
#: A vendor-scoped `POST /offers` with no `currency`, whose vendor's open
#: invoices do not share exactly one: the base the caller typed states no
#: currency and none can be proved, so the caller must name it (422).
DISCOUNT_OFFER_VENDOR_CURRENCY_REQUIRED = "discount_offer_vendor_currency_required"
#: `POST /bulk-negotiate` refusals (409): nothing open to total, an open invoice
#: in no stated currency, or open invoices in more than one currency.
DISCOUNT_BULK_NO_OPEN_INVOICES = "discount_bulk_no_open_invoices"
DISCOUNT_BULK_CURRENCY_UNKNOWN = "discount_bulk_currency_unknown"
DISCOUNT_BULK_CURRENCIES_MIXED = "discount_bulk_currencies_mixed"

router = APIRouter(prefix="/discounts", tags=["discounts"])

_READ_ROLES = (ROLE_ADMIN, ROLE_AP_MANAGER, ROLE_AP_CLERK, ROLE_CFO)
_WRITE_ROLES = (ROLE_ADMIN, ROLE_AP_MANAGER)
# Deciding an offer — accept OR decline. The CFO owns the early-pay-vs-cash
# trade-off, so both halves of that one decision carry the same gate; splitting
# them let a CFO commit cash but not refuse.
_ACCEPT_ROLES = (ROLE_ADMIN, ROLE_AP_MANAGER, ROLE_CFO)

# Invoice statuses where payment is still pending — the set a vendor-wide bulk
# discount can still be captured against. That is the open-AP set, named rather
# than re-listed (`models/invoice_status`, issue #575).
_OPEN_FOR_DISCOUNT = OPEN_AP_STATUSES


@dataclass(frozen=True)
class _VendorOpenBalance:
    """A vendor's open invoices in one entity, and the one currency they share.

    ``currency`` is set only when every open invoice states the same usable
    code (``payable_currency_code``); otherwise ``refusal`` names why not —
    ``DISCOUNT_BULK_NO_OPEN_INVOICES`` / ``_CURRENCY_UNKNOWN`` /
    ``_CURRENCIES_MIXED``. The one rule both vendor-scoped create paths read for
    the currency of a vendor-wide figure.
    """

    amounts: list[Decimal]
    currency: str | None
    refusal: str | None


async def _vendor_open_balance(
    db: AsyncSession, vendor_id: uuid.UUID, entity_id: uuid.UUID
) -> _VendorOpenBalance:
    rows = (
        await db.execute(
            apply_entity_scope(
                select(Invoice.amount, Invoice.currency).where(
                    Invoice.vendor_id == vendor_id,
                    Invoice.status.in_(_OPEN_FOR_DISCOUNT),
                ),
                Invoice,
                entity_id,
            )
        )
    ).all()
    amounts = [amount for amount, _ in rows]
    if not rows:
        return _VendorOpenBalance(amounts, None, DISCOUNT_BULK_NO_OPEN_INVOICES)
    currencies = {payable_currency_code(cur) for _, cur in rows}
    if None in currencies:
        return _VendorOpenBalance(amounts, None, DISCOUNT_BULK_CURRENCY_UNKNOWN)
    if len(currencies) > 1:
        return _VendorOpenBalance(amounts, None, DISCOUNT_BULK_CURRENCIES_MIXED)
    (currency,) = currencies
    return _VendorOpenBalance(amounts, currency, None)


_BULK_REFUSAL_MESSAGES = {
    DISCOUNT_BULK_NO_OPEN_INVOICES: "Vendor has no open invoices to negotiate against",
    DISCOUNT_BULK_CURRENCY_UNKNOWN: (
        "An open invoice for this vendor records no currency; "
        "set it before proposing a vendor-wide offer"
    ),
    DISCOUNT_BULK_CURRENCIES_MIXED: (
        "This vendor's open invoices are in more than one currency; "
        "a vendor-wide offer can only total one"
    ),
}


# --------------------------------------------------------------------------- #
# Helpers
# --------------------------------------------------------------------------- #


def _parsed_tiers(tiers: list[DiscountTier]) -> list[dict]:
    """The scale as it will be stored, or a coded 422 saying what it must be.

    The schema bounds each rung as typed; ``parse_tiers`` also refuses two rungs
    for one day and a percent that rounds onto 0 or 100. Both create paths go
    through here: uncaught, its ``ValueError`` was a 500 (decisions §1016)."""
    try:
        return offers_svc.parse_tiers([t.model_dump() for t in tiers])
    except ValueError as exc:
        raise HTTPException(
            status_code=422,
            detail=coded_refusal(
                DISCOUNT_TIERS_INVALID,
                "Each tier needs its own number of days and a discount from 0.01% to 99.99%.",
            ),
        ) from exc


def _org_currency(org: Organization) -> str:
    """The org's reporting currency, via the one canonical resolver.

    This used to read `settings.reporting_currency` alone and fall back to a
    hardcoded "USD", which diverged from `resolve_reporting_currency` in two
    ways that both mislabel money: it ignored the rest of the resolution chain
    (`payments.home_currency`, then `invoice_defaults.currency`), so an org that
    set a home currency but no explicit reporting currency had every discount
    figure stamped USD; and it ignored the platform default
    (`FEOH_REPORTING_CURRENCY_DEFAULT`), so a non-USD deployment's fallback was
    wrong too.

    Kept as a named wrapper rather than inlined at the seven call sites so the
    delegation is visible and there is one place to look.
    """
    return resolve_reporting_currency(org.settings)


def _cost_of_capital(org: Organization) -> Decimal:
    from app.config import settings

    raw = ((org.settings or {}).get("discounting") or {}).get("cost_of_capital_pct")
    if raw is None:
        raw = settings.discount_cost_of_capital_pct
    return Decimal(str(raw))


def _response(
    offer: DiscountOffer,
    vmap: dict[uuid.UUID, str],
    imap: dict[uuid.UUID, tuple[str, str | None]],
    *,
    today: date | None = None,
) -> DiscountOfferResponse:
    """Map one offer onto the wire shape, reporting its EFFECTIVE status.

    An `offered` row whose `valid_until` has passed is expired whether or not
    the auto-capture sweep (off by default) has written that to the column —
    see `services/discount_offers.effective_status`.
    """
    vendor_name = vmap.get(offer.vendor_id) if offer.vendor_id else None
    invoice_number = None
    if offer.invoice_id and offer.invoice_id in imap:
        invoice_number, inv_vendor = imap[offer.invoice_id]
        vendor_name = vendor_name or inv_vendor
    return DiscountOfferResponse.from_db(
        offer,
        vendor_name=vendor_name,
        invoice_number=invoice_number,
        effective_status=offers_svc.effective_status(offer, as_of=today or utc_today()),
    )


def _roi_response(roi) -> DiscountROIResponse:
    return DiscountROIResponse(
        base_amount=roi.base_amount,
        discount_percent=roi.discount_percent,
        days_accelerated=roi.days_accelerated,
        savings=roi.savings,
        annualized_return_pct=roi.annualized_return_pct,
        cost_of_capital_pct=roi.cost_of_capital_pct,
        opportunity_cost=roi.opportunity_cost,
        net_benefit=roi.net_benefit,
        worthwhile=roi.worthwhile,
        horizon_known=roi.horizon_known,
    )


# --------------------------------------------------------------------------- #
# Accept / decline gates — what the endpoints raise from AND what each offer
# row's `actions` verdict is built from (issue #575 § One rule, one place)
# --------------------------------------------------------------------------- #

#: Accept refused: the offer's invoice is already `paid` / `done`, so accepting
#: would record a deduction no payment can ever take
#: (``discount_auto_trigger.settled_invoice_status``). ``params.status``.
DISCOUNT_OFFER_INVOICE_SETTLED = "discount_offer_invoice_settled"
#: Accept refused: no tier's window is still open today (or the offer's own
#: ``valid_until`` has passed).
DISCOUNT_OFFER_NO_CAPTURABLE_TIER = "discount_offer_no_capturable_tier"
#: Accept refused: the tier the caller named does not exist on the offer, or
#: its window has closed. Only an explicit ``tier_days`` can reach it.
DISCOUNT_OFFER_TIER_UNAVAILABLE = "discount_offer_tier_unavailable"
#: Accept or decline refused: the offer is no longer ``offered``
#: (``params.status``).
DISCOUNT_OFFER_NOT_OPEN = "discount_offer_not_open"
#: Decline refused: the offer lapsed more than ``DECLINE_GRACE_DAYS`` ago, so a
#: decline would record a refusal nobody made (``decline_window_closed``).
DISCOUNT_OFFER_DECLINE_WINDOW_CLOSED = "discount_offer_decline_window_closed"


def _accept_tier(offer: DiscountOffer, *, today: date, tier_days: int | None) -> dict | None:
    """The tier an accept would record: the named one while its window is
    open, else the best one still capturable today."""
    if tier_days is not None:
        return offers_svc.select_tier_for_date(
            offer.tiers or [],
            tier_days,
            today,
            offer.valid_until,
            reference_date=offers_svc.offer_reference_date(offer),
        )
    return offers_svc.best_tier_for_date(
        offer.tiers or [],
        today,
        offer.valid_until,
        reference_date=offers_svc.offer_reference_date(offer),
    )


def capturable_tier_days(offer: DiscountOffer, *, today: date) -> list[int]:
    """Every tier ``POST /accept`` would take by name today — the accept
    dialog offers these and no others (``_accept_tier``)."""
    return [
        int(t["days"])
        for t in (offer.tiers or [])
        if _accept_tier(offer, today=today, tier_days=int(t["days"])) is not None
    ]


def accept_refusal(
    offer: DiscountOffer,
    *,
    settled_status: str | None,
    today: date,
    tier_days: int | None = None,
) -> ActionRefusal | None:
    """Why ``POST /offers/{id}/accept`` would refuse, or ``None``.

    Every refusal the endpoint answers past its role dependency and the 404,
    in its order: a settled invoice, no tier to take, an offer no longer
    ``offered``. ``settled_status`` is ``settled_invoice_status`` for this
    offer, resolved by the caller (one query for a whole list page). Plain
    string details at the endpoint, as before; the verdict carries the code.
    """
    if settled_status is not None:
        return ActionRefusal(
            DISCOUNT_OFFER_INVOICE_SETTLED,
            f"The invoice is already {settled_status}; there is no payment left to discount",
            status.HTTP_409_CONFLICT,
            params={"status": settled_status},
        )
    if _accept_tier(offer, today=today, tier_days=tier_days) is None:
        if tier_days is not None:
            return ActionRefusal(
                DISCOUNT_OFFER_TIER_UNAVAILABLE,
                "No tier matches the requested days, or its window has closed",
                status.HTTP_422_UNPROCESSABLE_ENTITY,
            )
        return ActionRefusal(
            DISCOUNT_OFFER_NO_CAPTURABLE_TIER,
            "Offer has no capturable tier today",
            status.HTTP_409_CONFLICT,
        )
    return _not_open_refusal(offer, verb="accept")


def _not_open_refusal(offer: DiscountOffer, *, verb: str) -> ActionRefusal | None:
    if offer.status != OFFER_STATUS_OFFERED:
        return ActionRefusal(
            DISCOUNT_OFFER_NOT_OPEN,
            f"cannot {verb} an offer in status {offer.status!r} (must be 'offered')",
            status.HTTP_409_CONFLICT,
            params={"status": offer.status},
        )
    return None


def decline_refusal(offer: DiscountOffer, *, today: date) -> ActionRefusal | None:
    """Why ``POST /offers/{id}/decline`` would refuse, or ``None`` — the same
    two checks, in the same order, as ``discount_offers.decline_offer``, which
    still raises on them as a backstop for its other callers."""
    if offers_svc.decline_window_closed(offer, as_of=today):
        return ActionRefusal(
            DISCOUNT_OFFER_DECLINE_WINDOW_CLOSED,
            "cannot decline an offer whose validity window has closed (expired)",
            status.HTTP_409_CONFLICT,
        )
    return _not_open_refusal(offer, verb="decline")


async def _offer_responses(
    db: AsyncSession, offers: list[DiscountOffer], user: User, *, today: date
) -> list[DiscountOfferResponse]:
    """The wire rows, each with the caller's verdict on Accept / Decline
    (``actions``) and the tiers Accept would take (``capturable_tier_days``)."""
    vmap, imap = await name_maps(db, offers)
    may_decide = holds_any_role(user, _ACCEPT_ROLES)
    settled = await settled_invoice_statuses(db, offers) if may_decide else {}
    # One grouped read for the whole page, never a query per offer (§841).
    currency_proof = await OfferCurrencyProof.load(db, offers)
    out: list[DiscountOfferResponse] = []
    for offer in offers:
        resp = _response(offer, vmap, imap, today=today)
        resp.currency_unproven = currency_proof.unproven(offer)
        if may_decide:
            accept = accept_refusal(offer, settled_status=settled.get(offer.id), today=today)
            decline = decline_refusal(offer, today=today)
            resp.actions = {
                "accept": accept.verdict() if accept else None,
                "decline": decline.verdict() if decline else None,
            }
            resp.capturable_tier_days = (
                capturable_tier_days(offer, today=today) if accept is None else []
            )
        else:
            resp.actions = {"accept": role_not_permitted(), "decline": role_not_permitted()}
            resp.capturable_tier_days = []
        out.append(resp)
    return out


async def _get_offer_scoped(
    db: AsyncSession,
    offer_id: uuid.UUID,
    entity_id: uuid.UUID | None,
    *,
    for_update: bool = False,
) -> DiscountOffer:
    """The offer in the caller's entity scope, else 404.

    ``for_update=True`` is for the status writers (accept / decline): the row is
    locked BEFORE the refusal check reads its status, so of two racing
    decisions the second waits, re-reads the first's committed result
    (``populate_existing``) and answers the refusal's 409 instead of passing
    the same check, overwriting the first and writing a second audit row. Every
    other writer of an offer's status takes the same lock
    (``offers_svc.lock_offer``; ``backend/docs/dynamic-discounting.md``
    § Concurrency).
    """
    q = apply_entity_scope(
        select(DiscountOffer).where(DiscountOffer.id == offer_id), DiscountOffer, entity_id
    )
    if for_update:
        q = offers_svc.lock_offer(q)
    offer = (await db.execute(q)).scalar_one_or_none()
    if offer is None:
        raise HTTPException(status_code=404, detail="Discount offer not found")
    return offer


# --------------------------------------------------------------------------- #
# Offers — list / create / detail / accept / decline
# --------------------------------------------------------------------------- #


@router.get("/offers")
async def list_offers(
    pagination: PaginationParams = Depends(pagination_params),
    status_filter: str | None = Query(None, alias="status"),
    scope: str | None = None,
    vendor_id: uuid.UUID | None = None,
    db: AsyncSession = Depends(get_tenant_db),
    user: User = Depends(require_roles(*_READ_ROLES)),
    entity_id: uuid.UUID | None = Depends(get_entity_id),
):
    today = utc_today()
    # The EFFECTIVE status, not the stored column: a lapsed `offered` row is
    # `expired` from the calendar alone, and the only writer of that column is
    # the auto-capture sweep, which is off by default. Filtering on the column
    # put every lapsed offer in the "open" chip forever and none in "missed".
    live_status = offers_svc.effective_status_sql(today)
    query = apply_entity_scope(select(DiscountOffer), DiscountOffer, entity_id)
    if status_filter:
        # UI "missed" bucket = declined + expired.
        wanted: list[str] = []
        for s in status_filter.split(","):
            s = s.strip()
            if s == "missed":
                wanted.extend([OFFER_STATUS_DECLINED, OFFER_STATUS_EXPIRED])
            elif s:
                wanted.append(s)
        if wanted:
            query = query.where(live_status.in_(wanted))
    if scope:
        query = query.where(DiscountOffer.scope == scope)
    if vendor_id:
        query = query.where(DiscountOffer.vendor_id == vendor_id)

    total = (await db.execute(select(func.count()).select_from(query.subquery()))).scalar() or 0
    query = (
        query.order_by(DiscountOffer.created_at.desc(), DiscountOffer.id.desc())
        .offset(pagination.offset)
        .limit(pagination.limit)
    )
    rows = list((await db.execute(query)).scalars().all())
    items = await _offer_responses(db, rows, user, today=today)
    return paginated(items, total, pagination)


@router.post(
    "/offers",
    response_model=DiscountOfferResponse,
    status_code=status.HTTP_201_CREATED,
    responses=refusal_responses(
        {
            404: "No such invoice or vendor.",
            409: "The invoice or vendor cannot take an offer (no currency, or no open balance).",
        }
    ),
)
async def create_offer(
    body: DiscountOfferCreate,
    db: AsyncSession = Depends(get_tenant_db),
    org: Organization = Depends(get_tenant),
    user: User = Depends(require_roles(*_WRITE_ROLES)),
    org_id: uuid.UUID = Depends(get_org_id),
    entity_id: uuid.UUID = Depends(get_write_entity_id),
    scope_entity_id: uuid.UUID | None = Depends(get_entity_id),
):
    tiers = _parsed_tiers(body.tiers)

    invoice: Invoice | None = None
    base_amount = body.base_amount
    currency = body.currency
    # Where the stamped currency came from, for the audit row: the server now
    # works it out on two paths, from facts that can change afterwards.
    currency_source = "body"
    if body.scope == OFFER_SCOPE_INVOICE:
        if not body.invoice_id:
            raise HTTPException(status_code=422, detail="invoice_id required for invoice scope")
        # Scope the lookup to the caller's SELECTED entity, exactly as
        # `payment_runs.create_payment_run_for_invoices` and the credit-memo
        # path do. `entity_id` above is the write scope (what the new row is
        # STAMPED with); without this filter an operator with subsidiary A
        # selected could raise an offer stamped A against subsidiary B's
        # invoice — the offer then shows in A's queue while pricing B's
        # payable. Once accepted, the offer sets what a payment run pays for
        # that invoice (`payment_runs.payable_amounts`), so this is money, and
        # the sibling money path was fixed for exactly this shape. An
        # out-of-scope id is the same opaque 404 as a missing one, so the
        # response can't enumerate another entity's invoices.
        invoice = (
            await db.execute(
                apply_entity_scope(
                    select(Invoice).where(Invoice.id == body.invoice_id),
                    Invoice,
                    scope_entity_id,
                )
            )
        ).scalar_one_or_none()
        if invoice is None:
            raise HTTPException(status_code=404, detail="Invoice not found")
        # An invoice-scoped offer is the invoice owner's. A `vendor_id` naming
        # anyone else used to be stored as sent, which put the offer under the
        # wrong vendor's name here and in front of the wrong supplier in the
        # portal — who could accept a discount the real owner's payment then
        # lost. The portal now keys on the invoice regardless
        # (`api/portal._vendor_offer_filter`); this refuses the contradiction at
        # the write. Omitting `vendor_id`, or sending the invoice's own, is fine.
        if body.vendor_id is not None and body.vendor_id != invoice.vendor_id:
            raise HTTPException(
                status_code=422, detail="vendor_id does not match the invoice's vendor"
            )
        base_amount = base_amount if base_amount is not None else invoice.amount
        invoice_currency = payable_currency_code(invoice.currency)
        if invoice_currency is None:
            # Refused even when the caller names a currency: a EUR offer on a
            # balance in no stated currency cannot be proved to price it, and
            # the run builder refuses the invoice as `currency_unknown` until
            # someone sets its code anyway (decisions §473).
            raise HTTPException(
                status_code=409,
                detail=coded_refusal(
                    DISCOUNT_OFFER_INVOICE_CURRENCY_UNKNOWN,
                    "The invoice records no currency, so no discount can be offered "
                    "against it. Set the invoice's currency first.",
                ),
            )
        if currency is not None and payable_currency_code(currency) != invoice_currency:
            # The run deducts an offer only in its invoice's currency and the
            # capture leg only captures one there, so this offer could be
            # accepted and then never honoured. Refused at the write instead.
            raise HTTPException(
                status_code=409,
                detail=coded_refusal(
                    DISCOUNT_OFFER_INVOICE_CURRENCY_MISMATCH,
                    "The offer's currency is not the invoice's. An early-payment "
                    "discount is taken off the invoice, so it must be in the "
                    "invoice's currency.",
                ),
            )
        currency = invoice_currency
        currency_source = "invoice"
    elif body.scope == OFFER_SCOPE_VENDOR:
        if not body.vendor_id:
            raise HTTPException(status_code=422, detail="vendor_id required for vendor scope")
        if base_amount is None:
            raise HTTPException(
                status_code=422, detail="base_amount required for a vendor-scoped offer"
            )
        # The vendor is looked up in the caller's WRITE entity — the one the
        # offer is stamped with — exactly as `bulk_negotiate` does, with
        # unstamped (NULL-entity) vendors admitted for the same reason. Stored
        # unchecked, an unknown id reached the foreign key as a 500, and another
        # subsidiary's vendor was booked under this entity: the offer sat in
        # entity A's queue and in front of entity B's supplier in the portal.
        vendor = (
            await db.execute(
                apply_entity_scope(
                    select(Vendor.id).where(Vendor.id == body.vendor_id),
                    Vendor,
                    entity_id,
                    include_shared=True,
                )
            )
        ).scalar_one_or_none()
        if vendor is None:
            raise HTTPException(status_code=404, detail="Vendor not found")
        if currency is not None:
            # A named currency must be one the vendor's open invoices are in,
            # when it has any (§831): a vendor-wide offer is taken off those
            # invoices, so one in a currency none of them is in could be
            # accepted and never honoured — the invoice scope's refusal. A
            # vendor with no open invoice proves nothing, so the name stands.
            open_currencies = await vendor_open_currencies(db, body.vendor_id, entity_id)
            if currency_unproven_against(currency, open_currencies):
                raise HTTPException(
                    status_code=409,
                    detail=coded_refusal(
                        DISCOUNT_OFFER_INVOICE_CURRENCY_MISMATCH,
                        "The offer's currency is not one this vendor's open invoices "
                        "are in. An early-payment discount is taken off those invoices, "
                        "so it must be in their currency.",
                    ),
                )
        else:
            # The typed base states no currency, and the org's is not proof of
            # one (§160/§200). Read it off the vendor's open invoices — the same
            # rule `bulk_negotiate` totals by — or make the caller name it.
            balance = await _vendor_open_balance(db, body.vendor_id, entity_id)
            if balance.currency is None:
                raise HTTPException(
                    status_code=422,
                    detail=coded_refusal(
                        DISCOUNT_OFFER_VENDOR_CURRENCY_REQUIRED,
                        "Name the offer's currency: this vendor's open invoices "
                        "do not share one currency it could be read from.",
                    ),
                )
            currency = balance.currency
            currency_source = "vendor_open_invoices"

    if base_amount is None:
        raise HTTPException(status_code=422, detail="base_amount could not be resolved")
    if currency and base_amount != quantize_money(base_amount, currency):
        # A base finer than its currency's minor unit (¥1000.50) is refused,
        # not rounded, as the tax calculators do (decisions §655, §656).
        raise HTTPException(
            status_code=422,
            detail="base_amount has more decimal places than its currency allows",
        )

    # An invoice's offer is filed under the INVOICE's entity. With no entity
    # selected the write entity is the tenant's default, so an offer on a
    # subsidiary's invoice was missing from that subsidiary's offers, optimizer
    # and dashboard and stood in head office's (decisions §1016). With one
    # selected the lookup above already held the invoice to it.
    offer_entity_id = entity_id
    if invoice is not None and invoice.entity_id is not None:
        offer_entity_id = invoice.entity_id

    offer = DiscountOffer(
        organization_id=org_id,
        entity_id=offer_entity_id,
        scope=body.scope,
        # Already `UUID`s — the schema parses them, so a malformed id is a 422
        # rather than the 500 an unguarded `uuid.UUID(str)` used to raise.
        invoice_id=body.invoice_id,
        vendor_id=body.vendor_id,
        source=body.source,
        status=OFFER_STATUS_OFFERED,
        tiers=tiers,
        base_amount=base_amount,
        # Resolved above on every path: the invoice's, the body's, or the one
        # the vendor's open invoices share. Never the org's (§160).
        currency=currency.upper(),
        valid_from=body.valid_from,
        valid_until=body.valid_until,
        notes=body.notes,
    )
    db.add(offer)
    await db.flush()
    await dispatch_audit(
        db,
        correlation_id=uuid.uuid4(),
        organization_id=org_id,
        actor_id=user.id,
        action="discount_offer.created",
        entity_type="discount_offer",
        entity_id=offer.id,
        details={
            "scope": offer.scope,
            "source": offer.source,
            "tiers": tiers,
            "currency": offer.currency,
            "currency_source": currency_source,
            "base_amount": str(offer.base_amount),
        },
    )
    await db.commit()
    await db.refresh(offer)
    vmap, imap = await name_maps(db, [offer])
    return _response(offer, vmap, imap)


@router.get(
    "/offers/{offer_id}",
    response_model=DiscountOfferResponse,
    responses=refusal_responses({404: "No such discount offer."}),
)
async def get_offer(
    offer_id: uuid.UUID,
    db: AsyncSession = Depends(get_tenant_db),
    user: User = Depends(require_roles(*_READ_ROLES)),
    entity_id: uuid.UUID | None = Depends(get_entity_id),
):
    offer = await _get_offer_scoped(db, offer_id, entity_id)
    return (await _offer_responses(db, [offer], user, today=utc_today()))[0]


@router.post(
    "/offers/{offer_id}/accept",
    response_model=DiscountOfferResponse,
    responses=refusal_responses(
        {404: "No such discount offer.", 409: "The offer can no longer be accepted."}
    ),
)
async def accept_offer(
    offer_id: uuid.UUID,
    body: AcceptOfferRequest,
    db: AsyncSession = Depends(get_tenant_db),
    org_id: uuid.UUID = Depends(get_org_id),
    user: User = Depends(require_roles(*_ACCEPT_ROLES)),
    entity_id: uuid.UUID | None = Depends(get_entity_id),
):
    offer = await _get_offer_scoped(db, offer_id, entity_id, for_update=True)
    today = utc_today()
    # One gate, shared with the row's `actions.accept` verdict. It reads the
    # LOCKED row, so a concurrent accept or decline that committed first is
    # seen here and refused (`discount_offer_not_open`, 409). That status guard
    # is also the replay story: a re-sent accept — same tier or another — finds
    # the offer `accepted` and is refused, with no second write or audit row.
    settled = (await settled_invoice_statuses(db, [offer])).get(offer.id)
    refusal = accept_refusal(offer, settled_status=settled, today=today, tier_days=body.tier_days)
    if refusal is not None:
        raise refusal.http()
    tier = _accept_tier(offer, today=today, tier_days=body.tier_days)
    try:
        offers_svc.accept_offer(offer, tier=tier, actor_id=user.id, now=datetime.now(UTC))
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    await dispatch_audit(
        db,
        correlation_id=uuid.uuid4(),
        organization_id=org_id,
        actor_id=user.id,
        action="discount_offer.accepted",
        entity_type="discount_offer",
        entity_id=offer.id,
        details={"tier": offer.accepted_tier},
    )
    await db.commit()
    await db.refresh(offer)
    return (await _offer_responses(db, [offer], user, today=today))[0]


@router.post(
    "/offers/{offer_id}/decline",
    response_model=DiscountOfferResponse,
    responses=refusal_responses(
        {404: "No such discount offer.", 409: "The offer can no longer be declined."}
    ),
)
async def decline_offer(
    offer_id: uuid.UUID,
    db: AsyncSession = Depends(get_tenant_db),
    org_id: uuid.UUID = Depends(get_org_id),
    # `_ACCEPT_ROLES`, not `_WRITE_ROLES`: declining is the CHEAPER half of the
    # same decision accept already grants the CFO. Gating it to admin/ap_manager
    # left a CFO able to commit cash early but not to refuse the offer — and the
    # `/discounts` UI (open to admin/ap_manager/cfo) showed them a Decline button
    # the backend then 403'd. Declining moves no money; it only flips status.
    user: User = Depends(require_roles(*_ACCEPT_ROLES)),
    entity_id: uuid.UUID | None = Depends(get_entity_id),
):
    offer = await _get_offer_scoped(db, offer_id, entity_id, for_update=True)
    today = utc_today()
    # One gate, shared with the row's `actions.decline` verdict, read under the
    # row lock (see `accept_offer`).
    refusal = decline_refusal(offer, today=today)
    if refusal is not None:
        raise refusal.http()
    try:
        # `as_of` is what refuses a LAPSED offer. Accept already refuses one
        # (no tier is capturable past `valid_until`); without this, decline was
        # the one path that could still write a decision onto an offer the
        # calendar had closed — and it would land as `declined`, asserting a
        # refusal that never happened, on an append-only audit row.
        offers_svc.decline_offer(offer, now=datetime.now(UTC), as_of=today)
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    await dispatch_audit(
        db,
        correlation_id=uuid.uuid4(),
        organization_id=org_id,
        actor_id=user.id,
        action="discount_offer.declined",
        entity_type="discount_offer",
        entity_id=offer.id,
        details={},
    )
    await db.commit()
    await db.refresh(offer)
    return (await _offer_responses(db, [offer], user, today=today))[0]


# --------------------------------------------------------------------------- #
# ROI calculator (per invoice)
# --------------------------------------------------------------------------- #


@router.get(
    "/invoices/{invoice_id}/roi",
    response_model=DiscountROIResponse,
    responses=refusal_responses({404: "No such invoice."}),
)
async def invoice_roi(
    invoice_id: uuid.UUID,
    db: AsyncSession = Depends(get_tenant_db),
    org: Organization = Depends(get_tenant),
    user: User = Depends(require_roles(*_READ_ROLES)),
    entity_id: uuid.UUID | None = Depends(get_entity_id),
):
    invoice = (
        await db.execute(
            apply_entity_scope(select(Invoice).where(Invoice.id == invoice_id), Invoice, entity_id)
        )
    ).scalar_one_or_none()
    if invoice is None:
        raise HTTPException(status_code=404, detail="Invoice not found")

    # Net due date: payment schedule wins, else the invoice's own due_date.
    sched = await latest_schedule(db, invoice_id)
    due_date = (sched.due_date if sched else None) or invoice.due_date
    if due_date is None:
        raise HTTPException(
            status_code=422, detail="Invoice has no due date — cannot compute early-pay ROI"
        )

    today = utc_today()
    cost_of_capital = _cost_of_capital(org)

    # Prefer an open dynamic offer; fall back to the static payment-schedule term.
    offer = (
        await db.execute(
            select(DiscountOffer)
            .where(
                DiscountOffer.invoice_id == invoice_id,
                DiscountOffer.status == OFFER_STATUS_OFFERED,
            )
            .order_by(DiscountOffer.created_at.desc())
            .limit(1)
        )
    ).scalar_one_or_none()

    if offer is not None:
        tier = offers_svc.best_tier_for_date(
            offer.tiers or [],
            today,
            offer.valid_until,
            reference_date=offers_svc.offer_reference_date(offer),
        )
        if tier is not None:
            pay_by = _tier_deadline(offer, tier, today)
            roi = compute_roi(
                base_amount=offer.base_amount,
                discount_percent=offers_svc.tier_percent(tier),
                days_accelerated=days_between(pay_by, due_date),
                cost_of_capital_pct=cost_of_capital,
                currency=offer.currency,
            )
            return _roi_response(roi)

    # Static early-pay term.
    if sched and sched.discount_percent and sched.discount_date:
        roi = compute_roi(
            base_amount=invoice.amount,
            discount_percent=sched.discount_percent,
            days_accelerated=days_between(sched.discount_date, due_date),
            cost_of_capital_pct=cost_of_capital,
            currency=invoice.currency,
        )
        return _roi_response(roi)

    # No discount available — return a zeroed, not-worthwhile result.
    roi = compute_roi(
        base_amount=invoice.amount,
        discount_percent=Decimal("0"),
        days_accelerated=0,
        cost_of_capital_pct=cost_of_capital,
        currency=invoice.currency,
    )
    return _roi_response(roi)


# --------------------------------------------------------------------------- #
# Optimizer
# --------------------------------------------------------------------------- #


@router.post("/optimize", response_model=OptimizerResponse)
async def optimize_discounts(
    body: OptimizerRequest | None = None,
    db: AsyncSession = Depends(get_tenant_db),
    org: Organization = Depends(get_tenant),
    user: User = Depends(require_roles(*_READ_ROLES)),
    entity_id: uuid.UUID | None = Depends(get_entity_id),
):
    # `OptimizerRequest`, not a bare dict: this used to be
    # `Decimal(str(body["cash_budget"]))`, which reads exact but isn't — the
    # value had already been through `json.loads` and was a `float` by then, so
    # the budget the optimizer selected against was the rounded double. The
    # schema accepts the amount as an exact decimal STRING (the only JSON shape
    # that round-trips) and 422s the lossy one. See `_parse_exact_money`.
    cash_budget = body.cash_budget if body else None

    today = utc_today()
    cost_of_capital = _cost_of_capital(org)

    rows = list(
        (
            await db.execute(
                apply_entity_scope(
                    select(DiscountOffer).where(DiscountOffer.status == OFFER_STATUS_OFFERED),
                    DiscountOffer,
                    entity_id,
                )
            )
        )
        .scalars()
        .all()
    )
    offer_by_id = {str(o.id): o for o in rows}
    opportunities = []
    currency_proof = await OfferCurrencyProof.load(db, rows)
    invoice_facts = await OfferInvoiceFacts.load(db, rows, as_of=today)
    for offer in rows:
        opp = build_opportunity(
            offer, today=today, currency_proof=currency_proof, invoice_facts=invoice_facts
        )
        if opp is not None:
            opportunities.append(opp)

    vmap, imap = await name_maps(db, rows)
    result = optimize(
        opportunities,
        cash_budget=cash_budget,
        cost_of_capital_pct=cost_of_capital,
        today=today,
        # The totals below — and `cash_budget` itself — are in the org's
        # reporting currency; an offer in any other one is excluded from them
        # and reported on `unconvertible_count` instead of being added in.
        reporting_currency=_org_currency(org),
    )

    def _rec(r) -> OptimizerRecommendation:
        offer = offer_by_id.get(r.opportunity.offer_id)
        vendor_name = None
        invoice_number = None
        if offer is not None:
            if offer.vendor_id:
                vendor_name = vmap.get(offer.vendor_id)
            if offer.invoice_id and offer.invoice_id in imap:
                invoice_number, inv_vendor = imap[offer.invoice_id]
                vendor_name = vendor_name or inv_vendor
        return OptimizerRecommendation(
            offer_id=r.opportunity.offer_id,
            invoice_id=r.opportunity.invoice_id,
            vendor_id=r.opportunity.vendor_id,
            vendor_name=vendor_name,
            invoice_number=invoice_number,
            tier_days=r.opportunity.tier_days,
            discount_percent=r.opportunity.discount_percent,
            pay_by=r.opportunity.pay_by.isoformat(),
            roi=_roi_response(r.roi),
            # THIS row's currency — `roi.savings` comes off the offer's own
            # `base_amount`, so it is the offer's currency, which is the
            # response-level `currency` only when `unconvertible` is False.
            currency=r.opportunity.currency,
            selected=r.selected,
            cumulative_outlay=r.cumulative_outlay,
            unconvertible=r.unconvertible,
        )

    recs = [_rec(r) for r in result.recommendations]
    # Offers with no resolvable net due date: real `savings`, no APR, no
    # verdict. Carried apart from the ranking rather than sorted to the bottom
    # of it at a fabricated 0.00 %.
    unrankable = [_rec(r) for r in result.unrankable]

    return OptimizerResponse(
        cash_budget=cash_budget,
        currency=_org_currency(org),
        cost_of_capital_pct=result.cost_of_capital_pct,
        total_savings_available=result.total_savings_available,
        total_savings_selected=result.total_savings_selected,
        total_outlay_selected=result.total_outlay_selected,
        unconvertible_count=result.unconvertible_count,
        recommendations=recs,
        unrankable=unrankable,
    )


# --------------------------------------------------------------------------- #
# Bulk vendor negotiation
# --------------------------------------------------------------------------- #


@router.post(
    "/bulk-negotiate",
    response_model=DiscountOfferResponse,
    status_code=status.HTTP_201_CREATED,
    responses=refusal_responses(
        {404: "No such vendor.", 409: "The vendor has no open balance to negotiate against."}
    ),
)
async def bulk_negotiate(
    body: BulkNegotiationRequest,
    db: AsyncSession = Depends(get_tenant_db),
    org: Organization = Depends(get_tenant),
    user: User = Depends(require_roles(*_WRITE_ROLES)),
    org_id: uuid.UUID = Depends(get_org_id),
    entity_id: uuid.UUID = Depends(get_write_entity_id),
):
    # Already a `UUID` — the schema parses it, so a malformed id is a 422 here
    # rather than the 500 an unguarded `uuid.UUID(str)` used to raise.
    vendor_id = body.vendor_id
    tiers = _parsed_tiers(body.tiers)
    # Scope the vendor to the caller's write entity, exactly as `create_offer`
    # scopes its invoice lookup. The open-invoice sum below is already
    # entity-scoped, so without this the two halves disagreed: the vendor could
    # be another subsidiary's while the balance was the caller's, producing an
    # offer stamped entity A that points at entity B's supplier. It also closed
    # the gap between the two refusals — an out-of-entity vendor answered 409
    # ("no open invoices"), which confirms the id exists somewhere in the
    # tenant, where a missing one answers 404. Both are 404 now, so the
    # response cannot enumerate another entity's vendors.
    #
    # `include_shared=True` because a NULL `Vendor.entity_id` is an *unstamped*
    # row (pre-multi-entity, or created from an entity-less invoice), not a
    # deliberate "shared" marker — the same reading `services/vendor_matching`
    # takes, and excluding it would strand every legacy supplier.
    vendor = (
        await db.execute(
            apply_entity_scope(
                select(Vendor).where(Vendor.id == vendor_id),
                Vendor,
                entity_id,
                include_shared=True,
            )
        )
    ).scalar_one_or_none()
    if vendor is None:
        raise HTTPException(status_code=404, detail="Vendor not found")

    # The base is a SUM, so it is in the invoices' currency or it is nothing.
    # It used to be stamped with the org's currency whatever the invoices were
    # in, so ¥123,457 became a "$123,457" offer, and $1,000 + €2,000 a single
    # 3,000 base. One currency, read off the invoices, is the offer's; an open
    # invoice in no stated currency, or a second currency, refuses the whole
    # proposal rather than pick a subset nobody chose.
    balance = await _vendor_open_balance(db, vendor_id, entity_id)
    if balance.refusal is not None:
        raise HTTPException(
            status_code=409,
            detail=coded_refusal(balance.refusal, _BULK_REFUSAL_MESSAGES[balance.refusal]),
        )

    negotiation = offers_svc.build_bulk_offer(
        vendor_id=vendor_id,
        open_amounts=balance.amounts,
        currency=balance.currency,
        tiers=tiers,
        valid_until=body.valid_until,
        notes=body.notes,
    )
    # as_offer_kwargs() already supplies scope, source, vendor_id, base_amount,
    # tiers, valid_until, notes.
    offer = DiscountOffer(
        organization_id=org_id,
        entity_id=entity_id,
        status=OFFER_STATUS_OFFERED,
        **negotiation.as_offer_kwargs(),
    )
    db.add(offer)
    await db.flush()
    await dispatch_audit(
        db,
        correlation_id=uuid.uuid4(),
        organization_id=org_id,
        actor_id=user.id,
        action="discount_offer.bulk_created",
        entity_type="discount_offer",
        entity_id=offer.id,
        details={
            "vendor_id": str(vendor_id),
            "invoice_count": negotiation.invoice_count,
            "currency": offer.currency,
            "base_amount": str(offer.base_amount),
            "tiers": negotiation.tiers,
        },
    )
    await db.commit()
    await db.refresh(offer)
    vmap, imap = await name_maps(db, [offer])
    return _response(offer, vmap, imap)


# --------------------------------------------------------------------------- #
# Dashboard — captured / missed / projected savings
# --------------------------------------------------------------------------- #


@router.get("/dashboard", response_model=DiscountDashboard)
async def dashboard(
    db: AsyncSession = Depends(get_tenant_db),
    org: Organization = Depends(get_tenant),
    user: User = Depends(require_roles(*_READ_ROLES)),
    entity_id: uuid.UUID | None = Depends(get_entity_id),
):
    today = utc_today()

    def _scope(q):
        return apply_entity_scope(q, DiscountOffer, entity_id)

    # The whole rollup is reported under ONE currency code, so every money
    # figure in it must be denominated in that code. `captured_amount` and
    # `missed_amount` were bare cross-currency SUMs stamped with the reporting
    # currency: an org running USD + EUR offers got the two added together and
    # labelled USD — not an approximation but a different quantity, and one
    # that silently changed whenever the currency mix did. `projected_savings`
    # in this same response already filtered (the optimizer takes a
    # `reporting_currency` and reports `unconvertible_count`), so one field was
    # currency-correct while the two beside it were not.
    #
    # Deliberately filtered rather than converted: these are historical
    # realised figures, and fetching an FX rate on a dashboard read would make
    # the number non-deterministic (`services/cashflow` refuses the same trade
    # for the same reason). Counts of what was left out ride along instead, so
    # a partial figure is visibly partial.
    reporting_currency = _org_currency(org)

    def _in_reporting_currency(q):
        return q.where(func.upper(DiscountOffer.currency) == reporting_currency)

    # Every bucket below is keyed on the EFFECTIVE status, not the stored
    # column. An `offered` row whose `valid_until` has passed is expired by the
    # calendar; the only writer of that column is the auto-capture sweep, which
    # is OFF by default. Reading the column left every lapsed offer in the
    # `open` bucket and none in `missed`, so `capture_rate_pct` —
    # captured / (captured + missed) — reported 100.00 on one capture out of
    # ten offers. See `services/discount_offers` § Expiry is DERIVED, not read.
    live_status = offers_svc.effective_status_sql(today)

    # Captured — counted and summed only in the reporting currency.
    captured_count, captured_amount = (
        await db.execute(
            _scope(
                _in_reporting_currency(
                    select(
                        func.count(),
                        func.coalesce(func.sum(DiscountOffer.captured_amount), 0),
                    ).where(live_status == OFFER_STATUS_CAPTURED)
                )
            )
        )
    ).one()
    excluded_captured_count = (
        await db.execute(
            _scope(
                select(func.count()).where(
                    live_status == OFFER_STATUS_CAPTURED,
                    func.upper(DiscountOffer.currency) != reporting_currency,
                )
            )
        )
    ).scalar() or 0

    # Missed (declined + expired, incl. a lapsed `offered` row) — count + the
    # discount that *would* have been captured at each offer's best tier.
    missed_statuses = [OFFER_STATUS_DECLINED, OFFER_STATUS_EXPIRED]
    missed_rows = list(
        (
            await db.execute(
                _scope(
                    _in_reporting_currency(
                        select(DiscountOffer.base_amount, DiscountOffer.tiers).where(
                            live_status.in_(missed_statuses)
                        )
                    )
                )
            )
        ).all()
    )
    excluded_missed_count = (
        await db.execute(
            _scope(
                select(func.count()).where(
                    live_status.in_(missed_statuses),
                    func.upper(DiscountOffer.currency) != reporting_currency,
                )
            )
        )
    ).scalar() or 0
    missed_count = len(missed_rows)
    missed_amount = Decimal("0")
    for base_amount, tiers in missed_rows:
        best = None
        for t in tiers or []:
            pct = offers_svc.tier_percent(t)
            if best is None or pct > best:
                best = pct
        if best is not None:
            missed_amount += offers_svc.discount_savings(
                base_amount, {"days": 0, "percent": best}, currency=reporting_currency
            )

    # Open offers + projected savings (optimizer, unconstrained cash). `open`
    # is the effective status too, so a lapsed offer is not counted as still on
    # the table — it has already been counted as missed above, and counting it
    # in both places is what let the two buckets overlap.
    open_offers = list(
        (await db.execute(_scope(select(DiscountOffer).where(live_status == OFFER_STATUS_OFFERED))))
        .scalars()
        .all()
    )
    opportunities = []
    currency_proof = await OfferCurrencyProof.load(db, open_offers)
    invoice_facts = await OfferInvoiceFacts.load(db, open_offers, as_of=today)
    for offer in open_offers:
        opp = build_opportunity(
            offer, today=today, currency_proof=currency_proof, invoice_facts=invoice_facts
        )
        if opp is not None:
            opportunities.append(opp)
    result = optimize(
        opportunities,
        cash_budget=None,
        cost_of_capital_pct=_cost_of_capital(org),
        today=today,
        # `projected_savings` below is reported with `currency=reporting_currency`,
        # so it must only sum offers actually denominated in it.
        reporting_currency=reporting_currency,
    )

    # Captured / (captured + missed) — the DECIDED population. An org whose
    # offers are all still open has decided nothing, and reporting `0.00` for
    # that said "we captured none of the ones we could have" when the truth is
    # "none has come due yet" — the opposite fact, and the one that reads as a
    # failing programme. `None` + `insufficient_data`, exactly as the sibling
    # rollup `analytics.DiscountCaptureMetrics` reports the same situation
    # (`docs/decisions.md` §34).
    #
    # Note the denominator is the currency-FILTERED population: both counts
    # exclude offers denominated in another currency (`excluded_*_count` say
    # how many). A rate is a ratio of counts, not of money, so it does not need
    # them converted — but it is a rate over the offers this response describes,
    # not over every offer the tenant holds.
    total = (captured_count or 0) + missed_count
    capture_rate = (
        (Decimal(captured_count) / Decimal(total) * 100).quantize(Decimal("0.01"))
        if total
        else None
    )

    return DiscountDashboard(
        captured_count=captured_count or 0,
        captured_amount=Decimal(str(captured_amount or 0)),
        missed_count=missed_count,
        missed_amount=missed_amount,
        capture_rate_pct=capture_rate,
        insufficient_data=capture_rate is None,
        open_offer_count=len(open_offers),
        projected_savings=result.total_savings_selected,
        currency=reporting_currency,
        unconvertible_offer_count=result.unconvertible_count,
        excluded_captured_count=excluded_captured_count,
        excluded_missed_count=excluded_missed_count,
    )

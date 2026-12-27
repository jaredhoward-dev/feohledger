"""Guided-buying suggestion logic for the procurement catalogs vertical.

Keeps the catalogs router thin: given buyer criteria (category / vendor /
free-text) this module ranks the *preferred sources* a buyer should be steered
toward before raising a requisition — preferred vendors (vendors that own an
active, preferred catalog), vendors with an active contract on file, and the
matching active catalog items. Pure read logic, deterministic, no LLM, no
external calls.

Ranking (highest intent first):
  1. Preferred vendors — own an active catalog flagged ``is_preferred``. These
     are the org's curated, negotiated sources.
  2. In-contract vendors — have an ``active`` :class:`Contract`. Buying against
     an existing contract keeps spend on-agreement (and feeds spend-to-contract
     tracking).
  3. Matching catalog items — active items in active catalogs, preferred items
     ranked ahead of the rest, so the buyer sees a concrete line + price.

Everything is entity-scoped by the caller (it passes the already-scoped base
selects in via the model + entity_id), so a suggestion never leaks rows from a
sibling subsidiary.
"""

import logging
import math
import secrets
import uuid
from datetime import UTC, datetime, timedelta
from decimal import Decimal

from sqlalchemy import DateTime, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.models.contract import Contract, ContractStatus
from app.models.procurement import (
    Catalog,
    CatalogItem,
    CatalogType,
    PunchoutSession,
    PunchoutSessionStatus,
    RequisitionLineItem,
)
from app.models.vendor import Vendor
from app.models.workflow import AuditLog
from app.schemas.catalog import (
    GuidedBuyingItem,
    GuidedBuyingSuggestion,
    GuidedBuyingVendor,
)
from app.schemas.organization import looks_like_http_url
from app.services.audit_dispatch import AuditEvent, dispatch_audit_batch
from app.services.punchout_adapters import (
    PunchoutCart,
    PunchoutError,
    PunchoutSetupContext,
    UnknownPunchoutProviderError,
    get_punchout_adapter,
)
from app.services.punchout_return_check import generate_test_cookie
from app.tenant import apply_entity_scope
from app.utils.currency_code import iso_currency_or_none
from app.utils.minor_units import input_step
from app.utils.search import ilike_contains

logger = logging.getLogger(__name__)

# Cap each list so the suggestion stays a focused steer, not a full export.
_MAX_VENDORS = 25
_MAX_ITEMS = 50


async def build_guided_buying_suggestion(
    db: AsyncSession,
    *,
    entity_id: uuid.UUID | None,
    category: str | None = None,
    vendor_id: uuid.UUID | None = None,
    q: str | None = None,
) -> GuidedBuyingSuggestion:
    """Assemble the guided-buying steer for the given criteria.

    ``entity_id`` scopes every read to one subsidiary (or all, when ``None``).
    Filters are AND-combined and all optional — with no filters the result is
    the org's preferred / in-contract vendors plus a sample of catalog items.
    """
    preferred_vendors = await _preferred_vendors(db, entity_id, vendor_id, category)
    in_contract_vendors = await _in_contract_vendors(db, entity_id, vendor_id)
    items = await _matching_items(db, entity_id, category, vendor_id, q)
    return GuidedBuyingSuggestion(
        preferred_vendors=preferred_vendors,
        in_contract_vendors=in_contract_vendors,
        items=items,
    )


async def _preferred_vendors(
    db: AsyncSession,
    entity_id: uuid.UUID | None,
    vendor_id: uuid.UUID | None,
    category: str | None,
) -> list[GuidedBuyingVendor]:
    """Vendors that own an active, preferred catalog.

    Joins each preferred catalog to its vendor; an active contract (if any) is
    attached so the requisition can link it. When ``category`` is given, the
    catalog must carry at least one active item in that category to qualify (the
    preference is meaningful for what the buyer is actually after)."""
    base = apply_entity_scope(
        select(Catalog, Vendor.name)
        .join(Vendor, Vendor.id == Catalog.vendor_id)
        .where(
            Catalog.is_preferred.is_(True),
            Catalog.is_active.is_(True),
            Catalog.vendor_id.isnot(None),
        ),
        Catalog,
        entity_id,
    )
    if vendor_id is not None:
        base = base.where(Catalog.vendor_id == vendor_id)
    if category:
        base = base.where(
            Catalog.id.in_(
                select(CatalogItem.catalog_id).where(
                    CatalogItem.category == category,
                    CatalogItem.is_active.is_(True),
                )
            )
        )
    base = base.order_by(Vendor.name).limit(_MAX_VENDORS)
    rows = (await db.execute(base)).all()

    out: list[GuidedBuyingVendor] = []
    for catalog, vendor_name in rows:
        contract = await _active_contract_for_vendor(db, entity_id, catalog.vendor_id)
        reasons = ["preferred_catalog"]
        if contract is not None:
            reasons.append("active_contract")
        out.append(
            GuidedBuyingVendor(
                vendor_id=str(catalog.vendor_id),
                vendor_name=vendor_name,
                reasons=reasons,
                contract_id=str(contract.id) if contract else None,
                contract_number=contract.contract_number if contract else None,
                catalog_id=str(catalog.id),
                catalog_name=catalog.name,
            )
        )
    return out


async def _in_contract_vendors(
    db: AsyncSession,
    entity_id: uuid.UUID | None,
    vendor_id: uuid.UUID | None,
) -> list[GuidedBuyingVendor]:
    """Vendors with an active contract on file (one row per vendor — the most
    recently-started contract represents them)."""
    base = apply_entity_scope(
        select(Contract, Vendor.name)
        .join(Vendor, Vendor.id == Contract.vendor_id)
        .where(Contract.status == ContractStatus.active),
        Contract,
        entity_id,
    )
    if vendor_id is not None:
        base = base.where(Contract.vendor_id == vendor_id)
    base = base.order_by(Contract.start_date.desc().nullslast())
    rows = (await db.execute(base)).all()

    seen: set[uuid.UUID] = set()
    out: list[GuidedBuyingVendor] = []
    for contract, vendor_name in rows:
        if contract.vendor_id in seen:
            continue
        seen.add(contract.vendor_id)
        out.append(
            GuidedBuyingVendor(
                vendor_id=str(contract.vendor_id),
                vendor_name=vendor_name,
                reasons=["active_contract"],
                contract_id=str(contract.id),
                contract_number=contract.contract_number,
                catalog_id=None,
                catalog_name=None,
            )
        )
        if len(out) >= _MAX_VENDORS:
            break
    return out


async def _matching_items(
    db: AsyncSession,
    entity_id: uuid.UUID | None,
    category: str | None,
    vendor_id: uuid.UUID | None,
    q: str | None,
) -> list[GuidedBuyingItem]:
    """Active catalog items (in active catalogs) matching the criteria, with
    items from preferred catalogs ranked first."""
    base = apply_entity_scope(
        select(CatalogItem, Catalog.name, Catalog.is_preferred)
        .join(Catalog, Catalog.id == CatalogItem.catalog_id)
        .where(
            CatalogItem.is_active.is_(True),
            Catalog.is_active.is_(True),
        ),
        CatalogItem,
        entity_id,
    )
    if category:
        base = base.where(CatalogItem.category == category)
    if vendor_id is not None:
        base = base.where(or_(CatalogItem.vendor_id == vendor_id, Catalog.vendor_id == vendor_id))
    if q:
        term = q.strip()
        base = base.where(
            or_(
                ilike_contains(CatalogItem.name, term),
                ilike_contains(CatalogItem.sku, term),
                ilike_contains(CatalogItem.description, term),
            )
        )
    # Preferred catalogs first, then by item name for a stable order.
    base = base.order_by(Catalog.is_preferred.desc(), CatalogItem.name).limit(_MAX_ITEMS)
    rows = (await db.execute(base)).all()

    return [
        GuidedBuyingItem(
            catalog_item_id=str(item.id),
            catalog_id=str(item.catalog_id),
            catalog_name=catalog_name,
            sku=item.sku,
            name=item.name,
            unit_price=item.unit_price,
            currency=item.currency,
            uom=item.uom,
            vendor_id=str(item.vendor_id) if item.vendor_id else None,
            category=item.category,
            is_preferred=bool(is_preferred),
        )
        for item, catalog_name, is_preferred in rows
    ]


# ===========================================================================
# Punch-out session orchestration (live cXML/OCI round-trip)
# ---------------------------------------------------------------------------
# Adapter is selected from ``Organization.settings.punchout.provider`` (falls
# back to ``FEOH_PUNCHOUT_PROVIDER``, default ``mock``). These helpers are pure
# orchestration — they build/flush rows on the passed session but NEVER commit
# (the router owns the transaction + audit, mirroring the requisition flow).
# ===========================================================================


def resolve_punchout_adapter(org_settings: dict | None):
    """Select the punch-out adapter for the org (per-org → process default).

    A NAMED provider we have no adapter for is refused rather than resolved to
    ``mock`` (`decisions.md` §29) — see ``punchout_adapters.dispatcher``. The
    raise is re-coded as a :class:`PunchoutError` so both call sites keep the
    single PII-free error vocabulary they already handle: the start route 422s
    on it before any ``PunchoutSession`` row exists, and the public cart-return
    endpoint drops the cart the way it drops every other unusable one. The code
    is distinct from ``punchout_not_configured`` (which means the cXML adapter
    resolved but has no shared secret) so an operator can tell the two apart.
    """
    try:
        return get_punchout_adapter((org_settings or {}).get("punchout"))
    except UnknownPunchoutProviderError as exc:
        logger.warning("[punchout] provider %r has no registered adapter", exc.provider)
        raise PunchoutError("punchout_provider_not_configured") from None


def generate_buyer_cookie() -> str:
    """Opaque, unguessable correlation token the supplier echoes in the cart."""
    return f"poc_{secrets.token_urlsafe(32)}"


def build_return_url(*, tenant_slug: str, buyer_cookie: str) -> str:
    """The public cart-return endpoint the supplier POSTs the cart back to.

    Tenant + buyer cookie are encoded in the path/query so a returned cart
    self-identifies (the route is public-by-design — no JWT)."""
    base = settings.api_public_url.rstrip("/")
    return f"{base}/api/catalogs/punchout/return/{tenant_slug}?buyer_cookie={buyer_cookie}"


def start_punchout_session(
    db: AsyncSession,
    *,
    catalog: Catalog,
    tenant_slug: str,
    org_id: uuid.UUID,
    entity_id: uuid.UUID | None,
    user_id: uuid.UUID,
    org_settings: dict | None,
    test: bool = False,
) -> PunchoutSession:
    """Build a PunchOutSetupRequest via the adapter and persist a pending session.

    Pure orchestration: adds + flushes the :class:`PunchoutSession` row on ``db``
    (so it gets an id) but does NOT commit — the router commits with the audit
    row. Raises :class:`PunchoutError` (PII-free code) when the catalog is not a
    punch-out catalog, has no URL, or the adapter is not configured.

    ``test`` starts an administrator's test of the supplier's returns (decisions
    §991): the same setup, checks and secret-host binding, under a BuyerCookie
    that marks the session as one no buyer route will show or convert. A test
    may run on an inactive catalog, so a supplier can be checked before buyers
    are let in; a buyer's session may not (decisions §999).
    """
    if catalog.catalog_type != CatalogType.punchout:
        raise PunchoutError("catalog_not_punchout")
    if not catalog.is_active and not test:
        raise PunchoutError("catalog_inactive")
    # A row saved before the schema accepted only http(s) can still hold any
    # scheme; it is no usable URL, and the shared secret is never sent to it.
    if not catalog.punchout_url or not looks_like_http_url(catalog.punchout_url):
        raise PunchoutError("no_punchout_url")

    adapter = resolve_punchout_adapter(org_settings)
    buyer_cookie = generate_test_cookie(tenant_slug) if test else generate_buyer_cookie()
    ctx = PunchoutSetupContext(
        catalog_name=catalog.name,
        punchout_url=catalog.punchout_url,
        buyer_cookie=buyer_cookie,
        return_url=build_return_url(tenant_slug=tenant_slug, buyer_cookie=buyer_cookie),
        buyer_identity=((org_settings or {}).get("punchout") or {}).get("buyer_identity"),
    )
    # May raise PunchoutError (fail-closed real adapter) — surfaced by the route.
    start = adapter.build_setup_request(ctx)

    session = PunchoutSession(
        catalog_id=catalog.id,
        buyer_cookie=buyer_cookie,
        status=PunchoutSessionStatus.pending,
        requested_by_user_id=user_id,
        start_url=start.start_url,
        provider=adapter.provider_name,
        organization_id=org_id,
        entity_id=entity_id,
    )
    db.add(session)
    return session


def normalize_cart_currency(raw: str | None) -> str:
    """A supplier-supplied currency code in storable ISO-4217 shape.

    ``PunchoutSession.currency`` is ``String(3)`` and the cart's code is
    unbounded supplier input: anything but three ASCII letters would fail at
    commit, out of a PUBLIC handler that answers every rejection with a silent
    204. A missing code is refused too: no adapter defaults one, and a cart
    booked in a guessed currency would read as that currency on the
    requisition, its approval cap and the budget.

    Raises :class:`PunchoutError` ``invalid_cart_currency`` (a PII-free code),
    so the caller drops the cart as it drops any other unusable one.
    """
    code = iso_currency_or_none(raw)
    if code is None:
        raise PunchoutError("invalid_cart_currency")
    return code


#: Exclusive upper bounds a cart line is held to on convert:
#: ``RequisitionLineItem.quantity`` is ``Numeric(12, 4)``; ``unit_price``,
#: ``total`` and ``PunchoutSession.cart_total`` were ``Numeric(15, 2)``, and the
#: money bound keeps that size, inside the ``Money()`` columns' range.
_MAX_QUANTITY = Decimal("1E8")
_MAX_MONEY = Decimal("1E13")


_QTY_QUANT = Decimal("0.0001")


def check_cart_line(item) -> tuple[Decimal, Decimal]:
    """Refuse a supplier cart line a requisition line could not hold.

    The cart becomes ``RequisitionLineItem`` rows on convert without passing
    ``RequisitionLineItemBase``'s bounds, so they are held here, at the
    chokepoint every adapter's cart passes through: a negative price or
    quantity would net the requisition total down (a credit is a credit memo,
    not a requisition line), ``NaN`` / ``Infinity`` are not money, and an
    oversized figure would overflow a column out of the PUBLIC return handler
    or convert. Raises :class:`PunchoutError` ``invalid_cart_line`` (a PII-free
    code).

    Returns ``(quantity, unit_price)`` at the columns' own scale (4 dp, and
    the line's currency's money grid — ``minor_units.input_step``: two places,
    three for a three-decimal currency), for the caller to store: ``12.5000``
    is the same price as ``12.50``, and a KWD ``1.234`` keeps its fils
    (decisions §825)."""
    qty, price = item.quantity, item.unit_price
    if not (isinstance(qty, Decimal) and isinstance(price, Decimal)):
        raise PunchoutError("invalid_cart_line")
    if not (qty.is_finite() and price.is_finite()):
        raise PunchoutError("invalid_cart_line")
    if qty < 0 or price < 0 or qty >= _MAX_QUANTITY or price >= _MAX_MONEY:
        raise PunchoutError("invalid_cart_line")
    # Finer than the column, Postgres rounds it on the way in: the stored price
    # times quantity then disagrees with the line total computed here, and a
    # value just under a bound rounds up past it (the same `decimal_places`
    # the requisition schema enforces). Refused, never silently rounded. The
    # test compares VALUES, not the written exponent: `12.5000` or `1.00000`
    # fits the column exactly and a catalog that emits trailing zeros must
    # still punch out. `quantize` is safe here only because the range checks
    # above bound both values well inside the context's precision.
    # `copy_abs` turns a supplier's `-0` into `0` (both are >= 0 by now).
    fitted_qty = qty.quantize(_QTY_QUANT).copy_abs()
    fitted_price = price.quantize(input_step(item.currency)).copy_abs()
    if fitted_qty != qty or fitted_price != price:
        raise PunchoutError("invalid_cart_line")
    if item.line_total >= _MAX_MONEY:
        raise PunchoutError("invalid_cart_line")
    return fitted_qty, fitted_price


def check_returned_cart(cart: PunchoutCart) -> tuple[list[dict], Decimal, str]:
    """The ``(lines, total, currency)`` a returned cart would be stored as, or a
    :class:`PunchoutError` saying why it can't be. Writes nothing.

    The lines are normalized for the JSONB blob (money as string-``Decimal``)
    and the total is recomputed from them, never trusted from the wire.

    **Refuses a mixed-currency cart** (``mixed_cart_currency``):
    ``PunchoutCart.total`` sums every line's face value, and money in two
    currencies is not summable. **Refuses a line, or an empty cart, with no
    currency** (``invalid_cart_currency``, via :func:`normalize_cart_currency`):
    no adapter defaults one. Both checks live here, at the one chokepoint every
    adapter's cart passes through, rather than in each parser.
    """
    for it in cart.items:
        # Stored at the columns' scale, so the blob reads as the requisition
        # line will (`12.50`, not the supplier's `12.5000`).
        it.quantity, it.unit_price = check_cart_line(it)
    line_currencies = {normalize_cart_currency(it.currency) for it in cart.items}
    if len(line_currencies) > 1:
        raise PunchoutError("mixed_cart_currency")
    # An empty cart keeps the cart-level label; otherwise the lines are the
    # authority (the header is a supplier-set field the lines may contradict).
    currency = next(iter(line_currencies), None) or normalize_cart_currency(cart.currency)

    items: list[dict] = []
    for it in cart.items:
        items.append(
            {
                "description": it.description,
                "sku": it.sku,
                # Money as string-Decimal in the JSON blob (never float).
                "quantity": str(it.quantity),
                "unit_price": str(it.unit_price),
                "uom": it.uom,
                "currency": currency,
            }
        )
    total = cart.total  # exact Decimal, recomputed from the lines
    if total >= _MAX_MONEY:
        raise PunchoutError("invalid_cart_line")
    return items, total, currency


def apply_returned_cart(session: PunchoutSession, cart: PunchoutCart) -> Decimal:
    """Store a returned supplier cart on a pending session and flip it
    ``pending → returned``. Returns the total. Raises what
    :func:`check_returned_cart` refuses, leaving the session as it was."""
    items, total, currency = check_returned_cart(cart)
    session.cart_items = items
    session.cart_total = total
    session.currency = currency
    session.status = PunchoutSessionStatus.returned
    session.returned_at = datetime.now(UTC)
    return total


#: The audit action a refused cart is recorded under (``details.reason`` is the
#: PII-free code). The return endpoint answers the supplier the same silent 204
#: either way, so this row is the only place the refusal exists.
CART_REFUSED_ACTION = "punchout.cart_refused"


async def last_cart_refusal(db: AsyncSession, session: PunchoutSession) -> str | None:
    """The code the last returned cart was refused with, while the session is
    still waiting for one; ``None`` once a cart is accepted or if none was
    refused. Read from the append-only trail, which every refusal is written to.
    """
    if session.status != PunchoutSessionStatus.pending:
        return None
    return (
        await db.execute(
            select(AuditLog.details["reason"].astext)
            .where(
                AuditLog.action == CART_REFUSED_ACTION,
                AuditLog.entity_id == session.id,
            )
            .order_by(AuditLog.created_at.desc())
            .limit(1)
        )
    ).scalar_one_or_none()


#: How long a session waits for its cart before the buyer is told what to check.
#: The one threshold: the browser is told the answer, never this figure.
CART_OVERDUE_AFTER = timedelta(minutes=3)


def cart_overdue_in_seconds(
    session: PunchoutSession, *, refusal_code: str | None, now: datetime
) -> int | None:
    """Whole seconds until the session has waited too long for its cart: ``0``
    once it has, ``None`` when it is not waiting on one (a cart was accepted or
    its last one refused, or the session expired or was cancelled).

    A return that is not verified writes nothing to the session (decisions
    §913), so its age is the only honest signal. Rounded up, so a caller that
    waits this long and asks again is past the threshold.
    """
    if session.status != PunchoutSessionStatus.pending or refusal_code:
        return None
    left = (session.created_at + CART_OVERDUE_AFTER - now).total_seconds()
    return max(0, math.ceil(left))


async def session_cart_wait(
    db: AsyncSession, session: PunchoutSession, *, refusal_code: str | None
) -> int | None:
    """:func:`cart_overdue_in_seconds` by the database's clock, the one that
    stamped ``created_at``, so no other clock enters the comparison (decisions
    §916)."""
    now = (await db.execute(select(func.clock_timestamp()))).scalar_one()
    return cart_overdue_in_seconds(session, refusal_code=refusal_code, now=now)


#: The two statuses a buyer can still act on: the panel lists them (decisions
#: §939) and a discard closes them (§970). Everything else is closed for good.
OPEN_SESSION_STATUSES = (PunchoutSessionStatus.pending, PunchoutSessionStatus.returned)

#: The audit actions that close a session nobody converted (decisions §970).
SESSION_CANCELLED_ACTION = "punchout.session_cancelled"
SESSION_EXPIRED_ACTION = "punchout.session_expired"


class SessionNotOpen(Exception):
    """A discard asked of a session that is already ``converted`` or ``expired``."""


def discard_session(session: PunchoutSession) -> PunchoutSessionStatus | None:
    """Close an open session its buyer no longer wants (decisions §970).

    ``pending`` / ``returned`` become ``cancelled`` and the status it left is
    returned, for the audit row. A session already ``cancelled`` returns
    ``None``: the caller writes nothing and answers as if it had just closed
    it. ``converted`` / ``expired`` raise :class:`SessionNotOpen`. The cart of
    a returned session stays on the row as the record of what was discarded;
    nothing reads the cart of a session that is not ``returned``.

    The caller holds the row lock (the return route and convert take the same
    one), so a cart cannot land on, or a requisition come from, a session this
    has closed.
    """
    was = PunchoutSessionStatus(session.status)
    if was == PunchoutSessionStatus.cancelled:
        return None
    if was not in OPEN_SESSION_STATUSES:
        raise SessionNotOpen(str(was))
    session.status = PunchoutSessionStatus.cancelled
    return was


def _db_clock():
    # Typed, so subtracting a ``timedelta`` binds an interval.
    return func.clock_timestamp(type_=DateTime(timezone=True))


async def expire_abandoned_sessions(
    db: AsyncSession, *, older_than: timedelta, batch_size: int
) -> int:
    """Move every ``pending`` session started more than ``older_than`` ago to
    ``expired``, each with its audit row (decisions §970). Returns how many.

    Only ``pending``: a ``returned`` session holds a cart the buyer has not
    decided on, and it is theirs to convert or discard. Age is read from
    ``created_at`` against the database's own clock (the one that stamped it,
    decisions §916). In batches, each its own transaction, rows another
    transaction holds (a cart landing, a discard) skipped: the next tick reads
    them again. An expired row leaves the candidate set, so the loop ends.
    """
    expired = 0
    while True:
        batch = (
            (
                await db.execute(
                    select(PunchoutSession)
                    .where(
                        PunchoutSession.status == PunchoutSessionStatus.pending,
                        PunchoutSession.created_at < _db_clock() - older_than,
                    )
                    .order_by(PunchoutSession.created_at, PunchoutSession.id)
                    .limit(batch_size)
                    .with_for_update(of=PunchoutSession, skip_locked=True)
                )
            )
            .scalars()
            .all()
        )
        if not batch:
            await db.rollback()
            return expired
        events = []
        for session in batch:
            session.status = PunchoutSessionStatus.expired
            events.append(
                AuditEvent(
                    correlation_id=uuid.uuid4(),
                    actor_id=None,  # the system; the buyer did nothing
                    action=SESSION_EXPIRED_ACTION,
                    entity_type="punchout_session",
                    entity_id=session.id,
                    details={
                        "catalog_id": str(session.catalog_id),
                        "provider": session.provider,
                        "started_at": session.created_at.isoformat(),
                        "expired_after_hours": int(older_than.total_seconds() // 3600),
                    },
                )
            )
        # The statuses are written before the rows are sent, so a write that
        # fails sends nothing. A tenant database holds one organization, so
        # the batch has one (decisions §1009).
        await db.flush()
        await dispatch_audit_batch(db, organization_id=batch[0].organization_id, events=events)
        await db.commit()
        expired += len(batch)
        if len(batch) < batch_size:
            return expired


def build_requisition_lines_from_cart(session: PunchoutSession) -> list[RequisitionLineItem]:
    """Build ``RequisitionLineItem`` rows from a returned session's cart blob.

    Money stays exact ``Decimal`` (parsed from the string-Decimal JSON values);
    each line's ``total`` is stamped ``quantity * unit_price`` on the session's
    currency grid so the requisition header total can never drift from its
    lines.
    """
    from app.services.requisition_service import line_total

    lines: list[RequisitionLineItem] = []
    for idx, raw in enumerate(session.cart_items or [], start=1):
        qty = _opt_decimal(raw.get("quantity"))
        unit_price = _opt_decimal(raw.get("unit_price"))
        lines.append(
            RequisitionLineItem(
                line_number=idx,
                item_code=raw.get("sku"),
                description=raw.get("description"),
                quantity=qty,
                unit_price=unit_price,
                total=line_total(qty, unit_price, session.currency),
                uom=raw.get("uom"),
            )
        )
    return lines


def _opt_decimal(raw) -> Decimal | None:
    if raw is None or raw == "":
        return None
    try:
        return Decimal(str(raw))
    except (ArithmeticError, ValueError):
        return None


async def _active_contract_for_vendor(
    db: AsyncSession,
    entity_id: uuid.UUID | None,
    vendor_id: uuid.UUID | None,
) -> Contract | None:
    if vendor_id is None:
        return None
    query = apply_entity_scope(
        select(Contract).where(
            Contract.vendor_id == vendor_id,
            Contract.status == ContractStatus.active,
        ),
        Contract,
        entity_id,
    ).order_by(Contract.start_date.desc().nullslast())
    return (await db.execute(query)).scalars().first()

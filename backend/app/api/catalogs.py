"""Procurement / Requisitions — catalogs + guided-buying router.

Catalog management (supplier catalogs + punch-out) and guided buying (steer
buyers to preferred vendors / contracts / catalog lines). The data model
(``app/models/procurement.py`` — ``Catalog`` / ``CatalogItem`` / ``CatalogType``)
and migration ``0041_procurement`` are shipped; this router implements the
vertical on top of them.

RBAC: catalogs are configuration-like (mirrors vendors). Read =
admin/ap_manager/ap_clerk/cfo; mutate = admin/ap_manager. Guided-buying
suggestions: read = admin/ap_manager/ap_clerk/cfo. Every mutation writes a
``dispatch_audit`` row; money is ``Decimal`` end to end — the response schemas
carry ``MoneyAmount`` / ``OptionalMoneyAmount``, which take the single ``float``
hop at JSON-write time.

Punch-out (live cXML/OCI round-trips) is implemented: a ``punchout`` catalog
starts a :class:`~app.models.procurement.PunchoutSession` via a pluggable
adapter (mock default), the supplier returns the cart to a public secret-gated
endpoint, and the buyer converts the returned cart into a requisition. See
``backend/docs/procurement-catalogs.md``.
"""

import logging
import uuid
from decimal import Decimal
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response, status
from sqlalchemy import ColumnElement, delete, exists, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.api.deps import (
    ROLE_ADMIN,
    ROLE_AP_CLERK,
    ROLE_AP_MANAGER,
    ROLE_CFO,
    get_org_id,
    require_roles,
)
from app.api.openapi_refusals import refusal_responses
from app.api.pagination import PaginationParams, pagination_params
from app.api.refusals import (
    PUNCHOUT_CART_NOT_RETURNED,
    PUNCHOUT_TEST_COOKIE_MISMATCH,
    PUNCHOUT_TEST_NOT_SIGNED,
    PUNCHOUT_TEST_SECRET_NOT_SET,
    PUNCHOUT_TEST_TOO_LARGE,
    PUNCHOUT_TEST_WRONG_SIGNATURE,
    catalog_has_punchout_sessions_detail,
    catalog_item_in_use_detail,
    catalog_items_in_use_detail,
    punchout_cart_refusal_detail,
    punchout_session_not_open_detail,
    punchout_start_refusal_detail,
    punchout_test_problem_detail,
    refuse_places_after_edit,
)
from app.config import settings
from app.database import get_control_db
from app.models.organization import Organization
from app.models.procurement import (
    Catalog,
    CatalogItem,
    CatalogType,
    GRLineItem,
    POLineItem,
    PunchoutSession,
    PunchoutSessionStatus,
    PurchaseRequisition,
    RequisitionLineItem,
    RequisitionStatus,
)
from app.models.user import User
from app.models.vendor import Vendor
from app.schemas.catalog import (
    CatalogCreate,
    CatalogItemCreate,
    CatalogItemResponse,
    CatalogItemUpdate,
    CatalogListResponse,
    CatalogResponse,
    CatalogUpdate,
    GuidedBuyingSuggestion,
    PunchoutConvertResponse,
    PunchoutSessionResponse,
    PunchoutSessionSummary,
    PunchoutStartResponse,
    PunchoutTestResponse,
)
from app.services.audit_dispatch import dispatch_audit
from app.services.catalog_service import (
    CART_REFUSED_ACTION,
    OPEN_SESSION_STATUSES,
    SESSION_CANCELLED_ACTION,
    SessionNotOpen,
    apply_returned_cart,
    build_guided_buying_suggestion,
    build_requisition_lines_from_cart,
    check_returned_cart,
    discard_session,
    last_cart_refusal,
    resolve_punchout_adapter,
    session_cart_wait,
    start_punchout_session,
)
from app.services.gl_chart import resolve_gl_account_id
from app.services.provider_credentials import normalize_host, settings_with_adapter_secrets
from app.services.punchout_adapters import PunchoutCart, PunchoutError
from app.services.punchout_return_check import (
    TEST_RETURNED_ACTION,
    TEST_STARTED_ACTION,
    is_test_clause,
    is_test_session,
    last_test_return,
    note_dropped_return,
    record_test_return,
)
from app.services.requisition_service import next_requisition_number, recompute_total
from app.services.vendor_matching import get_vendor_in_scope
from app.services.webhook_security import extract_signature_header, verify_hmac_sha256
from app.tenant import (
    apply_entity_scope,
    get_entity_id,
    get_tenant_db,
    get_write_entity_id,
)
from app.utils.body_limits import read_body_capped
from app.utils.search import ilike_contains

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/catalogs", tags=["catalogs"])

# Public-by-design supplier cart-return endpoint (no JWT — gated by the shared
# secret HMAC + the BuyerCookie). Mounted separately in app/main.py, same as the
# PEPPOL inbound + email-intake public routers.
public_router = APIRouter(prefix="/catalogs", tags=["catalogs"])

# Fields a PATCH on a catalog may touch.
_CATALOG_UPDATABLE_FIELDS = (
    "name",
    "catalog_type",
    "punchout_url",
    "is_active",
    "is_preferred",
    "description",
)
# Plain scalar fields a PATCH on a catalog item may touch (FK fields handled
# explicitly because they need UUID coercion + existence checks).
_ITEM_UPDATABLE_FIELDS = (
    "sku",
    "name",
    "description",
    "unit_price",
    "currency",
    "uom",
    "category",
    "is_active",
)


# ---------------------------------------------------------------------------
# Serialization
# ---------------------------------------------------------------------------


def _item_to_response(i: CatalogItem) -> CatalogItemResponse:
    return CatalogItemResponse(
        id=str(i.id),
        catalog_id=str(i.catalog_id),
        sku=i.sku,
        name=i.name,
        description=i.description,
        unit_price=i.unit_price,
        currency=i.currency,
        uom=i.uom,
        vendor_id=str(i.vendor_id) if i.vendor_id else None,
        gl_account_id=str(i.gl_account_id) if i.gl_account_id else None,
        category=i.category,
        is_active=i.is_active,
        created_at=i.created_at.isoformat() if i.created_at else "",
        updated_at=i.updated_at.isoformat() if i.updated_at else "",
    )


async def _vendor_names(db: AsyncSession, vendor_ids: list[uuid.UUID]) -> dict[uuid.UUID, str]:
    """Supplier names for a page of catalogs, in ONE query.

    A per-row lookup is index-only and cheap on the database, which is exactly
    why it would never surface as a slow query — the cost is a network round
    trip per row, and only asking once removes it (the same reasoning as the
    invoice tallies on ``GET /api/vendors``). Callers pass the ids they already
    have; an empty list issues no query at all.
    """
    unique = {vid for vid in vendor_ids if vid}
    if not unique:
        return {}
    rows = (await db.execute(select(Vendor.id, Vendor.name).where(Vendor.id.in_(unique)))).all()
    return {vid: name for vid, name in rows}


async def _vendor_name(db: AsyncSession, vendor_id: uuid.UUID | None) -> str | None:
    """The single-catalog form of :func:`_vendor_names`."""
    if not vendor_id:
        return None
    return (await _vendor_names(db, [vendor_id])).get(vendor_id)


def _to_response(
    c: Catalog, *, with_items: bool = False, vendor_name: str | None = None
) -> CatalogResponse:
    items = sorted(c.items, key=lambda x: x.name or "") if with_items else []
    return CatalogResponse(
        id=str(c.id),
        name=c.name,
        catalog_type=str(c.catalog_type),
        vendor_id=str(c.vendor_id) if c.vendor_id else None,
        vendor_name=vendor_name,
        punchout_url=c.punchout_url,
        is_active=c.is_active,
        is_preferred=c.is_preferred,
        description=c.description,
        item_count=len(c.items),
        items=[_item_to_response(i) for i in items],
        created_at=c.created_at.isoformat() if c.created_at else "",
        updated_at=c.updated_at.isoformat() if c.updated_at else "",
    )


async def _get_catalog_or_404(
    db: AsyncSession,
    catalog_id: uuid.UUID,
    entity_id: uuid.UUID | None,
    *,
    lock: Literal["keep", "delete"] | None = None,
) -> Catalog:
    """Resolve one catalog within the caller's selected entity, or 404.

    The three by-id lookups here (catalog, item, punch-out session) all go
    through ``apply_entity_scope`` so the `X-Entity-ID` selector the list
    honours also gates the row a subsidiary-scoped caller can read, edit,
    delete or shop from. An out-of-scope id is the SAME 404 as a missing one
    (the ``api/purchase_orders._get_scoped_po`` shape), so the route can't
    enumerate a sibling's catalogs; the consolidated view (``entity_id is
    None``) reaches every row.

    ``lock="delete"`` holds the row against everyone; ``"keep"`` is for a caller
    about to add a row that names the catalog. It is the lock that row's foreign
    key takes anyway, taken early: a delete that got there first is this 404
    and not a failed insert, and an edit is not held up (decisions §999).
    """
    stmt = apply_entity_scope(
        select(Catalog).where(Catalog.id == catalog_id).options(selectinload(Catalog.items)),
        Catalog,
        entity_id,
    )
    if lock is not None:
        keep = lock == "keep"
        stmt = stmt.with_for_update(of=Catalog, read=keep, key_share=keep)
    catalog = (await db.execute(stmt)).scalar_one_or_none()
    if not catalog:
        raise HTTPException(status_code=404, detail="Catalog not found")
    return catalog


async def _get_item_or_404(
    db: AsyncSession, item_id: uuid.UUID, entity_id: uuid.UUID | None
) -> CatalogItem:
    """One catalog item, entity-scoped like ``_get_catalog_or_404`` (an item is
    stamped with its catalog's entity on create)."""
    item = (
        await db.execute(
            apply_entity_scope(
                select(CatalogItem).where(CatalogItem.id == item_id), CatalogItem, entity_id
            )
        )
    ).scalar_one_or_none()
    if not item:
        raise HTTPException(status_code=404, detail="Catalog item not found")
    return item


async def _items_in_use(db: AsyncSession, which: ColumnElement[bool]) -> bool:
    """Lock the matching items, then say whether a requisition, purchase-order or
    goods-receipt line names one. Locked first, so a line being added is either
    seen here or finds the item gone."""
    ids = (
        (
            await db.execute(
                select(CatalogItem.id).where(which).order_by(CatalogItem.id).with_for_update()
            )
        )
        .scalars()
        .all()
    )
    if not ids:
        return False
    used = or_(
        *(
            exists().where(line.catalog_item_id.in_(ids))
            for line in (RequisitionLineItem, POLineItem, GRLineItem)
        )
    )
    return bool((await db.execute(select(used))).scalar())


async def _resolve_vendor_id(
    db: AsyncSession,
    raw: str | None,
    org_id: uuid.UUID,
    entity_id: uuid.UUID | None,
    *,
    current: uuid.UUID | None = None,
) -> uuid.UUID | None:
    """Coerce + validate an optional vendor_id. ``None`` clears it.

    Validated against ``entity_id`` — the entity the catalog / item belongs to
    (or will, on create) — ∪ unstamped vendors, the
    ``api/intake.py::_resolve_vendor_id`` rule: a catalog item's vendor rides
    through punch-out conversion onto a requisition and from there onto a PO,
    so an org-only check let subsidiary A's catalog point at B's supplier
    record. An out-of-entity id is the same opaque 404 as an unknown one.

    ``entity_id`` is the row's own stamp, so a catalog / item with no entity
    may name only an unstamped vendor (``row_entity=True``, decisions §801):
    its vendor rides onto a requisition in any entity. ``current`` (PATCH) is
    the stored vendor: re-sending it unchanged is not re-judged (§651).
    """
    if not raw:
        return None
    try:
        vendor_uuid = uuid.UUID(raw)
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid vendor_id")
    if current is not None and vendor_uuid == current:
        return current
    await get_vendor_in_scope(db, vendor_uuid, org_id=org_id, entity_id=entity_id, row_entity=True)
    return vendor_uuid


# ---------------------------------------------------------------------------
# Catalogs — list + create
# ---------------------------------------------------------------------------


@router.get("", response_model=CatalogListResponse)
async def list_catalogs(
    db: AsyncSession = Depends(get_tenant_db),
    user: User = Depends(require_roles(ROLE_ADMIN, ROLE_AP_MANAGER, ROLE_AP_CLERK, ROLE_CFO)),
    catalog_type: CatalogType | None = Query(None),
    is_active: bool | None = Query(None),
    is_preferred: bool | None = Query(None),
    search: str | None = Query(None),
    pagination: PaginationParams = Depends(pagination_params),
    entity_id: uuid.UUID | None = Depends(get_entity_id),
):
    base = apply_entity_scope(select(Catalog), Catalog, entity_id)
    if catalog_type is not None:
        base = base.where(Catalog.catalog_type == catalog_type)
    if is_active is not None:
        base = base.where(Catalog.is_active.is_(is_active))
    if is_preferred is not None:
        base = base.where(Catalog.is_preferred.is_(is_preferred))
    if search:
        base = base.where(ilike_contains(Catalog.name, search.strip()))

    total = int((await db.execute(select(func.count()).select_from(base.subquery()))).scalar() or 0)
    paged = (
        base.options(selectinload(Catalog.items))
        .order_by(Catalog.is_preferred.desc(), Catalog.name)
        .offset(pagination.offset)
        .limit(pagination.limit)
    )
    rows = (await db.execute(paged)).scalars().all()
    names = await _vendor_names(db, [c.vendor_id for c in rows])
    return CatalogListResponse(
        items=[_to_response(c, vendor_name=names.get(c.vendor_id)) for c in rows],
        total=total,
        page=pagination.page,
        page_size=pagination.page_size,
    )


@router.post(
    "",
    response_model=CatalogResponse,
    status_code=status.HTTP_201_CREATED,
    responses=refusal_responses({400: "`vendor_id` is not a valid id.", 404: "No such vendor."}),
)
async def create_catalog(
    body: CatalogCreate,
    db: AsyncSession = Depends(get_tenant_db),
    user: User = Depends(require_roles(ROLE_ADMIN, ROLE_AP_MANAGER)),
    org_id: uuid.UUID = Depends(get_org_id),
    entity_id: uuid.UUID = Depends(get_write_entity_id),
):
    vendor_uuid = await _resolve_vendor_id(db, body.vendor_id, org_id, entity_id)

    catalog = Catalog(
        name=body.name,
        catalog_type=body.catalog_type,
        vendor_id=vendor_uuid,
        punchout_url=body.punchout_url,
        is_active=body.is_active,
        is_preferred=body.is_preferred,
        description=body.description,
        organization_id=org_id,
        entity_id=entity_id,
    )
    db.add(catalog)
    await db.flush()
    await dispatch_audit(
        db,
        correlation_id=uuid.uuid4(),
        organization_id=org_id,
        actor_id=user.id,
        action="catalog.created",
        entity_type="catalog",
        entity_id=catalog.id,
        details={
            "name": catalog.name,
            "catalog_type": str(catalog.catalog_type),
            "is_preferred": catalog.is_preferred,
            "punchout_url_host": normalize_host(catalog.punchout_url or ""),
        },
    )
    await db.commit()
    fresh = await _get_catalog_or_404(db, catalog.id, entity_id)
    return _to_response(fresh, with_items=True, vendor_name=await _vendor_name(db, fresh.vendor_id))


# ---------------------------------------------------------------------------
# Guided buying — literal segment declared BEFORE /{catalog_id} so it isn't
# captured as a UUID path param.
# ---------------------------------------------------------------------------


@router.get("/guided-buying", response_model=GuidedBuyingSuggestion)
async def guided_buying(
    db: AsyncSession = Depends(get_tenant_db),
    user: User = Depends(require_roles(ROLE_ADMIN, ROLE_AP_MANAGER, ROLE_AP_CLERK, ROLE_CFO)),
    category: str | None = Query(None),
    vendor_id: uuid.UUID | None = Query(None),
    q: str | None = Query(None),
    entity_id: uuid.UUID | None = Depends(get_entity_id),
):
    """Steer a buyer toward preferred sources for the given criteria.

    Returns preferred vendors (own an active, preferred catalog), in-contract
    vendors (have an active contract), and matching active catalog items
    (preferred catalogs ranked first). Read-only and deterministic — no LLM."""
    return await build_guided_buying_suggestion(
        db,
        entity_id=entity_id,
        category=category,
        vendor_id=vendor_id,
        q=q,
    )


# ---------------------------------------------------------------------------
# Punch-out — live cXML/OCI round-trip. Literal `punchout` segments declared
# BEFORE /{catalog_id} so they aren't captured as a UUID path param.
# ---------------------------------------------------------------------------


def _punchout_session_to_response(
    s: PunchoutSession, *, reader_id: uuid.UUID, refusal_code: str | None, overdue_in: int | None
) -> PunchoutSessionResponse:
    # The BuyerCookie ties a cart to this session, and the start URL carries it:
    # the buyer who started it needs both, nobody else needs either (§991).
    own = s.requested_by_user_id == reader_id
    items: list[dict] = []
    for raw in s.cart_items or []:
        raw_price = raw.get("unit_price")
        items.append(
            {
                "description": raw.get("description") or "",
                "sku": raw.get("sku"),
                # The JSON blob carries string-Decimal. Quantity is a count;
                # unit_price is money and is rebuilt exactly.
                "quantity": float(raw["quantity"]) if raw.get("quantity") else None,
                "unit_price": Decimal(str(raw_price)) if raw_price else None,
                "uom": raw.get("uom"),
                "currency": raw.get("currency") or s.currency,
            }
        )
    return PunchoutSessionResponse(
        id=str(s.id),
        catalog_id=str(s.catalog_id),
        buyer_cookie=s.buyer_cookie if own else None,
        status=str(s.status),
        requested_by_user_id=str(s.requested_by_user_id),
        start_url=s.start_url if own else None,
        provider=s.provider,
        cart_items=items,
        cart_total=s.cart_total,
        currency=s.currency,
        cart_refusal=punchout_cart_refusal_detail(refusal_code) if refusal_code else None,
        cart_overdue=overdue_in == 0,
        cart_overdue_in_seconds=overdue_in or None,
        returned_at=s.returned_at.isoformat() if s.returned_at else None,
        converted_requisition_id=(
            str(s.converted_requisition_id) if s.converted_requisition_id else None
        ),
        created_at=s.created_at.isoformat() if s.created_at else "",
        updated_at=s.updated_at.isoformat() if s.updated_at else "",
    )


async def _get_punchout_session_or_404(
    db: AsyncSession,
    session_id: uuid.UUID,
    entity_id: uuid.UUID | None,
    *,
    for_update: bool = False,
) -> PunchoutSession:
    """One buyer's punch-out session, entity-scoped like ``_get_catalog_or_404``.

    An administrator's test (decisions §991) is not one: every by-id route (read,
    convert, discard) answers the 404 of a session that does not exist."""
    stmt = apply_entity_scope(
        select(PunchoutSession)
        .where(PunchoutSession.id == session_id, ~is_test_clause())
        .execution_options(populate_existing=True),
        PunchoutSession,
        entity_id,
    )
    if for_update:
        # Lock for the state-changing convert path so two concurrent requests
        # can't both read converted_requisition_id IS NULL and each create a
        # requisition (mirrors the requisition→PO convert lock).
        stmt = stmt.with_for_update(of=PunchoutSession)
    session = (await db.execute(stmt)).scalar_one_or_none()
    if not session:
        raise HTTPException(status_code=404, detail="Punch-out session not found")
    return session


async def _start_session(
    db: AsyncSession,
    ctrl_db: AsyncSession,
    *,
    catalog_id: uuid.UUID,
    org_id: uuid.UUID,
    user_id: uuid.UUID,
    entity_id: uuid.UUID | None,
    write_entity_id: uuid.UUID,
    test: bool = False,
) -> PunchoutSession:
    """Start and commit a session: a buyer's, or an administrator's ``test``
    (decisions §991), refused for the same reasons but for an inactive catalog."""
    catalog = await _get_catalog_or_404(db, catalog_id, entity_id, lock="keep")

    # The org's punchout settings select the adapter. Tenant slug for the return
    # URL comes from the resolved org (never a client header).
    org = (
        await ctrl_db.execute(select(Organization).where(Organization.id == org_id))
    ).scalar_one_or_none()
    if org is None:
        raise HTTPException(status_code=404, detail="Organization not found")

    try:
        session = start_punchout_session(
            db,
            catalog=catalog,
            tenant_slug=org.slug,
            org_id=org_id,
            entity_id=write_entity_id,
            user_id=user_id,
            # The cXML shared secret is sealed (decisions §659); the setup
            # request is the one place it is sent.
            org_settings=await settings_with_adapter_secrets(org, "punchout", db=ctrl_db),
            test=test,
        )
    except PunchoutError as exc:
        # A coded refusal from the PII-free code (catalog_not_punchout / catalog_inactive /
        # no_punchout_url / punchout_not_configured / the secret's host binding,
        # decisions §895); never a secret, host or URL.
        raise HTTPException(status_code=422, detail=punchout_start_refusal_detail(exc.code))
    await db.flush()

    await dispatch_audit(
        db,
        correlation_id=uuid.uuid4(),
        organization_id=org_id,
        actor_id=user_id,
        action=TEST_STARTED_ACTION if test else "punchout.session_started",
        entity_type="punchout_session",
        entity_id=session.id,
        details={"catalog_id": str(catalog.id), "provider": session.provider},
    )
    await db.commit()
    return session


@router.post(
    "/{catalog_id}/punchout/start",
    response_model=PunchoutStartResponse,
    responses=refusal_responses({404: "No such catalog, or no such organization."}),
)
async def start_punchout(
    catalog_id: uuid.UUID,
    db: AsyncSession = Depends(get_tenant_db),
    user: User = Depends(require_roles(ROLE_ADMIN, ROLE_AP_MANAGER, ROLE_AP_CLERK)),
    ctrl_db: AsyncSession = Depends(get_control_db),
    org_id: uuid.UUID = Depends(get_org_id),
    write_entity_id: uuid.UUID = Depends(get_write_entity_id),
    entity_id: uuid.UUID | None = Depends(get_entity_id),
):
    """Start a punch-out session against a ``punchout`` catalog.

    Builds a PunchOutSetupRequest via the org's configured adapter, persists a
    ``pending`` :class:`PunchoutSession` keyed by a fresh BuyerCookie, and returns
    the supplier start-page URL the buyer's browser visits. A non-punch-out
    catalog (or an inactive one, one with no URL, or an unconfigured real
    adapter) is a 422 with a PII-free code. Buyers (admin/ap_manager/ap_clerk)
    may start — punch-out is shopping, not config."""
    session = await _start_session(
        db,
        ctrl_db,
        catalog_id=catalog_id,
        org_id=org_id,
        user_id=user.id,
        entity_id=entity_id,
        write_entity_id=write_entity_id,
    )
    fresh = await _get_punchout_session_or_404(db, session.id, entity_id)
    return PunchoutStartResponse(
        session_id=str(fresh.id),
        buyer_cookie=fresh.buyer_cookie,
        start_url=fresh.start_url or "",
        status=str(fresh.status),
        provider=fresh.provider or "",
    )


async def _punchout_test_response(
    db: AsyncSession, s: PunchoutSession, *, reader_id: uuid.UUID
) -> PunchoutTestResponse:
    result = last_test_return(s)
    waiting = s.status == PunchoutSessionStatus.pending
    wait = None
    if result is None:
        wait = await session_cart_wait(db, s, refusal_code=None)
    return PunchoutTestResponse(
        id=str(s.id),
        catalog_id=str(s.catalog_id),
        status=str(s.status),
        start_url=s.start_url if waiting and s.requested_by_user_id == reader_id else None,
        started_at=s.created_at.isoformat(),
        outcome=result.outcome if result else None,
        outcome_at=result.at if result else None,
        problem=(
            punchout_test_problem_detail(result.problem) if result and result.problem else None
        ),
        overdue=wait == 0,
    )


@router.post(
    "/{catalog_id}/punchout/test",
    response_model=PunchoutTestResponse,
    responses=refusal_responses({404: "No such catalog, or no such organization."}),
)
async def start_punchout_test(
    catalog_id: uuid.UUID,
    db: AsyncSession = Depends(get_tenant_db),
    user: User = Depends(require_roles(ROLE_ADMIN)),
    ctrl_db: AsyncSession = Depends(get_control_db),
    org_id: uuid.UUID = Depends(get_org_id),
    write_entity_id: uuid.UUID = Depends(get_write_entity_id),
    entity_id: uuid.UUID | None = Depends(get_entity_id),
):
    """Start a test of whether a supplier's punch-out returns arrive signed
    (decisions §991). Admin only.

    The administrator checks out on the supplier's site as a buyer would, then
    reads the result. A test is refused for the reasons a buyer's start is, and
    is never a buyer's session: no list shows it and it cannot be converted."""
    session = await _start_session(
        db,
        ctrl_db,
        catalog_id=catalog_id,
        org_id=org_id,
        user_id=user.id,
        entity_id=entity_id,
        write_entity_id=write_entity_id,
        test=True,
    )
    await db.refresh(session)
    return await _punchout_test_response(db, session, reader_id=user.id)


@router.get(
    "/{catalog_id}/punchout/test",
    response_model=PunchoutTestResponse | None,
    responses=refusal_responses({404: "No such catalog."}),
)
async def get_punchout_test(
    catalog_id: uuid.UUID,
    db: AsyncSession = Depends(get_tenant_db),
    user: User = Depends(require_roles(ROLE_ADMIN)),
    entity_id: uuid.UUID | None = Depends(get_entity_id),
):
    """The catalog's latest test, whichever administrator started it, and what
    became of the supplier's return; ``null`` when it was never tested."""
    catalog = await _get_catalog_or_404(db, catalog_id, entity_id)
    stmt = apply_entity_scope(
        select(PunchoutSession).where(PunchoutSession.catalog_id == catalog.id, is_test_clause()),
        PunchoutSession,
        entity_id,
    ).order_by(PunchoutSession.created_at.desc(), PunchoutSession.id)
    session = (await db.execute(stmt.limit(1))).scalar_one_or_none()
    if session is None:
        return None
    return await _punchout_test_response(db, session, reader_id=user.id)


# How many open sessions one buyer is shown for one catalog. The list is cut,
# not paged: a returned cart leads, the buyer can discard a row, and a session
# nobody sent a cart back for expires after a day (decisions §970).
OPEN_PUNCHOUT_SESSIONS_LIMIT = 20


def _punchout_session_summary(s: PunchoutSession) -> PunchoutSessionSummary:
    return PunchoutSessionSummary(
        id=str(s.id),
        catalog_id=str(s.catalog_id),
        status=str(s.status),
        cart_line_count=len(s.cart_items or []),
        cart_total=s.cart_total,
        currency=s.currency,
        created_at=s.created_at.isoformat() if s.created_at else "",
        returned_at=s.returned_at.isoformat() if s.returned_at else None,
    )


@router.get(
    "/{catalog_id}/punchout/sessions",
    response_model=list[PunchoutSessionSummary],
    responses=refusal_responses({404: "No such catalog."}),
)
async def list_open_punchout_sessions(
    catalog_id: uuid.UUID,
    db: AsyncSession = Depends(get_tenant_db),
    user: User = Depends(require_roles(ROLE_ADMIN, ROLE_AP_MANAGER, ROLE_AP_CLERK, ROLE_CFO)),
    entity_id: uuid.UUID | None = Depends(get_entity_id),
):
    """The caller's own open (``pending`` / ``returned``) sessions on a catalog,
    so a buyer who closed the panel can get back to one (decisions §939).

    Only sessions the caller started, in the entity scope the session read
    uses. Returned carts first, then the newest. Each row is a summary: the
    panel reads the session it opens through ``GET /punchout/sessions/{id}``."""
    catalog = await _get_catalog_or_404(db, catalog_id, entity_id)
    stmt = apply_entity_scope(
        select(PunchoutSession).where(
            PunchoutSession.catalog_id == catalog.id,
            PunchoutSession.requested_by_user_id == user.id,
            PunchoutSession.status.in_(OPEN_SESSION_STATUSES),
            ~is_test_clause(),
        ),
        PunchoutSession,
        entity_id,
    ).order_by(
        (PunchoutSession.status == PunchoutSessionStatus.returned).desc(),
        PunchoutSession.created_at.desc(),
        PunchoutSession.id,
    )
    sessions = (await db.execute(stmt.limit(OPEN_PUNCHOUT_SESSIONS_LIMIT))).scalars().all()
    return [_punchout_session_summary(s) for s in sessions]


@router.get(
    "/punchout/sessions/{session_id}",
    response_model=PunchoutSessionResponse,
    responses=refusal_responses({404: "No such punch-out session."}),
)
async def get_punchout_session(
    session_id: uuid.UUID,
    db: AsyncSession = Depends(get_tenant_db),
    user: User = Depends(require_roles(ROLE_ADMIN, ROLE_AP_MANAGER, ROLE_AP_CLERK, ROLE_CFO)),
    entity_id: uuid.UUID | None = Depends(get_entity_id),
):
    """View a punch-out session — start state, and the returned cart once the
    supplier has posted it back, or why the last one posted was refused
    (``cart_refusal``), which the supplier's own response never says. A session
    that has waited too long for a cart says so (``cart_overdue``)."""
    session = await _get_punchout_session_or_404(db, session_id, entity_id)
    refusal_code = await last_cart_refusal(db, session)
    return _punchout_session_to_response(
        session,
        reader_id=user.id,
        refusal_code=refusal_code,
        overdue_in=await session_cart_wait(db, session, refusal_code=refusal_code),
    )


@router.post(
    "/punchout/sessions/{session_id}/discard",
    response_model=PunchoutSessionSummary,
    responses=refusal_responses(
        {
            404: "No such session, or it is not one the caller started.",
            409: "The session is already converted or expired.",
        }
    ),
)
async def discard_punchout_session(
    session_id: uuid.UUID,
    db: AsyncSession = Depends(get_tenant_db),
    user: User = Depends(require_roles(ROLE_ADMIN, ROLE_AP_MANAGER, ROLE_AP_CLERK)),
    org_id: uuid.UUID = Depends(get_org_id),
    entity_id: uuid.UUID | None = Depends(get_entity_id),
):
    """Discard one of the caller's own open sessions (decisions §970).

    ``pending`` / ``returned`` become ``cancelled``, with an audit row. Only the
    buyer who started it, whatever their role: anyone else's session is the 404
    of one that does not exist, as on the list (§939). Idempotent: a session
    already ``cancelled`` answers the same 200 and writes nothing. A session
    that is ``converted`` or ``expired`` is a 409. Row-locked, as the return
    route and convert are, so a cart cannot land on a session this closed."""
    session = await _get_punchout_session_or_404(db, session_id, entity_id, for_update=True)
    if session.requested_by_user_id != user.id:
        raise HTTPException(status_code=404, detail="Punch-out session not found")
    try:
        was = discard_session(session)
    except SessionNotOpen:
        raise HTTPException(status_code=409, detail=punchout_session_not_open_detail())
    if was is not None:
        await dispatch_audit(
            db,
            correlation_id=uuid.uuid4(),
            organization_id=org_id,
            actor_id=user.id,
            action=SESSION_CANCELLED_ACTION,
            entity_type="punchout_session",
            entity_id=session.id,
            details={
                "catalog_id": str(session.catalog_id),
                "provider": session.provider,
                "from_status": str(was),
                "cart_line_count": len(session.cart_items or []),
            },
        )
    await db.commit()
    return _punchout_session_summary(session)


@router.post(
    "/punchout/sessions/{session_id}/convert",
    response_model=PunchoutConvertResponse,
    responses=refusal_responses({404: "No such punch-out session."}),
)
async def convert_punchout_session(
    session_id: uuid.UUID,
    db: AsyncSession = Depends(get_tenant_db),
    user: User = Depends(require_roles(ROLE_ADMIN, ROLE_AP_MANAGER, ROLE_AP_CLERK)),
    org_id: uuid.UUID = Depends(get_org_id),
    entity_id: uuid.UUID | None = Depends(get_entity_id),
):
    """Convert a ``returned`` session's cart into a purchase requisition.

    Idempotent + row-locked: the session row is ``SELECT ... FOR UPDATE`` so two
    concurrent converts can't both create a requisition; a session that already
    carries ``converted_requisition_id`` returns its existing requisition
    (``created=False``). A session that has not returned a cart, or whose cart
    states no currency (decisions §650), is a 422."""
    session = await _get_punchout_session_or_404(db, session_id, entity_id, for_update=True)

    # Idempotent replay — already converted: return the existing requisition.
    if session.converted_requisition_id is not None:
        req = (
            await db.execute(
                select(PurchaseRequisition).where(
                    PurchaseRequisition.id == session.converted_requisition_id
                )
            )
        ).scalar_one_or_none()
        if req is not None:
            return PunchoutConvertResponse(
                session_id=str(session.id),
                requisition_id=str(req.id),
                requisition_number=req.requisition_number,
                total=req.total,
                created=False,
            )

    if session.status != PunchoutSessionStatus.returned:
        raise HTTPException(
            status_code=422,
            detail=punchout_cart_refusal_detail(PUNCHOUT_CART_NOT_RETURNED),
        )
    # A requisition's currency drives its approval cap and the budget it
    # draws on, so it is never invented: a returned cart always names one
    # (`apply_returned_cart` refuses a cart that does not), and a session
    # without one is refused rather than booked in a guess (decisions §650).
    if not session.currency:
        raise HTTPException(
            status_code=422,
            detail=punchout_cart_refusal_detail("invalid_cart_currency"),
        )

    # Count existing requisitions for the convenience number (entity-agnostic).
    existing = int(
        (
            await db.execute(
                select(func.count()).select_from(
                    select(PurchaseRequisition.id)
                    .where(PurchaseRequisition.organization_id == org_id)
                    .subquery()
                )
            )
        ).scalar()
        or 0
    )
    req = PurchaseRequisition(
        requisition_number=next_requisition_number(existing),
        title=f"Punch-out cart ({session.provider})",
        requester_user_id=session.requested_by_user_id,
        status=RequisitionStatus.draft,
        currency=session.currency,
        organization_id=org_id,
        entity_id=session.entity_id,
    )
    req.line_items = build_requisition_lines_from_cart(session)
    recompute_total(req)
    db.add(req)
    await db.flush()

    session.status = PunchoutSessionStatus.converted
    session.converted_requisition_id = req.id

    await dispatch_audit(
        db,
        correlation_id=uuid.uuid4(),
        organization_id=org_id,
        actor_id=user.id,
        action="punchout.session_converted",
        entity_type="punchout_session",
        entity_id=session.id,
        details={
            "requisition_id": str(req.id),
            "requisition_number": req.requisition_number,
            "total": str(req.total),
        },
    )
    await db.commit()
    return PunchoutConvertResponse(
        session_id=str(session.id),
        requisition_id=str(req.id),
        requisition_number=req.requisition_number,
        total=req.total,
        created=True,
    )


# ---------------------------------------------------------------------------
# Catalog item PATCH / DELETE — declared under the literal `items` prefix and
# BEFORE /{catalog_id} so `items` is never captured as a {catalog_id} UUID.
# ---------------------------------------------------------------------------


@router.patch(
    "/items/{item_id}",
    response_model=CatalogItemResponse,
    responses=refusal_responses(
        {
            400: "`vendor_id` or `gl_account_id` is not a valid id.",
            404: "No such catalog item, vendor or GL account.",
        }
    ),
)
async def update_item(
    item_id: uuid.UUID,
    body: CatalogItemUpdate,
    db: AsyncSession = Depends(get_tenant_db),
    user: User = Depends(require_roles(ROLE_ADMIN, ROLE_AP_MANAGER)),
    org_id: uuid.UUID = Depends(get_org_id),
    entity_id: uuid.UUID | None = Depends(get_entity_id),
):
    item = await _get_item_or_404(db, item_id, entity_id)
    payload = body.model_dump(exclude_unset=True)
    # The price is held to the currency the item will have after this edit
    # (decisions §836).
    refuse_places_after_edit(item, payload, ("unit_price",))

    changed: list[str] = []
    if "vendor_id" in payload:
        new_vendor = await _resolve_vendor_id(
            db, payload.pop("vendor_id"), org_id, item.entity_id, current=item.vendor_id
        )
        if item.vendor_id != new_vendor:
            item.vendor_id = new_vendor
            changed.append("vendor_id")
    if "gl_account_id" in payload:
        raw_gl = payload.pop("gl_account_id")
        # An unchanged id is not re-judged (the expense rule, decisions §651):
        # re-sending the stored value is not a coding decision. A change is
        # judged against the item's own chart — `gl_chart.resolve_gl_account_id`,
        # where an item with no entity sees the shared chart only (§801).
        new_gl = (
            item.gl_account_id
            if raw_gl and item.gl_account_id and str(item.gl_account_id) == str(raw_gl)
            else await resolve_gl_account_id(db, raw_gl, org_id, item.entity_id)
        )
        if item.gl_account_id != new_gl:
            item.gl_account_id = new_gl
            changed.append("gl_account_id")

    for field in _ITEM_UPDATABLE_FIELDS:
        if field in payload and getattr(item, field) != payload[field]:
            setattr(item, field, payload[field])
            changed.append(field)

    if changed:
        await dispatch_audit(
            db,
            correlation_id=uuid.uuid4(),
            organization_id=org_id,
            actor_id=user.id,
            action="catalog_item.updated",
            entity_type="catalog_item",
            entity_id=item.id,
            details={"fields": changed},
        )
    await db.commit()
    fresh = await _get_item_or_404(db, item.id, entity_id)
    return _item_to_response(fresh)


@router.delete(
    "/items/{item_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    responses=refusal_responses(
        {404: "No such item.", 409: "A requisition, purchase order or receipt line names it."}
    ),
)
async def delete_item(
    item_id: uuid.UUID,
    db: AsyncSession = Depends(get_tenant_db),
    user: User = Depends(require_roles(ROLE_ADMIN, ROLE_AP_MANAGER)),
    org_id: uuid.UUID = Depends(get_org_id),
    entity_id: uuid.UUID | None = Depends(get_entity_id),
):
    item = await _get_item_or_404(db, item_id, entity_id)
    if await _items_in_use(db, CatalogItem.id == item.id):
        raise HTTPException(status_code=409, detail=catalog_item_in_use_detail())
    await dispatch_audit(
        db,
        correlation_id=uuid.uuid4(),
        organization_id=org_id,
        actor_id=user.id,
        action="catalog_item.deleted",
        entity_type="catalog_item",
        entity_id=item.id,
        details={"name": item.name, "catalog_id": str(item.catalog_id)},
    )
    await db.delete(item)
    await db.commit()


# ---------------------------------------------------------------------------
# Catalogs — get / patch / delete
# ---------------------------------------------------------------------------


@router.get(
    "/{catalog_id}",
    response_model=CatalogResponse,
    responses=refusal_responses({404: "No such catalog."}),
)
async def get_catalog(
    catalog_id: uuid.UUID,
    db: AsyncSession = Depends(get_tenant_db),
    user: User = Depends(require_roles(ROLE_ADMIN, ROLE_AP_MANAGER, ROLE_AP_CLERK, ROLE_CFO)),
    entity_id: uuid.UUID | None = Depends(get_entity_id),
):
    catalog = await _get_catalog_or_404(db, catalog_id, entity_id)
    return _to_response(
        catalog, with_items=True, vendor_name=await _vendor_name(db, catalog.vendor_id)
    )


@router.patch(
    "/{catalog_id}",
    response_model=CatalogResponse,
    responses=refusal_responses(
        {400: "`vendor_id` is not a valid id.", 404: "No such catalog or vendor."}
    ),
)
async def update_catalog(
    catalog_id: uuid.UUID,
    body: CatalogUpdate,
    db: AsyncSession = Depends(get_tenant_db),
    user: User = Depends(require_roles(ROLE_ADMIN, ROLE_AP_MANAGER)),
    org_id: uuid.UUID = Depends(get_org_id),
    entity_id: uuid.UUID | None = Depends(get_entity_id),
):
    catalog = await _get_catalog_or_404(db, catalog_id, entity_id)
    payload = body.model_dump(exclude_unset=True)

    changed: list[str] = []
    if "vendor_id" in payload:
        new_vendor = await _resolve_vendor_id(
            db, payload.pop("vendor_id"), org_id, catalog.entity_id, current=catalog.vendor_id
        )
        if catalog.vendor_id != new_vendor:
            catalog.vendor_id = new_vendor
            changed.append("vendor_id")

    url_before = catalog.punchout_url
    for field in _CATALOG_UPDATABLE_FIELDS:
        if field in payload and getattr(catalog, field) != payload[field]:
            setattr(catalog, field, payload[field])
            changed.append(field)

    if changed:
        details: dict = {"fields": changed}
        if "punchout_url" in changed:
            # Where a punch-out session would now go, host only: the shared
            # secret is sent only to the host it was entered for (§895), so the
            # trail shows who moved a catalog off (or onto) that host.
            details["punchout_url_host"] = {
                "from": normalize_host(url_before or ""),
                "to": normalize_host(catalog.punchout_url or ""),
            }
        await dispatch_audit(
            db,
            correlation_id=uuid.uuid4(),
            organization_id=org_id,
            actor_id=user.id,
            action="catalog.updated",
            entity_type="catalog",
            entity_id=catalog.id,
            details=details,
        )
    await db.commit()
    fresh = await _get_catalog_or_404(db, catalog.id, entity_id)
    return _to_response(fresh, with_items=True, vendor_name=await _vendor_name(db, fresh.vendor_id))


@router.delete(
    "/{catalog_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    responses=refusal_responses(
        {
            404: "No such catalog.",
            409: "Punch-out sessions were started from it, or a purchase document names an item.",
        }
    ),
)
async def delete_catalog(
    catalog_id: uuid.UUID,
    db: AsyncSession = Depends(get_tenant_db),
    user: User = Depends(require_roles(ROLE_ADMIN, ROLE_AP_MANAGER)),
    org_id: uuid.UUID = Depends(get_org_id),
    entity_id: uuid.UUID | None = Depends(get_entity_id),
):
    """Delete a catalog nothing was bought through (decisions §999).

    A buyer's punch-out session is the record behind its audit rows and its
    requisition, and a requisition, purchase-order or receipt line keeps the item
    it came from, so either is a 409 that offers Inactive. Both are asked of the
    whole workspace, not the caller's entity: the row is kept whoever made it.
    The catalog is locked first, so a session being started is either seen here
    or finds the catalog gone."""
    catalog = await _get_catalog_or_404(db, catalog_id, entity_id, lock="delete")
    shopped = exists().where(PunchoutSession.catalog_id == catalog.id, ~is_test_clause())
    if (await db.execute(select(shopped))).scalar():
        raise HTTPException(status_code=409, detail=catalog_has_punchout_sessions_detail())
    if await _items_in_use(db, CatalogItem.catalog_id == catalog.id):
        raise HTTPException(status_code=409, detail=catalog_items_in_use_detail())
    await dispatch_audit(
        db,
        correlation_id=uuid.uuid4(),
        organization_id=org_id,
        actor_id=user.id,
        action="catalog.deleted",
        entity_type="catalog",
        entity_id=catalog.id,
        details={"name": catalog.name},
    )
    # A tested catalog must stay as deletable as an untested one: a test holds
    # nothing but its result, and the trail keeps who ran it (decisions §991).
    await db.execute(
        delete(PunchoutSession).where(PunchoutSession.catalog_id == catalog.id, is_test_clause())
    )
    # Items cascade via the ORM relationship (delete-orphan).
    await db.delete(catalog)
    await db.commit()


# ---------------------------------------------------------------------------
# Nested catalog items — list + create
# ---------------------------------------------------------------------------


@router.get(
    "/{catalog_id}/items",
    response_model=list[CatalogItemResponse],
    responses=refusal_responses({404: "No such catalog."}),
)
async def list_items(
    catalog_id: uuid.UUID,
    db: AsyncSession = Depends(get_tenant_db),
    user: User = Depends(require_roles(ROLE_ADMIN, ROLE_AP_MANAGER, ROLE_AP_CLERK, ROLE_CFO)),
    is_active: bool | None = Query(None),
    entity_id: uuid.UUID | None = Depends(get_entity_id),
):
    await _get_catalog_or_404(db, catalog_id, entity_id)  # 404 if the catalog is unknown
    query = select(CatalogItem).where(CatalogItem.catalog_id == catalog_id)
    if is_active is not None:
        query = query.where(CatalogItem.is_active.is_(is_active))
    query = query.order_by(CatalogItem.name)
    rows = (await db.execute(query)).scalars().all()
    return [_item_to_response(i) for i in rows]


@router.post(
    "/{catalog_id}/items",
    response_model=CatalogItemResponse,
    status_code=status.HTTP_201_CREATED,
    responses=refusal_responses(
        {
            400: "`vendor_id` or `gl_account_id` is not a valid id.",
            404: "No such catalog, vendor or GL account.",
        }
    ),
)
async def create_item(
    catalog_id: uuid.UUID,
    body: CatalogItemCreate,
    db: AsyncSession = Depends(get_tenant_db),
    user: User = Depends(require_roles(ROLE_ADMIN, ROLE_AP_MANAGER)),
    org_id: uuid.UUID = Depends(get_org_id),
    entity_id: uuid.UUID | None = Depends(get_entity_id),
):
    catalog = await _get_catalog_or_404(db, catalog_id, entity_id, lock="keep")
    vendor_uuid = await _resolve_vendor_id(db, body.vendor_id, org_id, catalog.entity_id)
    gl_uuid = await resolve_gl_account_id(db, body.gl_account_id, org_id, catalog.entity_id)

    item = CatalogItem(
        catalog_id=catalog.id,
        sku=body.sku,
        name=body.name,
        description=body.description,
        unit_price=body.unit_price,
        currency=body.currency,
        uom=body.uom,
        vendor_id=vendor_uuid,
        gl_account_id=gl_uuid,
        category=body.category,
        is_active=body.is_active,
        organization_id=org_id,
        # Item lives under its catalog's entity so per-entity scoping is consistent.
        entity_id=catalog.entity_id,
    )
    db.add(item)
    await db.flush()
    await dispatch_audit(
        db,
        correlation_id=uuid.uuid4(),
        organization_id=org_id,
        actor_id=user.id,
        action="catalog_item.created",
        entity_type="catalog_item",
        entity_id=item.id,
        details={"name": item.name, "catalog_id": str(catalog.id)},
    )
    await db.commit()
    fresh = await _get_item_or_404(db, item.id, entity_id)
    return _item_to_response(fresh)


# ===========================================================================
# Public supplier cart-return endpoint (PunchOutOrderMessage) — PUBLIC, no JWT.
# ---------------------------------------------------------------------------
# The supplier (or the buyer's browser POSTing on the supplier's behalf) returns
# the cart here. Security mirrors the PEPPOL inbound webhook:
#   - a shared-secret HMAC over the raw body is the gate (auth-before-everything
#     for a public-by-design endpoint),
#   - the tenant is in the URL PATH (never a spoofable header),
#   - the BuyerCookie correlates the cart to exactly one pending session, and
#   - EVERY rejection path returns 204 silently (a 4xx would enumerate tenants /
#     cookies / the signing secret). No supplier secret / cart value is logged.
#   - a verified cart refused for a pending session is recorded on the audit
#     trail, and the buyer reads why on the session (`cart_refusal`).
#   - a delivery that is not verified, or names no pending session, writes
#     nothing to the workspace: it is counted by reason in the log (`_dropped`),
#     and the panel tells a buyer who has waited what to check (decisions §913, §916).
#   - an administrator's TEST session (decisions §991) is the one thing told why a
#     delivery was dropped: a code and a time, for a cookie we can prove we issued.
# ===========================================================================


# Why a returned cart was dropped. A closed vocabulary of our own codes: the one
# log line `_dropped` writes is what the operator counts by reason (decisions
# §913). Nothing here reaches the sender or the session.
RETURN_DROP_REASONS = frozenset(
    {
        "oversized_body",
        "bad_signature",
        "unknown_tenant",
        "no_buyer_cookie",
        "buyer_cookie_mismatch",
        "unknown_session",
        "session_not_pending",
        "cart_refused",
    }
)
RETURN_DROPPED_LOG = "punchout_return_dropped reason=%s"


def _silent_204() -> Response:
    """The one answer this public route gives: accepted or dropped, to anyone."""
    return Response(status_code=status.HTTP_204_NO_CONTENT)


def _dropped(reason: str) -> Response:
    """Drop a returned cart: count it for the operator, answer the silent 204.

    The reason is one of ``RETURN_DROP_REASONS`` and goes to the log only. A
    delivery that failed the signature, or named no session of ours, writes
    nothing to any workspace (decisions §913): the buyer's panel says what to
    check from the session's own age, not from anything an unverified sender
    could set.
    """
    if reason not in RETURN_DROP_REASONS:
        raise ValueError(f"unknown punch-out return drop reason: {reason}")
    logger.warning(RETURN_DROPPED_LOG, reason)
    return _silent_204()


def _verify_return_signature(body: bytes, signature: str | None) -> bool:
    """Verify the HMAC-SHA256 over the cart-return body.

    Mirrors ``peppol_receive.verify_inbound_signature``: when the secret is
    empty, return ``settings.debug`` (local-dev convenience — the BuyerCookie
    match is then the sole gate). A deployed env enabling punch-out should set
    the secret via sops; the committed .env.development sets a NON-secret value.
    """
    secret = settings.punchout_return_signing_secret
    if not secret:
        return bool(settings.debug)
    return verify_hmac_sha256(secret, body, signature)


def _signature_problem(signature: str | None) -> str:
    """Which of the signature failures a test is told about."""
    if not settings.punchout_return_signing_secret:
        return PUNCHOUT_TEST_SECRET_NOT_SET
    return PUNCHOUT_TEST_WRONG_SIGNATURE if signature else PUNCHOUT_TEST_NOT_SIGNED


def _test_cart_problem(cart: PunchoutCart | None, unusable: str) -> str | None:
    """What was wrong with a return that got past the gate, for a test; ``None``
    when a buyer's session would have taken it."""
    if not settings.punchout_return_signing_secret:
        # Local dev lets an unchecked return through; a test must not call it signed.
        return PUNCHOUT_TEST_SECRET_NOT_SET
    if cart is None:
        return unusable
    try:
        check_returned_cart(cart)
    except PunchoutError as exc:
        return exc.code
    return None


@public_router.post("/punchout/return/{tenant_slug}", status_code=status.HTTP_204_NO_CONTENT)
async def punchout_cart_return(
    tenant_slug: str,
    request: Request,
    buyer_cookie: str | None = Query(None),
    ctrl_db: AsyncSession = Depends(get_control_db),
) -> Response:
    """Receive a supplier PunchOutOrderMessage (cart) for a started session.

    PUBLIC-BY-DESIGN, no JWT — the shared-secret HMAC + the BuyerCookie are the
    gate. Returns 204 on every path (success AND every rejection) so the response
    can't be used to enumerate tenants, cookies, or probe the secret.
    """
    # 1. Bound the body BEFORE buffering (memory-exhaustion guard on a public
    #    route). Reject on declared Content-Length, re-check the actual read.
    max_bytes = settings.punchout_return_max_bytes
    body = await read_body_capped(request, max_bytes, label="Punch-out return")
    if body is None:
        await note_dropped_return(
            ctrl_db,
            tenant_slug=tenant_slug,
            buyer_cookie=buyer_cookie,
            problem=PUNCHOUT_TEST_TOO_LARGE,
        )
        return _dropped("oversized_body")
    headers = dict(request.headers)

    # 2. Verify the shared-secret HMAC over the raw bytes (the gate).
    signature = extract_signature_header(
        headers, "X-Punchout-Signature", "X-Signature", "X-Webhook-Signature"
    )
    if not _verify_return_signature(body, signature):
        # An administrator's test, and only that, is told which (decisions §991):
        # for any other cookie this is no query and no write.
        await note_dropped_return(
            ctrl_db,
            tenant_slug=tenant_slug,
            buyer_cookie=buyer_cookie,
            problem=_signature_problem(signature),
        )
        return _dropped("bad_signature")

    # 3. Resolve the tenant from the URL path. Never reveal which slugs exist.
    org = (
        await ctrl_db.execute(select(Organization).where(Organization.slug == tenant_slug))
    ).scalar_one_or_none()
    if org is None:
        return _dropped("unknown_tenant")

    # 4. Parse the cart via the tenant's configured adapter. None = unparseable
    #    or missing BuyerCookie. The return URL's own cookie then says which
    #    session the buyer is waiting on, so the refusal can be recorded there;
    #    without it we can't correlate → refuse silently.
    #    A provider we have no adapter for is refused rather than resolved to
    #    `mock`, whose `parse_order_message` reads a permissive dev envelope
    #    (`decisions.md` §29). Drop the cart the way every other rejection here
    #    does — silently, 204, PII-free reason code only. Unlike the PEPPOL
    #    inbound webhook there is no retrying Access Point to ask again: the
    #    supplier posts this once from the buyer's browser, so a 5xx would only
    #    surface a stack trace to a probing supplier without recovering the cart.
    cart: PunchoutCart | None = None
    unusable = "unreadable_cart"
    try:
        # Parsing a cart needs no supplier credential, so the sealed shared
        # secret is not opened for this public, unauthenticated route.
        cart = resolve_punchout_adapter(org.settings).parse_order_message(headers, body)
    except PunchoutError as exc:
        unusable = exc.code
    if cart is not None and not cart.buyer_cookie:
        cart = None
    session_cookie = cart.buyer_cookie if cart is not None else buyer_cookie
    if not session_cookie:
        return _dropped("no_buyer_cookie")

    # The cookie may also ride in the query string (cXML BrowserFormPost echoes
    # the return URL); a mismatch between the two is a rejection.
    if buyer_cookie and buyer_cookie != session_cookie:
        await note_dropped_return(
            ctrl_db,
            tenant_slug=tenant_slug,
            buyer_cookie=buyer_cookie,
            problem=PUNCHOUT_TEST_COOKIE_MISMATCH,
        )
        return _dropped("buyer_cookie_mismatch")

    # 5. Short-lived tenant session (same shape as peppol_receive) — match the
    #    session by BuyerCookie, store the cart, audit. All on the tenant DB.
    from sqlalchemy.ext.asyncio import async_sessionmaker

    from app.database import _make_tenant_url
    from app.db_engine import create_async_engine

    tenant_engine = create_async_engine(_make_tenant_url(org.db_name), pool_size=1, max_overflow=0)
    tenant_factory = async_sessionmaker(tenant_engine, expire_on_commit=False)
    try:
        async with tenant_factory() as tenant_db:
            # Lock the session row: a concurrent redelivery can't both flip it.
            session = (
                await tenant_db.execute(
                    select(PunchoutSession)
                    .where(PunchoutSession.buyer_cookie == session_cookie)
                    .with_for_update(of=PunchoutSession)
                )
            ).scalar_one_or_none()
            if session is None:
                return _dropped("unknown_session")
            # Only a pending session accepts a cart — a returned/converted one is
            # a redelivery; drop it silently (the cart is already stored).
            if session.status != PunchoutSessionStatus.pending:
                return _dropped("session_not_pending")

            if is_test_session(session):
                # Signed, and naming an administrator's test: say so on the test
                # and keep nothing of the cart (decisions §991).
                problem = _test_cart_problem(cart, unusable)
                record_test_return(session, problem)
                result = last_test_return(session)
                await dispatch_audit(
                    tenant_db,
                    correlation_id=uuid.uuid4(),
                    organization_id=org.id,
                    actor_id=session.requested_by_user_id,
                    action=TEST_RETURNED_ACTION,
                    entity_type="punchout_session",
                    entity_id=session.id,
                    details={
                        "provider": session.provider,
                        "outcome": result.outcome,
                        "reason": problem,
                    },
                )
                await tenant_db.commit()
                if problem:
                    return _dropped("cart_refused")
                return _silent_204()

            try:
                if cart is None:
                    raise PunchoutError(unusable)
                apply_returned_cart(session, cart)
            except PunchoutError as exc:
                # A cart we could not read, a mixed-currency one (unsummable), an
                # unstorable currency code, or a line a requisition could not
                # hold (`invalid_cart_line`, decisions §650). The supplier is
                # told nothing; the buyer reads the reason on the session, which
                # stays pending so a corrected cart is still accepted. PII-free
                # reason code only — never the supplier payload.
                logger.warning("Punch-out return: cart refused (%s)", exc.code)
                # Best effort: a refusal the buyer cannot be shown still answers
                # 204 here, like every other rejection on this public route.
                try:
                    await dispatch_audit(
                        tenant_db,
                        correlation_id=uuid.uuid4(),
                        organization_id=org.id,
                        actor_id=session.requested_by_user_id,
                        action=CART_REFUSED_ACTION,
                        entity_type="punchout_session",
                        entity_id=session.id,
                        details={"provider": session.provider, "reason": exc.code},
                    )
                    await tenant_db.commit()
                except Exception as audit_exc:  # noqa: BLE001
                    logger.warning(
                        "Punch-out return: could not record the refusal (%s)",
                        audit_exc.__class__.__name__,
                    )
                return _dropped("cart_refused")
            await dispatch_audit(
                tenant_db,
                correlation_id=uuid.uuid4(),
                organization_id=org.id,
                actor_id=session.requested_by_user_id,
                action="punchout.cart_returned",
                entity_type="punchout_session",
                entity_id=session.id,
                details={
                    "provider": session.provider,
                    "item_count": len(session.cart_items or []),
                    # Money as string-Decimal in the audit detail (never float).
                    "cart_total": str(session.cart_total),
                },
            )
            await tenant_db.commit()
    finally:
        await tenant_engine.dispose()

    return _silent_204()

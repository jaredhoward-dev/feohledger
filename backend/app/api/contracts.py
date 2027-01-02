"""Contract management endpoints — repository CRUD, document upload, and the
contract lifecycle (activate / terminate / cancel / renew).

The contract repository is the spine of contract lifecycle management; the
downstream features (spend-to-contract tracking, renewal alerts, compliance
monitoring, contract-based PO creation) all hang off the rows created here.
See ``backend/docs/contracts.md``.
"""

import csv
import io
import uuid
from datetime import UTC, datetime
from decimal import Decimal

from fastapi import APIRouter, Depends, File, Header, HTTPException, Query, UploadFile, status
from fastapi.responses import Response
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.api.deps import (
    ROLE_ADMIN,
    ROLE_AP_CLERK,
    ROLE_AP_MANAGER,
    ROLE_CFO,
    get_current_user,
    get_org_id,
    holds_any_role,
    require_roles,
)
from app.api.file_proxy import serve_owned_file
from app.api.openapi_refusals import refusal_responses
from app.api.pagination import (
    MAX_SELECT_ALL_IDS,
    MatchingIdsResponse,
    PaginationParams,
    pagination_params,
)
from app.api.refusals import refuse_places_beyond, role_not_permitted
from app.api.sorting import SortParams, resolve_order_by, sort_params
from app.database import get_control_db
from app.models.contract import (
    Contract,
    ContractLineItem,
    ContractStatus,
)
from app.models.procurement import (
    CANCELLED_PO_STATUSES,
    POLineItem,
    PurchaseOrder,
    po_currency_code,
)
from app.models.user import User
from app.models.vendor import Vendor
from app.schemas.contract import (
    CONTRACT_LINE_MONEY_FIELDS,
    CONTRACT_MONEY_FIELDS,
    ContractActions,
    ContractBulkExportRequest,
    ContractBulkStatusRequest,
    ContractBulkStatusResponse,
    ContractBulkStatusSkip,
    ContractCreate,
    ContractCreatePORequest,
    ContractListResponse,
    ContractRenew,
    ContractResponse,
    ContractSpendSummary,
    ContractUpdate,
)
from app.schemas.money import json_money
from app.services.audit_dispatch import dispatch_audit
from app.services.contract_controls import (
    TRANSITION_TARGET,
    ContractTransition,
    contract_create_po_refusal,
    contract_delete_refusal,
    contract_edit_figures_refusal,
    contract_figures_locked_refusal,
    contract_po_cap_refusal,
    contract_po_line_unknown_refusal,
    contract_po_lines_refusal,
    contract_po_number_refusal,
    contract_po_request_key_refusal,
    contract_renew_refusal,
    contract_transition_refusal,
)
from app.services.contract_spend import compute_spend_summaries, compute_spend_summary
from app.services.memberships import load_member
from app.services.report_export import csv_safe_cell
from app.services.requisition_service import line_total as priced_line_total
from app.services.storage import upload_contract_file, upload_refusal_detail
from app.services.vendor_matching import get_vendor_in_scope
from app.tenant import (
    apply_entity_scope,
    ensure_in_entity_scope,
    get_entity_id,
    get_tenant_db,
)
from app.utils.http import detail_text
from app.utils.search import ilike_contains

router = APIRouter(prefix="/contracts", tags=["contracts"])

# Fields a PATCH may touch (status is excluded — lifecycle endpoints own it).
_UPDATABLE_FIELDS = (
    "contract_number",
    "title",
    "description",
    "contract_type",
    "currency",
    "total_value",
    "spend_limit",
    "not_to_exceed",
    "start_date",
    "end_date",
    "signed_date",
    "auto_renew",
    "renewal_term_months",
    "renewal_notice_days",
    "payment_terms",
    "terms",
)


#: Who may change a contract: create, edit, upload, every lifecycle action,
#: create a PO, delete. The read endpoints also admit ap_clerk and cfo.
CONTRACT_MANAGE_ROLES = (ROLE_ADMIN, ROLE_AP_MANAGER)


def contract_action_refusals(contract: Contract, user: User) -> ContractActions:
    """What activate, terminate, cancel, renew, create-PO, delete and a PATCH
    changing the contract's figures (``edit_figures``) would answer ``user`` for
    this contract — each a coded refusal or ``None``
    (decisions §507). Each is the endpoint's role predicate
    (``holds_any_role`` over :data:`CONTRACT_MANAGE_ROLES`, which every one of
    them requires) followed by the gate it raises from
    (``services/contract_controls``), so /contracts and ``ContractModal`` read
    the verdict instead of restating the status lists."""

    def verdict(gate):
        if not holds_any_role(user, CONTRACT_MANAGE_ROLES):
            return role_not_permitted()
        refusal = gate()
        return refusal.verdict() if refusal is not None else None

    return ContractActions(
        activate=verdict(lambda: contract_transition_refusal(contract, "activate")),
        terminate=verdict(lambda: contract_transition_refusal(contract, "terminate")),
        cancel=verdict(lambda: contract_transition_refusal(contract, "cancel")),
        renew=verdict(lambda: contract_renew_refusal(contract)),
        create_po=verdict(lambda: contract_create_po_refusal(contract)),
        delete=verdict(lambda: contract_delete_refusal(contract)),
        edit_figures=verdict(lambda: contract_edit_figures_refusal(contract)),
    )


def _raise_if(refusal) -> None:
    if refusal is not None:
        raise refusal.http()


def _to_response(
    contract: Contract,
    user: User,
    *,
    vendor_name: str | None = None,
    # Required: every answer replaces a row or the open contract on screen, so
    # one without it blanks the Spend column or the panel (decisions §1015).
    spend: ContractSpendSummary,
) -> ContractResponse:
    return ContractResponse(
        id=str(contract.id),
        contract_number=contract.contract_number,
        title=contract.title,
        description=contract.description,
        contract_type=str(contract.contract_type),
        status=str(contract.status),
        vendor_id=str(contract.vendor_id),
        vendor_name=vendor_name,
        currency=contract.currency,
        total_value=contract.total_value,
        spend_limit=contract.spend_limit,
        not_to_exceed=contract.not_to_exceed,
        start_date=contract.start_date.isoformat() if contract.start_date else None,
        end_date=contract.end_date.isoformat() if contract.end_date else None,
        signed_date=contract.signed_date.isoformat() if contract.signed_date else None,
        auto_renew=contract.auto_renew,
        renewal_term_months=contract.renewal_term_months,
        renewal_notice_days=contract.renewal_notice_days,
        renewal_alert_sent_at=(
            contract.renewal_alert_sent_at.isoformat() if contract.renewal_alert_sent_at else None
        ),
        payment_terms=contract.payment_terms,
        owner_user_id=str(contract.owner_user_id) if contract.owner_user_id else None,
        file_url=contract.file_url,
        file_key=contract.file_key,
        terms=contract.terms,
        line_items=[
            {
                "id": str(li.id),
                "line_number": li.line_number,
                "item_code": li.item_code,
                "description": li.description,
                "quantity": li.quantity,
                "unit_price": li.unit_price,
                "total": li.total,
                "gl_account": li.gl_account,
            }
            for li in sorted(contract.line_items, key=lambda x: x.line_number or 0)
        ],
        spend=spend,
        created_at=contract.created_at.isoformat() if contract.created_at else "",
        updated_at=contract.updated_at.isoformat() if contract.updated_at else "",
        actions=contract_action_refusals(contract, user),
    )


async def _resolve_owner(
    control_db: AsyncSession, owner_id: uuid.UUID | None, *, org_id: uuid.UUID
) -> uuid.UUID | None:
    """The contract owner, proven to be an active user of this organisation.

    The owner is who the renewal sweep alerts (`contract_renewal`), so an id
    naming nobody here — a typo, a user of another organisation, a deactivated
    account — would be stored and the alert would reach no one. Refused with
    422 instead. Users live in the control plane; the contract in the tenant.
    """
    if owner_id is None:
        return None
    # An active MEMBER of this workspace (#614 Phase 2): an active membership
    # of an active account, whatever the account's home workspace.
    found = await load_member(control_db, owner_id, org_id)
    if found is None or not found.is_active:
        raise HTTPException(
            status_code=422,
            detail="owner_user_id does not name an active user in this organisation",
        )
    return owner_id


async def _get_contract_or_404(
    db: AsyncSession, contract_id: uuid.UUID, *, for_update: bool = False
) -> Contract:
    """Load a contract with its lines, or 404.

    ``for_update`` takes the row lock first, as every write does: the renewal
    sweep expires a contract under ``FOR UPDATE``, and a write that read the
    row unlocked checked its gate against a status that might already be gone,
    then queued its UPDATE behind the sweep's lock and landed on top of it (a
    renew left the contract ``expired`` with a renewed end date; two
    terminates both passed and both audited). ``populate_existing`` so the
    locked read replaces anything this session already holds for the row.
    """
    query = (
        select(Contract)
        .where(Contract.id == contract_id)
        .options(selectinload(Contract.line_items))
    )
    if for_update:
        query = query.with_for_update(of=Contract).execution_options(populate_existing=True)
    result = await db.execute(query)
    contract = result.scalar_one_or_none()
    if not contract:
        raise HTTPException(status_code=404, detail="Contract not found")
    return contract


def _line_item_values(line_number: int, li) -> tuple:
    return (
        line_number,
        li.item_code,
        li.description,
        li.quantity,
        li.unit_price,
        li.total,
        li.gl_account,
    )


def _replace_line_items(contract: Contract, lines: list) -> bool:
    """Replace ``contract``'s line items with ``lines`` (numbered as create
    numbers them). Returns whether anything changed; an identical table is left
    alone so a full-form save writes no audit row (#575)."""
    incoming = [_line_item_values(li.line_number or idx, li) for idx, li in enumerate(lines, 1)]
    current = [
        _line_item_values(li.line_number, li)
        for li in sorted(contract.line_items, key=lambda x: x.line_number or 0)
    ]
    if incoming == current:
        return False
    contract.line_items.clear()
    for line_number, item_code, description, quantity, unit_price, total, gl in incoming:
        contract.line_items.append(
            ContractLineItem(
                line_number=line_number,
                item_code=item_code,
                description=description,
                quantity=quantity,
                unit_price=unit_price,
                total=total,
                gl_account=gl,
            )
        )
    return True


async def _vendor_name(db: AsyncSession, vendor_id: uuid.UUID) -> str | None:
    return (
        await db.execute(select(Vendor.name).where(Vendor.id == vendor_id))
    ).scalar_one_or_none()


# `sort=` allowlist for `GET /contracts` — see `api/sorting.py`. `.id` is
# always appended as the final tie-break regardless of which column is
# picked (mirrors the pre-existing `created_at, id` default order below).
CONTRACT_SORTABLE_COLUMNS: dict[str, object] = {
    "created_at": Contract.created_at,
    "contract_number": Contract.contract_number,
    "title": Contract.title,
    "status": Contract.status,
    "start_date": Contract.start_date,
    "end_date": Contract.end_date,
    "total_value": Contract.total_value,
}


def _contract_list_filters(
    base,
    *,
    status_filter: str | None,
    contract_type: str | None,
    vendor_id: uuid.UUID | None,
    search: str | None,
):
    """Apply the contract-list status / type / vendor / search filters to
    ``base``. Shared by ``GET /api/contracts`` and ``GET /api/contracts/ids``
    so the "select all N matching" bulk-selection affordance resolves EXACTLY
    the set the table is showing (the same reasoning as
    ``api/expenses.py::_expense_list_filters``)."""
    if status_filter:
        base = base.where(Contract.status == status_filter)
    if contract_type:
        base = base.where(Contract.contract_type == contract_type)
    if vendor_id:
        base = base.where(Contract.vendor_id == vendor_id)
    if search and search.strip():
        term = search.strip()
        base = base.where(
            ilike_contains(Contract.contract_number, term) | ilike_contains(Contract.title, term)
        )
    return base


@router.get("", response_model=ContractListResponse)
async def list_contracts(
    db: AsyncSession = Depends(get_tenant_db),
    user: User = Depends(require_roles(ROLE_ADMIN, ROLE_AP_MANAGER, ROLE_AP_CLERK, ROLE_CFO)),
    status_filter: str | None = Query(None, alias="status"),
    contract_type: str | None = Query(None),
    vendor_id: uuid.UUID | None = Query(None),
    search: str | None = Query(None),
    sort: SortParams = Depends(sort_params),
    pagination: PaginationParams = Depends(pagination_params),
    entity_id: uuid.UUID | None = Depends(get_entity_id),
):
    base = _contract_list_filters(
        apply_entity_scope(select(Contract), Contract, entity_id),
        status_filter=status_filter,
        contract_type=contract_type,
        vendor_id=vendor_id,
        search=search,
    )

    total = int((await db.execute(select(func.count()).select_from(base.subquery()))).scalar() or 0)

    # `.id` tie-breaker: bulk-created rows can share `created_at`, so
    # without it Postgres can order them differently between pages — a
    # row duplicated onto two pages or skipped entirely. `sort=`/`order=`
    # (validated against `CONTRACT_SORTABLE_COLUMNS`) override the default
    # when supplied — see `api/sorting.py`.
    order_by = resolve_order_by(
        sort,
        CONTRACT_SORTABLE_COLUMNS,
        id_column=Contract.id,
        default=[Contract.created_at.desc(), Contract.id.desc()],
    )
    paged = (
        base.add_columns(Vendor.name)
        .outerjoin(Vendor, Contract.vendor_id == Vendor.id)
        .options(selectinload(Contract.line_items))
        .order_by(*order_by)
        .offset(pagination.offset)
        .limit(pagination.limit)
    )
    rows = (await db.execute(paged)).all()
    spend = await compute_spend_summaries(db, [c for c, _ in rows])
    items = [_to_response(c, user, vendor_name=name, spend=spend[c.id]) for c, name in rows]
    return ContractListResponse(
        items=items, total=total, page=pagination.page, page_size=pagination.page_size
    )


# Registered BEFORE the parametric `/{contract_id}` route so the literal
# `/ids` path isn't swallowed by `contract_id` (which would 422 on the
# non-UUID segment). FastAPI matches routes in declaration order — the same
# ordering constraint `/file/{file_key:path}` below sits under.
@router.get("/ids", response_model=MatchingIdsResponse)
async def list_contract_ids(
    db: AsyncSession = Depends(get_tenant_db),
    user: User = Depends(require_roles(ROLE_ADMIN, ROLE_AP_MANAGER, ROLE_AP_CLERK, ROLE_CFO)),
    status_filter: str | None = Query(None, alias="status"),
    contract_type: str | None = Query(None),
    vendor_id: uuid.UUID | None = Query(None),
    search: str | None = Query(None),
    entity_id: uuid.UUID | None = Depends(get_entity_id),
):
    """Every contract id matching the caller's list filters — the resolver
    behind "select all N matching" on the contracts list page. Same filters
    (and the same shared `_contract_list_filters`) as `GET /contracts`, so
    the two describe the same set."""
    base = _contract_list_filters(
        apply_entity_scope(select(Contract.id), Contract, entity_id),
        status_filter=status_filter,
        contract_type=contract_type,
        vendor_id=vendor_id,
        search=search,
    )
    total = int((await db.execute(select(func.count()).select_from(base.subquery()))).scalar() or 0)
    query = base.order_by(Contract.created_at.desc(), Contract.id.desc()).limit(MAX_SELECT_ALL_IDS)
    ids = [str(row) for row in (await db.execute(query)).scalars().all()]
    return MatchingIdsResponse(ids=ids, total=total, truncated=total > len(ids))


@router.post(
    "",
    response_model=ContractResponse,
    status_code=status.HTTP_201_CREATED,
    responses=refusal_responses({400: "`vendor_id` names no vendor in this workspace."}),
)
async def create_contract(
    body: ContractCreate,
    db: AsyncSession = Depends(get_tenant_db),
    control_db: AsyncSession = Depends(get_control_db),
    user: User = Depends(require_roles(ROLE_ADMIN, ROLE_AP_MANAGER)),
    org_id: uuid.UUID = Depends(get_org_id),
    entity_id: uuid.UUID | None = Depends(get_entity_id),
):
    try:
        vendor_uuid = uuid.UUID(body.vendor_id)
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid vendor_id")
    # The contract takes the vendor's entity (below), so the vendor must be one
    # the caller's selected entity can reach — its own or an unstamped one. An
    # unscoped lookup let a caller working under subsidiary A strike a
    # contract against B's supplier record.
    vendor = await get_vendor_in_scope(db, vendor_uuid, org_id=org_id, entity_id=entity_id)

    owner_uuid = await _resolve_owner(control_db, body.owner_user_id, org_id=org_id)

    contract = Contract(
        contract_number=body.contract_number,
        title=body.title,
        description=body.description,
        contract_type=body.contract_type,
        status=ContractStatus.draft,
        vendor_id=vendor_uuid,
        currency=body.currency,
        total_value=body.total_value,
        spend_limit=body.spend_limit,
        not_to_exceed=body.not_to_exceed,
        start_date=body.start_date,
        end_date=body.end_date,
        signed_date=body.signed_date,
        auto_renew=body.auto_renew,
        renewal_term_months=body.renewal_term_months,
        renewal_notice_days=body.renewal_notice_days,
        payment_terms=body.payment_terms,
        owner_user_id=owner_uuid,
        terms=body.terms,
        organization_id=org_id,
        # A contract follows the entity of the vendor it's struck with
        # (multi-entity Phase 2), mirroring credit memos.
        entity_id=vendor.entity_id,
    )
    for idx, li in enumerate(body.line_items, start=1):
        contract.line_items.append(
            ContractLineItem(
                line_number=li.line_number or idx,
                item_code=li.item_code,
                description=li.description,
                quantity=li.quantity,
                unit_price=li.unit_price,
                total=li.total,
                gl_account=li.gl_account,
            )
        )
    db.add(contract)
    await db.flush()

    await dispatch_audit(
        db,
        correlation_id=uuid.uuid4(),
        organization_id=org_id,
        actor_id=user.id,
        action="contract.created",
        entity_type="contract",
        entity_id=contract.id,
        details={"contract_number": contract.contract_number, "vendor_id": str(vendor_uuid)},
    )
    await db.commit()
    fresh = await _get_contract_or_404(db, contract.id)
    spend = await compute_spend_summary(db, fresh)
    return _to_response(fresh, user, vendor_name=vendor.name, spend=spend)


@router.get("/file/{file_key:path}")
async def get_contract_file(
    file_key: str,
    db: AsyncSession = Depends(get_tenant_db),
    user: User = Depends(get_current_user),
    entity_id: uuid.UUID | None = Depends(get_entity_id),
):
    """Proxy a stored contract document from S3.

    Keys are stamped ``<org_id>/contracts/<contract_id>/<filename>``. The
    owning contract is resolved within the caller's selected entity and the key
    must be its current ``file_key`` — every refusal is the same 404 as a
    missing file (``api/file_proxy``, ``docs/decisions.md`` §226).
    """
    return await serve_owned_file(
        db, file_key, org_id=user.workspace_id, entity_id=entity_id, kind="contract"
    )


@router.get(
    "/{contract_id}",
    response_model=ContractResponse,
    responses=refusal_responses({404: "No such contract."}),
)
async def get_contract(
    contract_id: uuid.UUID,
    db: AsyncSession = Depends(get_tenant_db),
    user: User = Depends(require_roles(ROLE_ADMIN, ROLE_AP_MANAGER, ROLE_AP_CLERK, ROLE_CFO)),
    entity_id: uuid.UUID | None = Depends(get_entity_id),
):
    await ensure_in_entity_scope(db, Contract, contract_id, entity_id, detail="Contract not found")
    contract = await _get_contract_or_404(db, contract_id)
    vendor_name = await _vendor_name(db, contract.vendor_id)
    spend = await compute_spend_summary(db, contract)
    return _to_response(contract, user, vendor_name=vendor_name, spend=spend)


def _refuse_places_beyond_contract_currency(contract, payload: dict, body) -> None:
    """Hold every money figure to the currency the contract will have after
    this edit: the body's, else its stored one (decisions §824).

    A re-code re-judges the figures the edit leaves alone, header and lines:
    re-coding a KWD contract capped at ``1234.567`` to USD is a 422 naming the
    field, never a silent round to ``1234.57`` by the flush hook
    (``models/money_grid``), as the invoice PATCH refuses it."""
    currency = payload.get("currency") or contract.currency
    recoded = currency != contract.currency
    values: list[tuple[str, object]] = []
    for name in CONTRACT_MONEY_FIELDS:
        if name in payload:
            values.append((name, payload[name]))
        elif recoded:
            values.append((name, getattr(contract, name)))
    if "line_items" in payload:
        lines = [(i, line) for i, line in enumerate(body.line_items or [])]
    elif recoded:
        lines = list(enumerate(contract.line_items))
    else:
        lines = []
    for i, line in lines:
        for name in CONTRACT_LINE_MONEY_FIELDS:
            values.append((f"line_items.{i}.{name}", getattr(line, name)))
    refuse_places_beyond(values, currency)


@router.patch(
    "/{contract_id}",
    response_model=ContractResponse,
    responses=refusal_responses(
        {
            400: "`vendor_id` names no vendor in this workspace.",
            404: "No such contract.",
            409: "The contract's figures can no longer be edited.",
        }
    ),
)
async def update_contract(
    contract_id: uuid.UUID,
    body: ContractUpdate,
    db: AsyncSession = Depends(get_tenant_db),
    control_db: AsyncSession = Depends(get_control_db),
    user: User = Depends(require_roles(ROLE_ADMIN, ROLE_AP_MANAGER)),
    org_id: uuid.UUID = Depends(get_org_id),
    entity_id: uuid.UUID | None = Depends(get_entity_id),
):
    await ensure_in_entity_scope(db, Contract, contract_id, entity_id, detail="Contract not found")
    contract = await _get_contract_or_404(db, contract_id, for_update=True)
    payload = body.model_dump(exclude_unset=True)
    _refuse_places_beyond_contract_currency(contract, payload, body)

    changed: list[str] = []
    if "vendor_id" in payload and payload["vendor_id"] is not None:
        try:
            new_vendor = uuid.UUID(payload["vendor_id"])
        except ValueError:
            raise HTTPException(status_code=400, detail="Invalid vendor_id")
        # Scoped to the CONTRACT's entity, not just the caller's selector: from
        # the consolidated view (no selector) an unscoped lookup re-pointed
        # subsidiary A's contract at B's vendor. An unstamped contract falls
        # back to the caller's selection.
        await get_vendor_in_scope(
            db,
            new_vendor,
            org_id=org_id,
            entity_id=contract.entity_id if contract.entity_id is not None else entity_id,
        )
        # Named in the audit row when it moves: re-pointing a contract at a
        # different supplier was applied but never recorded, so a vendor-only
        # edit wrote no row at all (#575).
        if contract.vendor_id != new_vendor:
            contract.vendor_id = new_vendor
            changed.append("vendor_id")
    payload.pop("vendor_id", None)

    if "owner_user_id" in payload:
        new_owner = payload.pop("owner_user_id")
        if contract.owner_user_id != new_owner:
            # Resolved only when it changes: an owner set earlier who has since
            # left keeps the row editable for everything else.
            await _resolve_owner(control_db, new_owner, org_id=org_id)
            contract.owner_user_id = new_owner
            changed.append("owner_user_id")

    old_end_date = contract.end_date
    for field in _UPDATABLE_FIELDS:
        if field in payload:
            new_value = payload[field]
            if getattr(contract, field) != new_value:
                setattr(contract, field, new_value)
                changed.append(field)
    if contract.end_date != old_end_date:
        # The alert mark is "sent for THIS end date" (as `renew` treats it); a
        # moved end date is a new term the sweep has not alerted for.
        contract.renewal_alert_sent_at = None

    if "line_items" in payload and _replace_line_items(contract, body.line_items or []):
        changed.append("line_items")

    locked = contract_figures_locked_refusal(contract, changed)
    if locked is not None:
        # Nothing above has been flushed; drop the in-memory edits with it.
        await db.rollback()
        raise locked.http()

    if changed:
        await dispatch_audit(
            db,
            correlation_id=uuid.uuid4(),
            organization_id=org_id,
            actor_id=user.id,
            action="contract.updated",
            entity_type="contract",
            entity_id=contract.id,
            details={"fields": changed},
        )
    await db.commit()
    contract = await _get_contract_or_404(db, contract.id)
    vendor_name = await _vendor_name(db, contract.vendor_id)
    spend = await compute_spend_summary(db, contract)
    return _to_response(contract, user, vendor_name=vendor_name, spend=spend)


@router.delete(
    "/{contract_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    responses=refusal_responses(
        {404: "No such contract.", 409: "The contract's status does not allow deleting it."}
    ),
)
async def delete_contract(
    contract_id: uuid.UUID,
    db: AsyncSession = Depends(get_tenant_db),
    user: User = Depends(require_roles(ROLE_ADMIN, ROLE_AP_MANAGER)),
    org_id: uuid.UUID = Depends(get_org_id),
    entity_id: uuid.UUID | None = Depends(get_entity_id),
):
    await ensure_in_entity_scope(db, Contract, contract_id, entity_id, detail="Contract not found")
    contract = await _get_contract_or_404(db, contract_id, for_update=True)
    # An active contract with recorded spend is part of the audit story —
    # terminate it instead of deleting. Only draft/cancelled contracts delete.
    _raise_if(contract_delete_refusal(contract))
    await dispatch_audit(
        db,
        correlation_id=uuid.uuid4(),
        organization_id=org_id,
        actor_id=user.id,
        action="contract.deleted",
        entity_type="contract",
        entity_id=contract.id,
        details={"contract_number": contract.contract_number},
    )
    await db.delete(contract)
    await db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post(
    "/{contract_id}/upload",
    response_model=ContractResponse,
    responses=refusal_responses(
        {400: "The file was refused (type, size or content).", 404: "No such contract."}
    ),
)
async def upload_document(
    contract_id: uuid.UUID,
    file: UploadFile = File(...),
    db: AsyncSession = Depends(get_tenant_db),
    user: User = Depends(require_roles(ROLE_ADMIN, ROLE_AP_MANAGER)),
    org_id: uuid.UUID = Depends(get_org_id),
    entity_id: uuid.UUID | None = Depends(get_entity_id),
):
    await ensure_in_entity_scope(db, Contract, contract_id, entity_id, detail="Contract not found")
    contract = await _get_contract_or_404(db, contract_id)
    try:
        file_key, file_url = await upload_contract_file(org_id, contract.id, file)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=upload_refusal_detail(exc))
    contract.file_key = file_key
    contract.file_url = file_url
    await dispatch_audit(
        db,
        correlation_id=uuid.uuid4(),
        organization_id=org_id,
        actor_id=user.id,
        action="contract.document_uploaded",
        entity_type="contract",
        entity_id=contract.id,
        details={"file_key": file_key},
    )
    await db.commit()
    contract = await _get_contract_or_404(db, contract.id)
    vendor_name = await _vendor_name(db, contract.vendor_id)
    spend = await compute_spend_summary(db, contract)
    return _to_response(contract, user, vendor_name=vendor_name, spend=spend)


# --------------------------------------------------------------------------
# Lifecycle transitions
# --------------------------------------------------------------------------

# The legal status moves live in `services/contract_controls` (the gate the
# row's `actions` verdict is read from too). Renew is its own endpoint.


async def _transition(
    action: ContractTransition,
    contract_id: uuid.UUID,
    db: AsyncSession,
    user: User,
    org_id: uuid.UUID,
) -> ContractResponse:
    contract = await _get_contract_or_404(db, contract_id, for_update=True)
    _raise_if(contract_transition_refusal(contract, action))
    target = TRANSITION_TARGET[action]
    contract.status = target
    if target == ContractStatus.active and contract.activated_at is None:
        # Evidence the contract bound the parties; outlives a later cancel.
        contract.activated_at = datetime.now(UTC)
    await dispatch_audit(
        db,
        correlation_id=uuid.uuid4(),
        organization_id=org_id,
        actor_id=user.id,
        action=f"contract.{target}",
        entity_type="contract",
        entity_id=contract.id,
        details={"contract_number": contract.contract_number},
    )
    await db.commit()
    contract = await _get_contract_or_404(db, contract.id)
    vendor_name = await _vendor_name(db, contract.vendor_id)
    spend = await compute_spend_summary(db, contract)
    return _to_response(contract, user, vendor_name=vendor_name, spend=spend)


@router.post(
    "/{contract_id}/activate",
    response_model=ContractResponse,
    responses=refusal_responses(
        {404: "No such contract.", 409: "The contract's status does not allow this change."}
    ),
)
async def activate_contract(
    contract_id: uuid.UUID,
    db: AsyncSession = Depends(get_tenant_db),
    user: User = Depends(require_roles(ROLE_ADMIN, ROLE_AP_MANAGER)),
    org_id: uuid.UUID = Depends(get_org_id),
    entity_id: uuid.UUID | None = Depends(get_entity_id),
):
    await ensure_in_entity_scope(db, Contract, contract_id, entity_id, detail="Contract not found")
    return await _transition("activate", contract_id, db, user, org_id)


@router.post(
    "/{contract_id}/terminate",
    response_model=ContractResponse,
    responses=refusal_responses(
        {404: "No such contract.", 409: "The contract's status does not allow this change."}
    ),
)
async def terminate_contract(
    contract_id: uuid.UUID,
    db: AsyncSession = Depends(get_tenant_db),
    user: User = Depends(require_roles(ROLE_ADMIN, ROLE_AP_MANAGER)),
    org_id: uuid.UUID = Depends(get_org_id),
    entity_id: uuid.UUID | None = Depends(get_entity_id),
):
    await ensure_in_entity_scope(db, Contract, contract_id, entity_id, detail="Contract not found")
    return await _transition("terminate", contract_id, db, user, org_id)


@router.post(
    "/{contract_id}/cancel",
    response_model=ContractResponse,
    responses=refusal_responses(
        {404: "No such contract.", 409: "The contract's status does not allow this change."}
    ),
)
async def cancel_contract(
    contract_id: uuid.UUID,
    db: AsyncSession = Depends(get_tenant_db),
    user: User = Depends(require_roles(ROLE_ADMIN, ROLE_AP_MANAGER)),
    org_id: uuid.UUID = Depends(get_org_id),
    entity_id: uuid.UUID | None = Depends(get_entity_id),
):
    await ensure_in_entity_scope(db, Contract, contract_id, entity_id, detail="Contract not found")
    return await _transition("cancel", contract_id, db, user, org_id)


@router.post(
    "/{contract_id}/renew",
    response_model=ContractResponse,
    responses=refusal_responses(
        {
            400: "The new `end_date` is not after the current one.",
            404: "No such contract.",
            409: "The contract's status does not allow renewing it.",
        }
    ),
)
async def renew_contract(
    contract_id: uuid.UUID,
    body: ContractRenew,
    db: AsyncSession = Depends(get_tenant_db),
    user: User = Depends(require_roles(ROLE_ADMIN, ROLE_AP_MANAGER)),
    org_id: uuid.UUID = Depends(get_org_id),
    entity_id: uuid.UUID | None = Depends(get_entity_id),
):
    """Extend the contract to a new end date.

    Pushes ``end_date`` forward, re-activates an expired contract, bumps the
    committed value / spend limit if supplied, and clears
    ``renewal_alert_sent_at`` so the renewal sweep can fire again for the new
    term.
    """
    await ensure_in_entity_scope(db, Contract, contract_id, entity_id, detail="Contract not found")
    contract = await _get_contract_or_404(db, contract_id, for_update=True)
    _raise_if(contract_renew_refusal(contract))
    if contract.end_date and body.end_date <= contract.end_date:
        raise HTTPException(
            status_code=400, detail="Renewal end_date must be after the current end_date"
        )
    refuse_places_beyond(((n, getattr(body, n)) for n in CONTRACT_MONEY_FIELDS), contract.currency)
    contract.end_date = body.end_date
    # What this renewal changed. The spend limit is the cap a not-to-exceed
    # contract is held to, so the audit row says it moved, and from what to
    # what (decisions §1015).
    renewed: dict = {"end_date": body.end_date.isoformat(), "fields": ["end_date"]}
    for name in CONTRACT_MONEY_FIELDS:
        old, new = getattr(contract, name), getattr(body, name)
        if new is None or new == old:
            continue
        setattr(contract, name, new)
        renewed["fields"].append(name)
        renewed[name] = {"old": str(old) if old is not None else None, "new": str(new)}
    contract.status = ContractStatus.active
    if contract.activated_at is None:
        # Renewing a draft puts it in force without passing through activate,
        # so it is stamped here too — otherwise an in-force contract would
        # carry no evidence of when it bound the parties (migration 0120).
        contract.activated_at = datetime.now(UTC)
    contract.renewal_alert_sent_at = None
    await dispatch_audit(
        db,
        correlation_id=uuid.uuid4(),
        organization_id=org_id,
        actor_id=user.id,
        action="contract.renewed",
        entity_type="contract",
        entity_id=contract.id,
        details=renewed,
    )
    await db.commit()
    contract = await _get_contract_or_404(db, contract.id)
    vendor_name = await _vendor_name(db, contract.vendor_id)
    spend = await compute_spend_summary(db, contract)
    return _to_response(contract, user, vendor_name=vendor_name, spend=spend)


def _bulk_skip_reason(exc: HTTPException, fallback: str) -> str:
    """The human-readable cause a bulk-status skip is reported with.
    `_transition` raises a plain-string 404 (not found) or the gate's coded
    409 (illegal starting status, `services/contract_controls`), whose English
    `message` IS the real cause."""
    return detail_text(exc.detail) or fallback


@router.post("/bulk/status", response_model=ContractBulkStatusResponse)
async def bulk_contract_status(
    body: ContractBulkStatusRequest,
    db: AsyncSession = Depends(get_tenant_db),
    user: User = Depends(require_roles(ROLE_ADMIN, ROLE_AP_MANAGER)),
    org_id: uuid.UUID = Depends(get_org_id),
    entity_id: uuid.UUID | None = Depends(get_entity_id),
):
    """Bulk activate / terminate / cancel over a hand-picked set of
    contracts — the bulk counterpart of the single-row lifecycle endpoints.

    Routes each contract through the SAME `_transition` helper the
    single-row `POST /{contract_id}/activate|terminate|cancel` endpoints use,
    so a bulk call can't reach a state (or skip an audit row) the single-row
    path wouldn't. Same partial-success contract as the sibling bulk
    endpoints (`api/invoices.py::bulk_status_change`,
    `api/vendors.py::bulk_vendor_status`): a contract not in a legal starting
    status for the action — or an id that doesn't resolve — is
    skipped-and-reported, never a reason to roll back the whole batch.
    """
    updated = 0
    # (caller's position, skip) — reported back in the caller's order.
    skipped: list[tuple[int, ContractBulkStatusSkip]] = []
    parsed: list[tuple[uuid.UUID, int, str]] = []
    for pos, raw in enumerate(body.ids):
        try:
            parsed.append((uuid.UUID(raw), pos, raw))
        except ValueError:
            skipped.append((pos, ContractBulkStatusSkip(id=raw, reason="invalid id format")))

    # Each row runs in its own transaction: `_transition` commits an accepted
    # one, and a refused one is rolled back here, so no row lock outlives its
    # row. `_transition` takes the lock BEFORE its gate, so a refusal used to
    # keep it while the loop moved on — two bulk calls over the same contracts
    # in opposite orders each held one the other needed, and Postgres killed
    # one as a deadlock (a 500, its remaining rows never run). Rows are also
    # taken in one stable order (by id), so two batches can never wait on each
    # other in a cycle even if a lock is ever held across rows again.
    for cid, pos, raw in sorted(parsed):
        try:
            # The single-row endpoints' entity check, per row: a contract
            # outside the caller's entity selector reads exactly as a missing
            # one ("Contract not found"), as it does at `POST /{id}/activate`.
            await ensure_in_entity_scope(db, Contract, cid, entity_id, detail="Contract not found")
            await _transition(body.action, cid, db, user, org_id)
        except HTTPException as exc:
            await db.rollback()
            skipped.append(
                (
                    pos,
                    ContractBulkStatusSkip(
                        id=raw, reason=_bulk_skip_reason(exc, "transition was refused")
                    ),
                )
            )
            continue
        updated += 1

    return ContractBulkStatusResponse(
        updated=updated, skipped=[skip for _, skip in sorted(skipped, key=lambda s: s[0])]
    )


@router.post(
    "/bulk/export",
    responses=refusal_responses({404: "None of the named contracts is in scope."}),
)
async def bulk_export_contracts(
    body: ContractBulkExportRequest,
    db: AsyncSession = Depends(get_tenant_db),
    user: User = Depends(require_roles(ROLE_ADMIN, ROLE_AP_MANAGER, ROLE_AP_CLERK, ROLE_CFO)),
    entity_id: uuid.UUID | None = Depends(get_entity_id),
):
    """Export a hand-picked set of contracts as CSV. Mirrors
    `api/vendors.py::bulk_export_vendors` / `api/invoices.py::bulk_export`'s
    CSV branch, including the CSV-formula-injection guard (CWE-1236) on
    every cell.

    Scoped to the caller's entity selector, as the list and every single-row
    read are: an id in another entity is dropped exactly as a nonexistent id
    is, so the export is no oracle for a sibling subsidiary's ids, and an
    all-out-of-scope selection is the same 404 as an all-missing one."""
    query = apply_entity_scope(select(Contract), Contract, entity_id).where(
        Contract.id.in_(body.ids)
    )
    result = await db.execute(query)
    contracts = result.scalars().all()
    if not contracts:
        raise HTTPException(status_code=404, detail="No contracts found")

    fieldnames = [
        "contract_number",
        "title",
        "vendor_name",
        "contract_type",
        "status",
        "currency",
        "total_value",
        "start_date",
        "end_date",
    ]
    output = io.StringIO()
    writer = csv.DictWriter(output, fieldnames=fieldnames)
    writer.writeheader()
    for c in contracts:
        vendor_name = await _vendor_name(db, c.vendor_id)
        writer.writerow(
            {
                "contract_number": csv_safe_cell(c.contract_number),
                "title": csv_safe_cell(c.title or ""),
                "vendor_name": csv_safe_cell(vendor_name or ""),
                "contract_type": str(c.contract_type),
                "status": str(c.status),
                "currency": c.currency,
                "total_value": str(c.total_value) if c.total_value is not None else "",
                "start_date": c.start_date.isoformat() if c.start_date else "",
                "end_date": c.end_date.isoformat() if c.end_date else "",
            }
        )
    return Response(
        content=output.getvalue(),
        media_type="text/csv",
        headers={"Content-Disposition": 'attachment; filename="contracts-export.csv"'},
    )


def _po_response(po: PurchaseOrder, contract_id: uuid.UUID) -> dict:
    return {
        "id": str(po.id),
        "po_number": po.po_number,
        "vendor_id": str(po.vendor_id) if po.vendor_id else None,
        "total": json_money(po.total),
        "currency": po.currency,
        "status": po.status,
        "contract_id": str(contract_id),
        "line_items": [
            {
                "id": str(li.id),
                "description": li.description,
                "quantity": float(li.quantity) if li.quantity is not None else None,
                "unit_price": json_money(li.unit_price),
                "total": json_money(li.total),
            }
            for li in po.line_items
        ],
        "created_at": po.created_at.isoformat() if po.created_at else "",
    }


def _line_amount(line: ContractLineItem, currency: str | None) -> Decimal | None:
    """What a contract line comes to: its stated total, else its quantity at
    its price, on the currency's grid. ``None`` when it states neither — a
    description, or a rate with no quantity. A line's total is optional, and one
    left blank used to count as nothing, so the PO understated what it ordered
    and drew too little of a not-to-exceed cap (decisions §1015)."""
    if line.total is not None:
        return line.total
    return priced_line_total(line.quantity, line.unit_price, currency)


async def _load_po(db: AsyncSession, *where) -> PurchaseOrder | None:
    return (
        await db.execute(
            select(PurchaseOrder).where(*where).options(selectinload(PurchaseOrder.line_items))
        )
    ).scalar_one_or_none()


@router.post(
    "/{contract_id}/create-po",
    status_code=status.HTTP_201_CREATED,
    responses=refusal_responses(
        {
            404: "No such contract.",
            409: "The contract cannot raise this purchase order, or the PO number is taken.",
        }
    ),
)
async def create_po_from_contract(
    contract_id: uuid.UUID,
    body: ContractCreatePORequest,
    response: Response,
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key", max_length=120),
    db: AsyncSession = Depends(get_tenant_db),
    user: User = Depends(require_roles(ROLE_ADMIN, ROLE_AP_MANAGER)),
    org_id: uuid.UUID = Depends(get_org_id),
    entity_id: uuid.UUID | None = Depends(get_entity_id),
):
    """Spin a Purchase Order out of a contract, auto-populated from its terms.

    Vendor, line items, and total are copied from the contract. ``po_number``
    defaults to ``PO-<contract_number>-<short>`` and ``total`` to the sum of
    the lines the PO carries (falling back to ``total_value`` when no lines are
    named); a line stating no total counts, and is copied, at its quantity times
    its price. The lines are
    the ones ``line_item_ids`` names, else every contract line — unless the
    body states ``total``, when an unnamed set is none (decisions §831). A
    named line not on this contract (or named twice) is 422
    ``contract_po_line_unknown``; named lines summing past the total are 422
    ``contract_po_lines_exceed_total``. Only
    draft / active contracts can spawn a PO. The PO names the contract
    (``contract_id``, migration 0162).

    All of it runs under the contract's row lock, so two submits serialize:

    * an ``Idempotency-Key`` already used on this contract answers **200 with
      the PO it made** (the form mints one key per opening, so a double click
      or a retried request is the same submission, not a second order) — when
      the request is the same one: a total (explicit or derived) or an
      explicit ``po_number`` that differs from that PO's is a 409
      ``contract_po_request_key_reused``;
    * an explicit ``po_number`` already drawn from this contract is a 409
      ``contract_po_number_taken``;
    * on a not-to-exceed contract, the live POs already drawn plus this one
      may not pass the cap (``contract_controls.contract_po_cap``), summed in
      the contract's currency only — a PO in any other is
      ``contract_po_cap_unmeasurable``, never converted.
    """
    await ensure_in_entity_scope(db, Contract, contract_id, entity_id, detail="Contract not found")
    contract = await _get_contract_or_404(db, contract_id, for_update=True)
    # The PO is in the contract's currency (decisions §824).
    refuse_places_beyond((("total", body.total),), contract.currency)

    explicit_number = (body.po_number or "").strip() or None
    # The line selection this request states (decisions §831): stored on the
    # PO beside its request key, so a replay is compared on it BEFORE any line
    # is resolved. A PO line keeps no link to the contract line it came from.
    if body.line_item_ids is not None:
        requested_lines = "ids:" + ",".join(sorted(str(i) for i in body.line_item_ids))
    elif body.total is None:
        requested_lines = "all"
    else:
        requested_lines = "none"

    request_key = (idempotency_key or "").strip() or None
    if request_key is not None:
        replayed = await _load_po(
            db,
            PurchaseOrder.contract_id == contract.id,
            PurchaseOrder.contract_request_key == request_key,
        )
        if replayed is not None:
            # A replay is the SAME request: its stated total, its line
            # selection and any number it names must be the PO's. A different
            # body under a reused key is a new order the caller believes it is
            # placing; answering 200 with the old PO would tell it that order
            # exists. A derived total is not restated (the lines it came from
            # may since have changed), so it is the selection that must match.
            # A PO made before migration 0186 recorded no selection; every
            # such request named no lines.
            if replayed.contract_request_lines is None:
                same_lines = body.line_item_ids is None
            else:
                same_lines = replayed.contract_request_lines == requested_lines
            _raise_if(
                contract_po_request_key_refusal(
                    replayed,
                    requested_total=replayed.total if body.total is None else body.total,
                    requested_number=explicit_number,
                    same_lines=same_lines,
                )
            )
            response.status_code = status.HTTP_200_OK
            return _po_response(replayed, contract.id)

    # The lines the PO carries (decisions §831): the ones the caller names;
    # with none named, every contract line when the total is derived from
    # them, and none when the caller states the total — a stated total is
    # not the contract's lines, and a PO's lines never state more than it.
    if body.line_item_ids is not None:
        by_id = {li.id: li for li in contract.line_items}
        chosen = []
        for line_id in body.line_item_ids:
            line = by_id.pop(line_id, None)
            if line is None:
                raise contract_po_line_unknown_refusal(line_id).http()
            chosen.append(line)
    elif body.total is None:
        chosen = list(contract.line_items)
    else:
        chosen = []
    # The contract's currency — its line items and `total_value`, which the
    # PO's figures are taken from, are denominated in it.
    currency = po_currency_code(contract.currency)
    amounts = {li.id: _line_amount(li, currency) for li in chosen}
    line_total = sum((a for a in amounts.values() if a is not None), Decimal(0))
    if body.total is not None:
        total = body.total
    elif body.line_item_ids is not None:
        # The named lines, never the whole contract's value: naming only a
        # credit line made a PO for all of it. A PO is never negative.
        total = max(line_total, Decimal(0))
    elif line_total > 0:
        total = line_total
    else:
        total = contract.total_value or Decimal(0)
    _raise_if(contract_po_lines_refusal(lines_total=line_total, total=total, currency=currency))

    _raise_if(contract_create_po_refusal(contract))

    if explicit_number is not None:
        taken = (
            await db.execute(
                select(PurchaseOrder.id).where(
                    PurchaseOrder.contract_id == contract.id,
                    PurchaseOrder.po_number == explicit_number,
                )
            )
        ).first()
        if taken is not None:
            raise contract_po_number_refusal(explicit_number).http()

    drawn = (
        await db.execute(
            select(PurchaseOrder.total, PurchaseOrder.currency).where(
                PurchaseOrder.contract_id == contract.id,
                PurchaseOrder.status.not_in(CANCELLED_PO_STATUSES),
            )
        )
    ).all()
    committed = sum((t for t, c in drawn if c == currency and currency is not None), Decimal(0))
    _raise_if(
        contract_po_cap_refusal(
            contract,
            currency=currency,
            committed=committed,
            committed_currencies={c for _, c in drawn},
            requested=total,
        )
    )

    po_number = explicit_number or f"PO-{contract.contract_number}-{uuid.uuid4().hex[:6]}"
    po = PurchaseOrder(
        po_number=po_number,
        vendor_id=contract.vendor_id,
        total=total,
        currency=currency,
        status="open",
        organization_id=org_id,
        entity_id=contract.entity_id,
        contract_id=contract.id,
        contract_request_key=request_key,
        contract_request_lines=requested_lines if request_key is not None else None,
    )
    for li in sorted(chosen, key=lambda x: x.line_number or 0):
        po.line_items.append(
            POLineItem(
                description=li.description,
                quantity=li.quantity,
                unit_price=li.unit_price,
                total=amounts[li.id],
                # The contract line's item code is the SKU snapshot (migration
                # 0111); a contract line has no catalog item behind it.
                sku=(li.item_code or "").strip() or None,
            )
        )
    db.add(po)
    await db.flush()

    await dispatch_audit(
        db,
        correlation_id=uuid.uuid4(),
        organization_id=org_id,
        actor_id=user.id,
        action="contract.po_created",
        entity_type="contract",
        entity_id=contract.id,
        details={"po_id": str(po.id), "po_number": po_number, "line_count": len(chosen)},
    )
    await db.commit()

    po = await _load_po(db, PurchaseOrder.id == po.id)
    return _po_response(po, contract.id)

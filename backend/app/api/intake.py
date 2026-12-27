"""Procurement / Requisitions — intake forms for non-PO spend.

Captures a non-PO spend ask (software, services, hardware, other) *before* a
vendor/PO exists, routes it for review, and — once approved — converts it into a
``PurchaseRequisition``. Broad-access (anyone in the org can raise an intake);
approve / reject / convert are the reviewers' (admin / ap_manager) actions.

Mirrors ``app/api/expenses.py``: ``get_tenant_db`` for tenant isolation,
``apply_entity_scope`` for multi-entity scoping, ``require_roles`` on every
route, ``dispatch_audit`` on every mutation, money ``Decimal`` end to end (the
response schema's ``MoneyAmount`` annotation makes the JSON-number hop at
serialisation time), and literal path segments declared before ``/{id}`` so they
aren't captured as a UUID. Convert-to-requisition is idempotent. See
``backend/docs/procurement-intake.md``.
"""

import uuid

from fastapi import APIRouter, Depends, HTTPException, Query, status
from fastapi.responses import Response
from sqlalchemy import false, func, or_, select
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
from app.api.held_by import held_by_entity_scope, held_by_ids
from app.api.openapi_refusals import refusal_responses
from app.api.pagination import PaginationParams, pagination_params
from app.api.refusals import refuse_places_after_edit, role_not_permitted
from app.models.organization import Organization
from app.models.procurement import (
    INTAKE_MATERIAL_EDIT_FIELDS,
    IntakeRequest,
    IntakeStatus,
    PurchaseRequisition,
)
from app.models.user import User
from app.schemas.intake import (
    IntakeActions,
    IntakeConvertRequest,
    IntakeConvertResponse,
    IntakeDecision,
    IntakeRequestCreate,
    IntakeRequestListResponse,
    IntakeRequestResponse,
    IntakeRequestSummaryResponse,
    IntakeRequestUpdate,
)
from app.services.audit_dispatch import dispatch_audit
from app.services.intake_service import (
    convert_intake_to_requisition,
    generate_request_number,
    requisition_number_for,
)
from app.services.procurement_controls import (
    intake_convert_refusal,
    intake_delete_refusal,
    intake_transition_refusal,
)
from app.services.requisition_service import record_material_editor
from app.services.segregation_holds import KIND_OPEN_INTAKE_REQUESTS
from app.services.vendor_matching import get_vendor_in_scope
from app.tenant import (
    apply_entity_scope,
    get_entity_id,
    get_tenant,
    get_tenant_db,
    get_write_entity_id,
)
from app.utils.search import ilike_contains

router = APIRouter(prefix="/intake", tags=["intake"])

# Fields a PATCH on an open intake may touch (status excluded — owned by the
# submit / approve / reject / cancel routes).
_INTAKE_UPDATABLE_FIELDS = (
    "title",
    "request_type",
    "description",
    "estimated_amount",
    "currency",
    "vendor_name",
    "form_data",
    "needed_by",
    "justification",
)


#: Who may raise / submit / cancel / reopen an intake (broad access).
INTAKE_AUTHOR_ROLES = (ROLE_ADMIN, ROLE_AP_MANAGER, ROLE_AP_CLERK, ROLE_CFO)
#: Who reviews one: approve, reject, convert-to-requisition.
INTAKE_REVIEW_ROLES = (ROLE_ADMIN, ROLE_AP_MANAGER)


def intake_action_refusals(intake: IntakeRequest, user: User) -> IntakeActions:
    """What submit, approve, reject, convert, cancel, reopen and delete would answer
    ``user`` for this intake — each a coded refusal or ``None`` (issue #575).
    Each is the endpoint's role predicate (``holds_any_role``, what
    ``require_roles`` enforces) followed by the gate it raises from
    (``services/procurement_controls``), so /intake reads the verdict instead
    of restating the status list and ``auth.isManager``."""

    def verdict(roles, gate):
        if not holds_any_role(user, roles):
            return role_not_permitted()
        refusal = gate()
        return refusal.verdict() if refusal is not None else None

    def move(target):
        return lambda: intake_transition_refusal(intake, target)

    return IntakeActions(
        submit=verdict(INTAKE_AUTHOR_ROLES, move(IntakeStatus.in_review)),
        approve=verdict(INTAKE_REVIEW_ROLES, move(IntakeStatus.approved)),
        reject=verdict(INTAKE_REVIEW_ROLES, move(IntakeStatus.rejected)),
        convert=verdict(INTAKE_REVIEW_ROLES, lambda: intake_convert_refusal(intake)),
        cancel=verdict(INTAKE_AUTHOR_ROLES, move(IntakeStatus.cancelled)),
        reopen=verdict(INTAKE_AUTHOR_ROLES, move(IntakeStatus.open)),
        delete=verdict(INTAKE_AUTHOR_ROLES, lambda: intake_delete_refusal(intake)),
    )


def _raise_if(refusal) -> None:
    if refusal is not None:
        raise refusal.http()


# ---------------------------------------------------------------------------
# Serialization
# ---------------------------------------------------------------------------


def _to_response(r: IntakeRequest, user: User) -> IntakeRequestResponse:
    """A row with the caller's verdicts — on every response, mutations
    included, so a row the page upserts keeps them."""
    return IntakeRequestResponse(
        id=str(r.id),
        request_number=r.request_number,
        title=r.title,
        request_type=str(r.request_type),
        requester_user_id=str(r.requester_user_id),
        description=r.description,
        estimated_amount=r.estimated_amount,
        currency=r.currency,
        vendor_name=r.vendor_name,
        vendor_id=str(r.vendor_id) if r.vendor_id else None,
        status=str(r.status),
        form_data=r.form_data,
        needed_by=r.needed_by.isoformat() if r.needed_by else None,
        justification=r.justification,
        converted_requisition_id=(
            str(r.converted_requisition_id) if r.converted_requisition_id else None
        ),
        converted_po_id=str(r.converted_po_id) if r.converted_po_id else None,
        created_at=r.created_at.isoformat() if r.created_at else "",
        updated_at=r.updated_at.isoformat() if r.updated_at else "",
        actions=intake_action_refusals(r, user),
    )


async def _resolve_vendor_id(
    db: AsyncSession,
    raw: str | None,
    *,
    org_id: uuid.UUID,
    entity_id: uuid.UUID | None,
) -> uuid.UUID | None:
    """Coerce + VALIDATE the optional ``vendor_id`` link. ``None`` clears it.

    ``vendor_id`` was the only cross-object link on this router that was stored
    verbatim: a well-formed but non-existent id reached the FK at flush and
    surfaced as a 500 for input the caller simply got wrong, and a *valid* id
    belonging to another subsidiary was accepted outright — riding through
    ``convert_intake_to_requisition`` onto the ``PurchaseRequisition`` and from
    there onto the ``PurchaseOrder``, so one subsidiary's spend was committed
    against another's supplier record (and its bank details). Entity isolation
    is a data-layer invariant, so it is enforced here, before the insert.

    404 on an unknown id — the same shape (and the same opaque body) as
    ``api/catalogs.py::_resolve_vendor_id`` and
    ``api/requisitions.py::_resolve_links``, so an out-of-entity id is
    indistinguishable from a missing one and the response can't enumerate a
    sibling subsidiary's vendors.

    Unstamped vendors (NULL ``entity_id``) stay selectable, for the reason
    ``services/vendor_matching._candidate_query`` documents: a NULL there means
    the row was never stamped with a subsidiary, not that it is private to one,
    and excluding it would silently push the buyer into creating a duplicate
    supplier record.
    """
    if not raw:
        return None
    try:
        vendor_uuid = uuid.UUID(raw)
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid vendor_id")
    await get_vendor_in_scope(db, vendor_uuid, org_id=org_id, entity_id=entity_id)
    return vendor_uuid


async def _get_intake_or_404(
    db: AsyncSession,
    intake_id: uuid.UUID,
    entity_id: uuid.UUID | None,
    *,
    for_update: bool = False,
) -> IntakeRequest:
    """Resolve one intake request within the caller's selected entity, or 404.

    Every by-id route (read, edit, delete, each state-machine action and the
    conversion) goes through here, so the `X-Entity-ID` selector the list
    honours also gates which row a subsidiary-scoped caller can read or move.
    An out-of-scope id is the SAME 404 as a missing one (the
    ``api/purchase_orders._get_scoped_po`` shape); the consolidated view
    (``entity_id is None``) reaches every row.
    """
    stmt = apply_entity_scope(
        select(IntakeRequest)
        .where(IntakeRequest.id == intake_id)
        .execution_options(populate_existing=True),
        IntakeRequest,
        entity_id,
    )
    # Every route that WRITES an intake locks its row (`for_update=True`): each
    # reads the row, decides on the status it read, then writes, so unlocked two
    # converts both create a requisition, and a reject / cancel / reopen racing a
    # convert overwrites `converted`. Locked, the second request waits and
    # re-reads the committed row (`populate_existing` above makes the re-read win
    # over the identity map), the `requisitions._get_or_404` shape (decisions §650).
    if for_update:
        stmt = stmt.with_for_update(of=IntakeRequest)
    intake = (await db.execute(stmt)).scalar_one_or_none()
    if not intake:
        raise HTTPException(status_code=404, detail="Intake request not found")
    return intake


# ---------------------------------------------------------------------------
# List + create
# ---------------------------------------------------------------------------


def _intake_list_filters(
    query,
    *,
    status_filter: str | None,
    request_type: str | None,
    search: str | None,
    only_ids: set[uuid.UUID] | None = None,
):
    """Apply the intake-list ``status`` / ``type`` / free-text filters.

    Shared by ``GET /api/intake`` and ``GET /api/intake/summary`` so the KPI
    rollup can never describe a different set than the rows it sits above.
    Entity scope is applied by the caller. ``only_ids`` narrows to the
    requests holding a person's removal (``held_by``, ``api/held_by``,
    decisions §820); an empty set matches nothing.
    """
    if only_ids is not None:
        query = query.where(IntakeRequest.id.in_(only_ids)) if only_ids else query.where(false())
    if status_filter:
        query = query.where(IntakeRequest.status == status_filter)
    if request_type:
        query = query.where(IntakeRequest.request_type == request_type)
    if search and search.strip():
        term = search.strip()
        query = query.where(
            or_(
                ilike_contains(IntakeRequest.request_number, term),
                ilike_contains(IntakeRequest.title, term),
                ilike_contains(IntakeRequest.vendor_name, term),
            )
        )
    return query


@router.get("", response_model=IntakeRequestListResponse)
async def list_intake(
    db: AsyncSession = Depends(get_tenant_db),
    user: User = Depends(require_roles(ROLE_ADMIN, ROLE_AP_MANAGER, ROLE_AP_CLERK, ROLE_CFO)),
    status_filter: str | None = Query(None, alias="status"),
    request_type: str | None = Query(None, alias="type"),
    search: str | None = Query(None),
    held_by: uuid.UUID | None = None,
    pagination: PaginationParams = Depends(pagination_params),
    entity_id: uuid.UUID | None = Depends(get_entity_id),
    org: Organization = Depends(get_tenant),
):
    # The refusal counted the whole workspace (decisions §819, §820).
    entity_id = held_by_entity_scope(held_by, entity_id)
    base = _intake_list_filters(
        apply_entity_scope(select(IntakeRequest), IntakeRequest, entity_id),
        status_filter=status_filter,
        request_type=request_type,
        search=search,
        only_ids=await held_by_ids(held_by, KIND_OPEN_INTAKE_REQUESTS, user, org),
    )

    total = int((await db.execute(select(func.count()).select_from(base.subquery()))).scalar() or 0)
    paged = (
        base.order_by(IntakeRequest.created_at.desc(), IntakeRequest.id.desc())
        .offset(pagination.offset)
        .limit(pagination.limit)
    )
    rows = (await db.execute(paged)).scalars().all()
    return IntakeRequestListResponse(
        items=[_to_response(r, user) for r in rows],
        total=total,
        page=pagination.page,
        page_size=pagination.page_size,
    )


# Literal `/summary` declared BEFORE `/{intake_id}` so it isn't captured as a
# {intake_id} UUID.
@router.get("/summary", response_model=IntakeRequestSummaryResponse)
async def intake_summary(
    db: AsyncSession = Depends(get_tenant_db),
    user: User = Depends(require_roles(ROLE_ADMIN, ROLE_AP_MANAGER, ROLE_AP_CLERK, ROLE_CFO)),
    status_filter: str | None = Query(None, alias="status"),
    request_type: str | None = Query(None, alias="type"),
    search: str | None = Query(None),
    held_by: uuid.UUID | None = None,
    entity_id: uuid.UUID | None = Depends(get_entity_id),
    org: Organization = Depends(get_tenant),
):
    """Whole-set status counts for the intake KPI row.

    Takes the SAME filters as ``GET /api/intake`` through the shared
    ``_intake_list_filters``. The page's ``openCount`` / ``reviewCount``
    filtered the LOADED page for ``open`` / ``in_review`` while the "Requests"
    card beside them showed the server's whole-set ``total``.
    """
    entity_id = held_by_entity_scope(held_by, entity_id)
    status_rows = (
        await db.execute(
            _intake_list_filters(
                apply_entity_scope(
                    select(IntakeRequest.status, func.count()).select_from(IntakeRequest),
                    IntakeRequest,
                    entity_id,
                ),
                status_filter=status_filter,
                request_type=request_type,
                search=search,
                only_ids=await held_by_ids(held_by, KIND_OPEN_INTAKE_REQUESTS, user, org),
            ).group_by(IntakeRequest.status)
        )
    ).all()
    by_status = {str(s): int(n) for s, n in status_rows}
    return IntakeRequestSummaryResponse(total=sum(by_status.values()), by_status=by_status)


@router.post(
    "",
    response_model=IntakeRequestResponse,
    status_code=status.HTTP_201_CREATED,
    responses=refusal_responses({400: "Malformed vendor_id.", 404: "No such vendor."}),
)
async def create_intake(
    body: IntakeRequestCreate,
    db: AsyncSession = Depends(get_tenant_db),
    user: User = Depends(require_roles(ROLE_ADMIN, ROLE_AP_MANAGER, ROLE_AP_CLERK, ROLE_CFO)),
    org_id: uuid.UUID = Depends(get_org_id),
    entity_id: uuid.UUID = Depends(get_write_entity_id),
):
    vendor_uuid = await _resolve_vendor_id(db, body.vendor_id, org_id=org_id, entity_id=entity_id)

    # The requester is always the authenticated caller — an intake can't be
    # raised on someone else's behalf, and the body field is ignored for safety
    # (`POST /api/requisitions` and `expense_preapprovals` both already do this).
    # `convert_intake_to_requisition` copies this id verbatim onto the
    # PurchaseRequisition, where it becomes the value `approve` checks
    # segregation of duties against — so accepting it from the creator let one
    # user raise an intake "for" an arbitrary uuid, convert it, and approve the
    # resulting requisition themselves.
    requester_uuid = user.id

    request_number = body.request_number or await generate_request_number(db)

    intake = IntakeRequest(
        request_number=request_number,
        title=body.title,
        request_type=body.request_type,
        requester_user_id=requester_uuid,
        description=body.description,
        estimated_amount=body.estimated_amount,
        currency=body.currency,
        vendor_name=body.vendor_name,
        vendor_id=vendor_uuid,
        status=IntakeStatus.open,
        form_data=body.form_data,
        needed_by=body.needed_by,
        justification=body.justification,
        organization_id=org_id,
        entity_id=entity_id,
    )
    db.add(intake)
    await db.flush()

    await dispatch_audit(
        db,
        correlation_id=uuid.uuid4(),
        organization_id=org_id,
        actor_id=user.id,
        action="intake.created",
        entity_type="intake_request",
        entity_id=intake.id,
        details={"request_number": intake.request_number, "type": str(intake.request_type)},
    )
    await db.commit()
    fresh = await _get_intake_or_404(db, intake.id, entity_id)
    return _to_response(fresh, user)


# ---------------------------------------------------------------------------
# Get / patch / delete
# ---------------------------------------------------------------------------


@router.get(
    "/{intake_id}",
    response_model=IntakeRequestResponse,
    responses=refusal_responses({404: "No such intake request."}),
)
async def get_intake(
    intake_id: uuid.UUID,
    db: AsyncSession = Depends(get_tenant_db),
    user: User = Depends(require_roles(ROLE_ADMIN, ROLE_AP_MANAGER, ROLE_AP_CLERK, ROLE_CFO)),
    entity_id: uuid.UUID | None = Depends(get_entity_id),
):
    return _to_response(await _get_intake_or_404(db, intake_id, entity_id), user)


@router.patch(
    "/{intake_id}",
    response_model=IntakeRequestResponse,
    responses=refusal_responses(
        {400: "Malformed vendor_id.", 404: "No such intake request or vendor."}
    ),
)
async def update_intake(
    intake_id: uuid.UUID,
    body: IntakeRequestUpdate,
    db: AsyncSession = Depends(get_tenant_db),
    user: User = Depends(require_roles(ROLE_ADMIN, ROLE_AP_MANAGER, ROLE_AP_CLERK, ROLE_CFO)),
    org_id: uuid.UUID = Depends(get_org_id),
    entity_id: uuid.UUID | None = Depends(get_entity_id),
):
    """Edit an intake. Only allowed while it is ``open`` — once it's in review or
    decided, the questionnaire is frozen (a 422 otherwise)."""
    intake = await _get_intake_or_404(db, intake_id, entity_id, for_update=True)
    if intake.status != IntakeStatus.open:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=f"Cannot edit an intake in '{intake.status}' state",
        )

    payload = body.model_dump(exclude_unset=True)
    # The estimate is held to the currency the intake will have after this
    # edit (decisions §836).
    refuse_places_after_edit(intake, payload, ("estimated_amount",))

    # vendor_id needs UUID coercion; handle it explicitly. It is named in the
    # audit row only when it actually moves — recording mere presence claimed a
    # vendor change on every full-form save, and dropped `vendor_id` from the
    # row whenever another field changed in the same save (#575).
    changed: list[str] = []
    if "vendor_id" in payload:
        # Re-pointing the vendor is validated exactly like setting it on create
        # — against the INTAKE's own entity, not the caller's selector, so a
        # PATCH can't smuggle in a sibling subsidiary's supplier.
        new_vendor = await _resolve_vendor_id(
            db, payload.pop("vendor_id"), org_id=org_id, entity_id=intake.entity_id
        )
        if intake.vendor_id != new_vendor:
            intake.vendor_id = new_vendor
            changed.append("vendor_id")

    for field in _INTAKE_UPDATABLE_FIELDS:
        if field in payload and getattr(intake, field) != payload[field]:
            setattr(intake, field, payload[field])
            changed.append(field)

    # Segregation of duties: a non-requester who changed a term convert copies
    # into spend (`INTAKE_MATERIAL_EDIT_FIELDS`) joins the intake's editor set;
    # convert carries it onto the requisition, whose approve refuses it
    # (migration 0159). Keyed off `changed`, so a re-sent value implicates
    # nobody; the helper skips the requester.
    material = sorted(INTAKE_MATERIAL_EDIT_FIELDS & set(changed))
    if material:
        record_material_editor(intake, user.id)

    if changed:
        await dispatch_audit(
            db,
            correlation_id=uuid.uuid4(),
            organization_id=org_id,
            actor_id=user.id,
            action="intake.updated",
            entity_type="intake_request",
            entity_id=intake.id,
            details={"fields": changed, "material": material},
        )
    await db.commit()
    fresh = await _get_intake_or_404(db, intake.id, entity_id)
    return _to_response(fresh, user)


@router.delete(
    "/{intake_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    responses=refusal_responses(
        {404: "No such intake request.", 409: "The request's status does not allow deleting it."}
    ),
)
async def delete_intake(
    intake_id: uuid.UUID,
    db: AsyncSession = Depends(get_tenant_db),
    user: User = Depends(require_roles(*INTAKE_AUTHOR_ROLES)),
    org_id: uuid.UUID = Depends(get_org_id),
    entity_id: uuid.UUID | None = Depends(get_entity_id),
):
    intake = await _get_intake_or_404(db, intake_id, entity_id, for_update=True)
    # A converted intake is a record of spend that now EXISTS downstream — a
    # `PurchaseRequisition` (and, through it, a `PurchaseOrder`). Deleting it
    # destroys the only link between the ask and the commitment it produced,
    # and the FK it holds means the attempt lands as a 500 or leaves the
    # requisition orphaned rather than saying so. Refused the way
    # `DELETE /api/recurring/{id}` refuses a template that has already
    # generated invoices: 409 (`procurement_controls.intake_delete_refusal`).
    #
    # This is also what keeps the conversion route's idempotency real. Its
    # "dangling link — fall through and rebuild" branch exists for a
    # requisition that vanished; with delete refused at both ends, an intake
    # can never be re-converted into a SECOND requisition for the same ask.
    _raise_if(intake_delete_refusal(intake))
    await dispatch_audit(
        db,
        correlation_id=uuid.uuid4(),
        organization_id=org_id,
        actor_id=user.id,
        action="intake.deleted",
        entity_type="intake_request",
        entity_id=intake.id,
        details={"request_number": intake.request_number},
    )
    await db.delete(intake)
    await db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


# ---------------------------------------------------------------------------
# Status transitions — submit / approve / reject / cancel
#
# Allowed source→target moves are declared in ``intake_service.VALID_TRANSITIONS``;
# an invalid source status is a 422 (never a silent no-op). Submit + cancel are
# broad-access (the requester drives them); approve + reject are reviewer-only
# (admin / ap_manager). Every transition is audited.
# ---------------------------------------------------------------------------


@router.post(
    "/{intake_id}/submit",
    response_model=IntakeRequestResponse,
    responses=refusal_responses({404: "No such intake request."}),
)
async def submit_intake(
    intake_id: uuid.UUID,
    db: AsyncSession = Depends(get_tenant_db),
    user: User = Depends(require_roles(*INTAKE_AUTHOR_ROLES)),
    org_id: uuid.UUID = Depends(get_org_id),
    entity_id: uuid.UUID | None = Depends(get_entity_id),
):
    """Submit an open intake for review: ``open → in_review``."""
    intake = await _get_intake_or_404(db, intake_id, entity_id, for_update=True)
    _raise_if(intake_transition_refusal(intake, IntakeStatus.in_review))
    intake.status = IntakeStatus.in_review
    await dispatch_audit(
        db,
        correlation_id=uuid.uuid4(),
        organization_id=org_id,
        actor_id=user.id,
        action="intake.submitted",
        entity_type="intake_request",
        entity_id=intake.id,
        details={"request_number": intake.request_number},
    )
    await db.commit()
    fresh = await _get_intake_or_404(db, intake.id, entity_id)
    return _to_response(fresh, user)


@router.post(
    "/{intake_id}/approve",
    response_model=IntakeRequestResponse,
    responses=refusal_responses({404: "No such intake request."}),
)
async def approve_intake(
    intake_id: uuid.UUID,
    body: IntakeDecision | None = None,
    db: AsyncSession = Depends(get_tenant_db),
    user: User = Depends(require_roles(*INTAKE_REVIEW_ROLES)),
    org_id: uuid.UUID = Depends(get_org_id),
    entity_id: uuid.UUID | None = Depends(get_entity_id),
):
    """Approve an intake under review: ``in_review → approved``."""
    intake = await _get_intake_or_404(db, intake_id, entity_id, for_update=True)
    _raise_if(intake_transition_refusal(intake, IntakeStatus.approved))
    intake.status = IntakeStatus.approved
    await dispatch_audit(
        db,
        correlation_id=uuid.uuid4(),
        organization_id=org_id,
        actor_id=user.id,
        action="intake.approved",
        entity_type="intake_request",
        entity_id=intake.id,
        details={"reason": body.reason} if body and body.reason else None,
    )
    await db.commit()
    fresh = await _get_intake_or_404(db, intake.id, entity_id)
    return _to_response(fresh, user)


@router.post(
    "/{intake_id}/reject",
    response_model=IntakeRequestResponse,
    responses=refusal_responses({404: "No such intake request."}),
)
async def reject_intake(
    intake_id: uuid.UUID,
    body: IntakeDecision | None = None,
    db: AsyncSession = Depends(get_tenant_db),
    user: User = Depends(require_roles(*INTAKE_REVIEW_ROLES)),
    org_id: uuid.UUID = Depends(get_org_id),
    entity_id: uuid.UUID | None = Depends(get_entity_id),
):
    """Reject an intake under review: ``in_review → rejected``.

    The rejection reason (when present) is stamped into ``form_data`` under
    ``review_reason`` so it survives on the row, and recorded in the audit."""
    intake = await _get_intake_or_404(db, intake_id, entity_id, for_update=True)
    _raise_if(intake_transition_refusal(intake, IntakeStatus.rejected))
    intake.status = IntakeStatus.rejected
    if body and body.reason:
        merged = dict(intake.form_data or {})
        merged["review_reason"] = body.reason
        intake.form_data = merged
    await dispatch_audit(
        db,
        correlation_id=uuid.uuid4(),
        organization_id=org_id,
        actor_id=user.id,
        action="intake.rejected",
        entity_type="intake_request",
        entity_id=intake.id,
        details={"reason": body.reason} if body and body.reason else None,
    )
    await db.commit()
    fresh = await _get_intake_or_404(db, intake.id, entity_id)
    return _to_response(fresh, user)


@router.post(
    "/{intake_id}/cancel",
    response_model=IntakeRequestResponse,
    responses=refusal_responses({404: "No such intake request."}),
)
async def cancel_intake(
    intake_id: uuid.UUID,
    body: IntakeDecision | None = None,
    db: AsyncSession = Depends(get_tenant_db),
    user: User = Depends(require_roles(*INTAKE_AUTHOR_ROLES)),
    org_id: uuid.UUID = Depends(get_org_id),
    entity_id: uuid.UUID | None = Depends(get_entity_id),
):
    """Cancel an intake: ``open | in_review | approved → cancelled``."""
    intake = await _get_intake_or_404(db, intake_id, entity_id, for_update=True)
    _raise_if(intake_transition_refusal(intake, IntakeStatus.cancelled))
    intake.status = IntakeStatus.cancelled
    await dispatch_audit(
        db,
        correlation_id=uuid.uuid4(),
        organization_id=org_id,
        actor_id=user.id,
        action="intake.cancelled",
        entity_type="intake_request",
        entity_id=intake.id,
        details={"reason": body.reason} if body and body.reason else None,
    )
    await db.commit()
    fresh = await _get_intake_or_404(db, intake.id, entity_id)
    return _to_response(fresh, user)


@router.post(
    "/{intake_id}/reopen",
    response_model=IntakeRequestResponse,
    responses=refusal_responses({404: "No such intake request."}),
)
async def reopen_intake(
    intake_id: uuid.UUID,
    db: AsyncSession = Depends(get_tenant_db),
    user: User = Depends(require_roles(*INTAKE_AUTHOR_ROLES)),
    org_id: uuid.UUID = Depends(get_org_id),
    entity_id: uuid.UUID | None = Depends(get_entity_id),
):
    """Reopen a rejected intake for rework: ``rejected -> open``.

    ``VALID_TRANSITIONS`` has always declared this edge and the lifecycle
    diagram has always documented it, but no route performed it — which left a
    rejected intake permanently stranded. From ``rejected`` nothing else moves:
    ``submit`` wants ``open``, ``cancel`` is not reachable from ``rejected``,
    and ``PATCH`` is open-only. The requester's only recourse was to DELETE the
    row and re-key the ask, losing the request number, the reviewer's reason
    (``form_data.review_reason``), and the link between the two attempts in the
    audit trail.

    The reviewer's reason is deliberately left on ``form_data`` — it is the
    brief for the rework, and a later rejection overwrites it.
    """
    intake = await _get_intake_or_404(db, intake_id, entity_id, for_update=True)
    _raise_if(intake_transition_refusal(intake, IntakeStatus.open))
    intake.status = IntakeStatus.open
    await dispatch_audit(
        db,
        correlation_id=uuid.uuid4(),
        organization_id=org_id,
        actor_id=user.id,
        action="intake.reopened",
        entity_type="intake_request",
        entity_id=intake.id,
        details={"request_number": intake.request_number},
    )
    await db.commit()
    fresh = await _get_intake_or_404(db, intake.id, entity_id)
    return _to_response(fresh, user)


# ---------------------------------------------------------------------------
# Convert to requisition — only when approved; idempotent.
# ---------------------------------------------------------------------------


@router.post(
    "/{intake_id}/convert-to-requisition",
    response_model=IntakeConvertResponse,
    responses=refusal_responses({404: "No such intake request."}),
)
async def convert_to_requisition(
    intake_id: uuid.UUID,
    body: IntakeConvertRequest | None = None,
    db: AsyncSession = Depends(get_tenant_db),
    user: User = Depends(require_roles(*INTAKE_REVIEW_ROLES)),
    org_id: uuid.UUID = Depends(get_org_id),
    entity_id: uuid.UUID | None = Depends(get_entity_id),
):
    """Convert an approved intake into a ``PurchaseRequisition``.

    Idempotent: if the intake has already been converted, the existing
    requisition is returned (``created=False``) without creating a second one —
    a second click can't double-spend. Only an ``approved`` (or already
    ``converted``) intake may be converted; any other status is a 422.
    """
    intake = await _get_intake_or_404(db, intake_id, entity_id, for_update=True)

    # Idempotent replay — already converted → return the existing requisition.
    if intake.converted_requisition_id is not None:
        existing = (
            await db.execute(
                select(PurchaseRequisition).where(
                    PurchaseRequisition.id == intake.converted_requisition_id
                )
            )
        ).scalar_one_or_none()
        if existing is not None:
            return IntakeConvertResponse(
                intake=_to_response(intake, user),
                requisition_id=str(existing.id),
                requisition_number=existing.requisition_number,
                created=False,
            )
        # The link is dangling (requisition deleted) — fall through and rebuild.

    _raise_if(intake_convert_refusal(intake))

    # Reuse the intake's own number to seed a stable, related requisition number.
    requisition_number = requisition_number_for(intake.request_number)
    requisition = await convert_intake_to_requisition(
        db,
        intake=intake,
        organization_id=org_id,
        requester_user_id=intake.requester_user_id,
        requisition_number=requisition_number,
        department=body.department if body else None,
        needed_by=body.needed_by if body else None,
    )

    intake.status = IntakeStatus.converted
    intake.converted_requisition_id = requisition.id

    await dispatch_audit(
        db,
        correlation_id=uuid.uuid4(),
        organization_id=org_id,
        actor_id=user.id,
        action="intake.converted_to_requisition",
        entity_type="intake_request",
        entity_id=intake.id,
        details={
            "requisition_id": str(requisition.id),
            "requisition_number": requisition.requisition_number,
        },
    )
    await db.commit()
    fresh = await _get_intake_or_404(db, intake.id, entity_id)
    return IntakeConvertResponse(
        intake=_to_response(fresh, user),
        requisition_id=str(requisition.id),
        requisition_number=requisition.requisition_number,
        created=True,
    )

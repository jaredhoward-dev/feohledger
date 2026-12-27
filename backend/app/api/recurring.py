"""Recurring / subscription invoice template endpoints.

CRUD + lifecycle (pause / resume / end) for
:class:`~app.models.recurring_invoice.RecurringInvoiceTemplate`, plus the
manual ``generate-now`` (idempotent), a projected upcoming schedule, and the
generated-invoice history.

All money is ``Decimal`` end-to-end; every mutation is RBAC-gated and writes an
audit row; reads are entity-scoped (multi-entity). The scheduling /
generation / variance math is shared verbatim with the background sweep via
``app.services.recurring_invoices``. See ``backend/docs/recurring-invoices.md``.
"""

from __future__ import annotations

import json
import uuid
from collections.abc import Awaitable, Callable
from datetime import date, timedelta
from decimal import ROUND_HALF_UP, Decimal

from fastapi import APIRouter, Depends, HTTPException, Query, Response, status
from sqlalchemy import case, false, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import (
    ROLE_ADMIN,
    ROLE_AP_CLERK,
    ROLE_AP_MANAGER,
    ROLE_CFO,
    get_org_id,
    require_roles,
)
from app.api.held_by import held_by_entity_scope, held_by_ids
from app.api.openapi_refusals import refusal_responses
from app.api.pagination import MAX_PAGE
from app.api.refusals import coded_refusal, refuse_places_after_edit
from app.models.invoice import Invoice
from app.models.organization import Organization
from app.models.recurring_invoice import (
    STATUS_ACTIVE,
    STATUS_ENDED,
    STATUS_PAUSED,
    RecurringInvoiceTemplate,
)
from app.models.user import User
from app.schemas.recurring_invoice import (
    GeneratedHistoryResponse,
    GeneratedInvoiceItem,
    RecurringCurrencyTotal,
    RecurringResumeRequest,
    RecurringTemplateCreate,
    RecurringTemplateListResponse,
    RecurringTemplateResponse,
    RecurringTemplateSummaryResponse,
    RecurringTemplateUpdate,
    ScheduleOccurrence,
    UpcomingScheduleResponse,
)
from app.services import recurring_invoices as svc
from app.services.audit_dispatch import dispatch_audit
from app.services.gl_chart import gl_code_off_chart, refuse_gl_codes_outside_chart
from app.services.outside_answers import (
    NOTHING_ASKED,
    OUTSIDE_ASK_ATTEMPTS,
    OutsideAnswerOutdated,
    OutsideAnswers,
)
from app.services.segregation_holds import KIND_RECURRING_TEMPLATES
from app.services.vendor_matching import get_vendor_in_scope
from app.tenant import (
    apply_entity_scope,
    get_entity_id,
    get_tenant,
    get_tenant_db,
    get_write_entity_id,
)
from app.utils.dates import utc_today
from app.utils.search import ilike_contains

router = APIRouter(prefix="/recurring", tags=["recurring"])

_READ_ROLES = (ROLE_ADMIN, ROLE_AP_MANAGER, ROLE_AP_CLERK, ROLE_CFO)
_WRITE_ROLES = (ROLE_ADMIN, ROLE_AP_MANAGER)

# Fields whose change re-anchors `next_run_on` for an active template.
_SCHEDULE_FIELDS = {"cadence", "day_of_period", "start_date"}


# --------------------------------------------------------------------------- #
# Helpers
# --------------------------------------------------------------------------- #


def _parse_vendor_id(value: str | None) -> uuid.UUID | None:
    if not value:
        return None
    try:
        return uuid.UUID(value)
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid vendor_id")


async def _linked_vendor_name(
    db: AsyncSession,
    vendor_id: uuid.UUID | None,
    *,
    org_id: uuid.UUID,
    entity_id: uuid.UUID | None,
) -> str | None:
    """The name of the vendor a template in ``entity_id`` may be billed from,
    else the opaque 404 of ``get_vendor_in_scope``.

    ``entity_id`` is the TEMPLATE's entity, not the caller's selector: every
    invoice it raises lands there and pays this vendor (decisions §1017).
    """
    if vendor_id is None:
        return None
    vendor = await get_vendor_in_scope(
        db, vendor_id, org_id=org_id, entity_id=entity_id, row_entity=True
    )
    return vendor.name


async def _get_scoped(
    db: AsyncSession,
    template_id: uuid.UUID,
    entity_id: uuid.UUID | None,
    *,
    for_update: bool = False,
) -> RecurringInvoiceTemplate:
    """One template, or 404. Every write passes ``for_update=True`` on its first
    read: each decides from the row (its status, its cursor, the editor set it
    adds to), and an unlocked read let two writes undo each other (§1017)."""
    q = apply_entity_scope(
        select(RecurringInvoiceTemplate).where(RecurringInvoiceTemplate.id == template_id),
        RecurringInvoiceTemplate,
        entity_id,
    )
    if for_update:
        q = q.with_for_update()
    template = (await db.execute(q)).scalar_one_or_none()
    if template is None:
        raise HTTPException(status_code=404, detail="Recurring template not found")
    return template


def _seed_next_run_on(template: RecurringInvoiceTemplate, *, after: date) -> None:
    """(Re)compute and stamp ``next_run_on`` from the template's own fields.

    A re-seed from today (resume, a new cadence, an end-date extension
    reviving an exhausted cursor) lands ON today when today is a run day — and
    that period may already have been generated (by the sweep or
    `generate-now`). The cursor must point at the first period still owed, so
    a candidate in the last generated period steps one period forward.
    Generation only ever covers the current-or-earlier period, so equality is
    the only overlap. A schedule edit may seed from an owed period before
    today; one already raised by then is the sweep's no-op.
    """
    candidate = svc.compute_next_run_on(
        template.cadence,
        template.day_of_period,
        after=after,
        start_date=template.start_date,
        end_date=template.end_date,
    )
    if (
        candidate is not None
        and template.last_period_key is not None
        and svc.period_key_for(template.cadence, candidate) == template.last_period_key
    ):
        candidate = svc.compute_next_run_on(
            template.cadence,
            template.day_of_period,
            after=candidate + timedelta(days=1),
            start_date=template.start_date,
            end_date=template.end_date,
        )
    template.next_run_on = candidate


def _off_chart_clause():
    """Is this template's ``gl_account`` one its entity's chart would refuse
    today? Correlated to the enclosing ``RecurringInvoiceTemplate`` row."""
    t = RecurringInvoiceTemplate
    return gl_code_off_chart(t.gl_account, t.entity_id, t.organization_id)


async def _respond(
    db: AsyncSession, template: RecurringInvoiceTemplate
) -> RecurringTemplateResponse:
    """One template's response, with ``gl_account_off_chart`` read the same way
    the list reads it — so a row the page replaces in place after an edit or a
    lifecycle action keeps (or loses) its flag exactly as a reload would."""
    off_chart = bool(
        (
            await db.execute(
                select(_off_chart_clause()).where(RecurringInvoiceTemplate.id == template.id)
            )
        ).scalar()
    )
    return RecurringTemplateResponse.from_db(template, gl_account_off_chart=off_chart)


# --------------------------------------------------------------------------- #
# List / create / detail
# --------------------------------------------------------------------------- #


def _recurring_list_filters(
    query,
    *,
    status_filter: str | None,
    vendor_id: uuid.UUID | None,
    search: str | None,
    gl_off_chart: bool = False,
    only_ids: set[uuid.UUID] | None = None,
):
    """Apply the recurring-template ``status`` / ``vendor_id`` / free-text /
    ``gl_off_chart`` filters to ``query``.

    Shared by ``GET /api/recurring`` and ``GET /api/recurring/summary`` so the
    KPI rollup can never describe a different set than the rows it sits above.
    Entity scope is applied by the caller.
    """
    if status_filter:
        query = query.where(RecurringInvoiceTemplate.status == status_filter)
    if vendor_id:
        query = query.where(RecurringInvoiceTemplate.vendor_id == vendor_id)
    if search and search.strip():
        term = search.strip()
        query = query.where(
            or_(
                ilike_contains(RecurringInvoiceTemplate.name, term),
                ilike_contains(RecurringInvoiceTemplate.vendor_name, term),
            )
        )
    if gl_off_chart:
        query = query.where(_off_chart_clause())
    # `held_by`'s templates holding a person's removal (`api/held_by`,
    # decisions §819); an empty set matches nothing.
    if only_ids is not None:
        query = (
            query.where(RecurringInvoiceTemplate.id.in_(only_ids))
            if only_ids
            else query.where(false())
        )
    return query


@router.get("", response_model=RecurringTemplateListResponse)
async def list_templates(
    status_filter: str | None = Query(None, alias="status"),
    vendor_id: uuid.UUID | None = None,
    search: str | None = None,
    gl_off_chart: bool = Query(
        False,
        description="Only templates whose GL code the chart no longer accepts",
    ),
    held_by: uuid.UUID | None = None,
    page: int = Query(1, ge=1, le=MAX_PAGE),
    page_size: int = Query(20, ge=1, le=100),
    db: AsyncSession = Depends(get_tenant_db),
    org: Organization = Depends(get_tenant),
    user: User = Depends(require_roles(*_READ_ROLES)),
    entity_id: uuid.UUID | None = Depends(get_entity_id),
):
    # The refusal counted the whole workspace (decisions §819).
    entity_id = held_by_entity_scope(held_by, entity_id)
    held = await held_by_ids(held_by, KIND_RECURRING_TEMPLATES, user, org)
    query = _recurring_list_filters(
        apply_entity_scope(select(RecurringInvoiceTemplate), RecurringInvoiceTemplate, entity_id),
        status_filter=status_filter,
        vendor_id=vendor_id,
        search=search,
        gl_off_chart=gl_off_chart,
        only_ids=held,
    )

    total = (await db.execute(select(func.count()).select_from(query.subquery()))).scalar() or 0
    query = (
        query.add_columns(_off_chart_clause().label("gl_off_chart"))
        .order_by(RecurringInvoiceTemplate.created_at.desc(), RecurringInvoiceTemplate.id.desc())
        .offset((page - 1) * page_size)
        .limit(page_size)
    )
    rows = (await db.execute(query)).all()
    return RecurringTemplateListResponse(
        items=[
            RecurringTemplateResponse.from_db(t, gl_account_off_chart=bool(off)) for t, off in rows
        ],
        total=total,
        page=page,
        page_size=page_size,
    )


# Literal `/summary` declared BEFORE `/{template_id}` so it isn't captured as a
# {template_id} UUID.
@router.get("/summary", response_model=RecurringTemplateSummaryResponse)
async def template_summary(
    status_filter: str | None = Query(None, alias="status"),
    vendor_id: uuid.UUID | None = None,
    search: str | None = None,
    gl_off_chart: bool = False,
    held_by: uuid.UUID | None = None,
    db: AsyncSession = Depends(get_tenant_db),
    org: Organization = Depends(get_tenant),
    user: User = Depends(require_roles(*_READ_ROLES)),
    entity_id: uuid.UUID | None = Depends(get_entity_id),
):
    """Whole-set status counts + per-currency monthly-equivalent recurring spend
    + the soonest upcoming run.

    Takes the SAME filters as ``GET /api/recurring`` through the shared
    ``_recurring_list_filters``. The page derived ``activeCount`` /
    ``soonestNextRun`` / ``monthlyRecurringTotal`` from the LOADED page and did
    the cadence-normalisation division in float. Here each template's monthly
    figure is an exact Postgres numeric (``amount`` / {1, 3, 12}); those exact
    quotients are summed per currency and the SUM is quantised once to 2dp
    (``ROUND_HALF_UP``) — never across currencies, and never rounded per
    template. Rounding first would drop up to half a cent per row: three
    100.00 annual templates are 25.00 a month, not 3 x 8.33 = 24.99.
    """
    # The refusal counted the whole workspace (decisions §819).
    entity_id = held_by_entity_scope(held_by, entity_id)
    tmpl = RecurringInvoiceTemplate
    held = await held_by_ids(held_by, KIND_RECURRING_TEMPLATES, user, org)

    status_rows = (
        await db.execute(
            _recurring_list_filters(
                apply_entity_scope(
                    select(tmpl.status, func.count()).select_from(tmpl), tmpl, entity_id
                ),
                status_filter=status_filter,
                vendor_id=vendor_id,
                search=search,
                gl_off_chart=gl_off_chart,
                only_ids=held,
            ).group_by(tmpl.status)
        )
    ).all()
    by_status = {str(s): int(n) for s, n in status_rows}

    # Monthly-equivalent spend, ACTIVE templates with a set amount only. Divisor
    # per cadence; the division stays in Postgres numeric (exact), quantised in
    # Python.
    divisor = case(
        (tmpl.cadence == "quarterly", 3),
        (tmpl.cadence == "annual", 12),
        else_=1,
    )
    currency_key = func.upper(tmpl.currency)
    monthly_rows = (
        await db.execute(
            _recurring_list_filters(
                apply_entity_scope(
                    select(
                        currency_key,
                        func.coalesce(func.sum(tmpl.amount / divisor), 0),
                        func.count(),
                    )
                    .select_from(tmpl)
                    .where(tmpl.status == STATUS_ACTIVE, tmpl.amount.is_not(None)),
                    tmpl,
                    entity_id,
                ),
                status_filter=status_filter,
                vendor_id=vendor_id,
                search=search,
                gl_off_chart=gl_off_chart,
                only_ids=held,
            )
            .group_by(currency_key)
            .order_by(currency_key)
        )
    ).all()

    soonest = (
        await db.execute(
            _recurring_list_filters(
                apply_entity_scope(
                    select(func.min(tmpl.next_run_on))
                    .select_from(tmpl)
                    .where(tmpl.status == STATUS_ACTIVE, tmpl.next_run_on.is_not(None)),
                    tmpl,
                    entity_id,
                ),
                status_filter=status_filter,
                vendor_id=vendor_id,
                search=search,
                gl_off_chart=gl_off_chart,
                only_ids=held,
            )
        )
    ).scalar()

    off_chart_count = (
        await db.execute(
            _recurring_list_filters(
                apply_entity_scope(
                    select(func.count()).select_from(tmpl).where(_off_chart_clause()),
                    tmpl,
                    entity_id,
                ),
                status_filter=status_filter,
                vendor_id=vendor_id,
                search=search,
                only_ids=held,
            )
        )
    ).scalar() or 0

    return RecurringTemplateSummaryResponse(
        total=sum(by_status.values()),
        gl_off_chart=int(off_chart_count),
        by_status=by_status,
        monthly_equivalent=[
            RecurringCurrencyTotal(
                currency=str(currency or "").upper() or "USD",
                total=str(Decimal(monthly).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)),
                count=int(n),
            )
            for currency, monthly, n in monthly_rows
        ],
        soonest_next_run=soonest.isoformat() if soonest else None,
    )


@router.post(
    "",
    response_model=RecurringTemplateResponse,
    status_code=status.HTTP_201_CREATED,
    responses=refusal_responses(
        {
            400: "`vendor_id` is not a UUID.",
            404: "`vendor_id` names no vendor the template's entity can use.",
        }
    ),
)
async def create_template(
    body: RecurringTemplateCreate,
    db: AsyncSession = Depends(get_tenant_db),
    user: User = Depends(require_roles(*_WRITE_ROLES)),
    org_id: uuid.UUID = Depends(get_org_id),
    entity_id: uuid.UUID = Depends(get_write_entity_id),
):
    vendor_uuid = _parse_vendor_id(body.vendor_id)
    vendor_name = await _linked_vendor_name(db, vendor_uuid, org_id=org_id, entity_id=entity_id)
    # Every invoice this template raises is coded with this string and lands
    # under the template's entity, so the code has to resolve in THAT entity's
    # chart — never another's, and an active account of it whenever it has any
    # (`services/gl_chart`, decisions §194/§199) — refused here, once, rather
    # than on each generated invoice.
    await refuse_gl_codes_outside_chart(
        db, organization_id=org_id, entity_id=entity_id, codes=[body.gl_account]
    )

    template = RecurringInvoiceTemplate(
        organization_id=org_id,
        entity_id=entity_id,
        name=body.name,
        vendor_id=vendor_uuid,
        vendor_name=vendor_name,
        description=body.description,
        amount=body.amount,
        currency=(body.currency or "USD").upper(),
        gl_account=body.gl_account,
        cost_center=body.cost_center,
        department=body.department,
        project=body.project,
        po_number=body.po_number,
        payment_terms=body.payment_terms,
        cadence=body.cadence.value,
        day_of_period=body.day_of_period,
        start_date=body.start_date,
        end_date=body.end_date,
        variance_tolerance_pct=body.variance_tolerance_pct,
        notes=body.notes,
        status=STATUS_ACTIVE,
        # The employee whose standing instruction this is. Segregation of
        # duties keys on it: the background sweep has no live actor, so
        # `generate_one` falls back to this column when stamping the generated
        # invoice's `uploaded_by_id` — without it the author could approve the
        # invoice their own template raised, exempt exactly as a legacy row is.
        created_by_user_id=user.id,
    )
    # First occurrence on/after start_date matching day_of_period.
    _seed_next_run_on(template, after=body.start_date)
    db.add(template)
    await db.flush()
    await dispatch_audit(
        db,
        correlation_id=uuid.uuid4(),
        organization_id=org_id,
        actor_id=user.id,
        action="recurring_template.created",
        entity_type="recurring_invoice_template",
        entity_id=template.id,
        details={"name": template.name, "cadence": template.cadence},
    )
    await db.commit()
    await db.refresh(template)
    return await _respond(db, template)


@router.get(
    "/{template_id}",
    response_model=RecurringTemplateResponse,
    responses=refusal_responses({404: "No such recurring template."}),
)
async def get_template(
    template_id: uuid.UUID,
    db: AsyncSession = Depends(get_tenant_db),
    user: User = Depends(require_roles(*_READ_ROLES)),
    entity_id: uuid.UUID | None = Depends(get_entity_id),
):
    template = await _get_scoped(db, template_id, entity_id)
    return await _respond(db, template)


@router.patch(
    "/{template_id}",
    response_model=RecurringTemplateResponse,
    responses=refusal_responses(
        {
            400: "`vendor_id` is not a UUID.",
            404: "No such recurring template, or no such vendor for its entity.",
        }
    ),
)
async def update_template(
    template_id: uuid.UUID,
    body: RecurringTemplateUpdate,
    db: AsyncSession = Depends(get_tenant_db),
    user: User = Depends(require_roles(*_WRITE_ROLES)),
    org_id: uuid.UUID = Depends(get_org_id),
    entity_id: uuid.UUID | None = Depends(get_entity_id),
):
    template = await _get_scoped(db, template_id, entity_id, for_update=True)
    cursor_before = template.next_run_on
    data = body.model_dump(exclude_unset=True)
    # The amount is held to the currency the template will have after this
    # edit (decisions §836).
    refuse_places_after_edit(template, data, ("amount",))

    # Only a CHANGED code is judged: the form re-sends every field, and a
    # template coded before its account was retired must stay editable.
    new_gl = data.get("gl_account")
    if new_gl and new_gl != template.gl_account:
        await refuse_gl_codes_outside_chart(
            db,
            organization_id=template.organization_id,
            entity_id=template.entity_id,
            codes=[new_gl],
        )

    changed: list[str] = []
    for field, value in data.items():
        if field == "vendor_id":
            # Only a CHANGED vendor is judged, like the GL code above: the
            # form re-sends every field.
            new_vendor = _parse_vendor_id(value)
            if new_vendor != template.vendor_id:
                template.vendor_name = await _linked_vendor_name(
                    db,
                    new_vendor,
                    org_id=template.organization_id,
                    entity_id=template.entity_id,
                )
                template.vendor_id = new_vendor
                changed.append("vendor_id")
            continue
        if field == "cadence":
            value = value.value if hasattr(value, "value") else value
        if field == "currency" and value:
            value = value.upper()
        if getattr(template, field) != value:
            setattr(template, field, value)
            changed.append(field)

    # Recompute next_run_on if a schedule-shaping field changed AND the template
    # is still active (paused/ended templates don't carry a live cursor).
    if template.status == STATUS_ACTIVE and (_SCHEDULE_FIELDS & set(changed)):
        after = max(utc_today(), template.start_date)
        if cursor_before is not None and "cadence" not in changed:
            # The cursor's own period is still owed. Seeding from today lost it
            # when the new run day had already passed (the 15th moved to the
            # 5th on the 10th: that month was never raised), and lost a whole
            # backlog behind it. A new cadence cuts time into other periods,
            # so it starts from today (decisions §1017).
            after = min(after, svc.period_start_for(template.cadence, cursor_before))
        _seed_next_run_on(template, after=after)
    elif template.status == STATUS_ACTIVE and "end_date" in changed:
        # `end_date` bounds the cursor, so moving it has to move the cursor
        # too, in both directions. Shortened: a cursor already past the new end
        # is withdrawn (`compute_next_run_on` returns None), where it used to
        # stay put for the sweep to generate one more period the operator had
        # just ruled out. Extended: an exhausted schedule (cursor nulled at the
        # old end) comes back from today, where it used to sit `active` and
        # silent forever. A live cursor is re-capped from where it already is,
        # so neither direction skips a period the sweep owes.
        _seed_next_run_on(
            template,
            after=template.next_run_on or max(utc_today(), template.start_date),
        )

    # Segregation of duties: whoever changed a TERM of the payable (vendor,
    # amount, currency, GL coding, schedule — `MATERIAL_EDIT_FIELDS`) has shaped
    # every invoice this template goes on to raise, as completely as its author
    # did, and must not also approve one. `generate_one` carries the set onto
    # `Invoice.segregation_actor_ids`.
    #
    # Keyed off `changed`, so a PATCH that re-sends a field with its existing
    # value implicates nobody — an idempotent save is not an edit. Cosmetic
    # fields (`name`, `notes`, …) are excluded on purpose: implicating a
    # typo-fixer costs the control its credibility and closes no hole.
    material = svc.material_edit_fields(changed)
    if material:
        svc.record_material_editor(template, user.id)

    # This edit is how an operator fixes a template the sweep couldn't generate
    # from; once the reason no longer holds, the skip marker is stale and its
    # count must not carry into a future miss. Still-missing fields keep it.
    if changed:
        svc.clear_generation_skip_if_resolved(template)

    if changed:
        await dispatch_audit(
            db,
            correlation_id=uuid.uuid4(),
            organization_id=org_id,
            actor_id=user.id,
            action="recurring_template.updated",
            entity_type="recurring_invoice_template",
            entity_id=template.id,
            # `material` says WHY the editor joined the template's implicated-actor
            # set — without it the trail shows a wider segregation block on the
            # generated invoices with nothing explaining which edit earned it.
            details={"changed": sorted(changed), "material": sorted(material)},
        )
    await db.commit()
    await db.refresh(template)
    return await _respond(db, template)


@router.delete(
    "/{template_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    responses=refusal_responses(
        {
            404: "No such recurring template.",
            409: "The template has generated invoices; end it instead.",
        }
    ),
)
async def delete_template(
    template_id: uuid.UUID,
    db: AsyncSession = Depends(get_tenant_db),
    user: User = Depends(require_roles(*_WRITE_ROLES)),
    org_id: uuid.UUID = Depends(get_org_id),
    entity_id: uuid.UUID | None = Depends(get_entity_id),
):
    template = await _get_scoped(db, template_id, entity_id, for_update=True)
    generated = (
        await db.execute(select(func.count()).where(Invoice.recurring_template_id == template.id))
    ).scalar() or 0
    if generated > 0:
        raise HTTPException(
            status_code=409,
            detail="Template has generated invoices; end it instead of deleting.",
        )
    await dispatch_audit(
        db,
        correlation_id=uuid.uuid4(),
        organization_id=org_id,
        actor_id=user.id,
        action="recurring_template.deleted",
        entity_type="recurring_invoice_template",
        entity_id=template.id,
        details={"name": template.name},
    )
    await db.delete(template)
    await db.commit()


# --------------------------------------------------------------------------- #
# Lifecycle — pause / resume / end
# --------------------------------------------------------------------------- #


async def _audit_lifecycle(
    db: AsyncSession,
    template: RecurringInvoiceTemplate,
    org_id: uuid.UUID,
    actor_id: uuid.UUID,
    action: str,
    **extra: object,
) -> None:
    await dispatch_audit(
        db,
        correlation_id=uuid.uuid4(),
        organization_id=org_id,
        actor_id=actor_id,
        action=action,
        entity_type="recurring_invoice_template",
        entity_id=template.id,
        details={"status": template.status, **extra},
    )


#: A generation from ``generate-now`` or a back-filling ``resume`` raised
#: (most often one of the invoice checks ``refresh_warnings`` runs). Nothing
#: was created; the failure is recorded on the template as the sweep records
#: its own. ``params``: ``period_key`` (the period it tried), ``error_class``
#: (the exception's class name — never its message, which can echo a vendor or
#: an amount). 503: the same request may succeed once the cause clears.
RECURRING_GENERATION_FAILED = "recurring_generation_failed"


async def _generate_or_refuse(
    db: AsyncSession,
    template: RecurringInvoiceTemplate,
    *,
    run_on: date,
    period_key: str,
    user: User,
    org: Organization,
    ahead: OutsideAnswers,
) -> Invoice | None:
    """``svc.generate_one`` for a person, answering a raised generation with a
    coded 503 instead of a bare 500, after recording it on the template.
    ``OutsideAnswerOutdated`` passes through: :func:`_generating` asks again."""
    template_id = template.id
    try:
        return await svc.generate_one(
            db,
            template,
            run_on=run_on,
            actor_id=user.id,
            org_settings=org.settings,
            ahead=ahead,
        )
    except OutsideAnswerOutdated as exc:
        raise OutsideAnswerOutdated(period_key) from exc
    except Exception as exc:  # noqa: BLE001 — answered and recorded, never swallowed
        raise await _generation_refused(
            db, template_id, period_key=period_key, user=user, exc=exc
        ) from exc


async def _generation_refused(
    db: AsyncSession, template_id: uuid.UUID, *, period_key: str, user: User, exc: Exception
) -> HTTPException:
    """Roll the attempt back, record it on the template, build the coded 503."""
    error_class = exc.__class__.__name__
    await db.rollback()
    await svc.record_manual_generation_failure(
        db,
        template_id,
        period_key=period_key,
        error_class=error_class,
        actor_id=user.id,
    )
    return HTTPException(
        status_code=503,
        detail=coded_refusal(
            RECURRING_GENERATION_FAILED,
            f"The invoice for {period_key} could not be generated ({error_class}). "
            "Nothing was created; the failure is recorded on the template.",
            period_key=period_key,
            error_class=error_class,
        ),
    )


async def _generating[T](
    db: AsyncSession,
    template_id: uuid.UUID,
    entity_id: uuid.UUID | None,
    *,
    user: User,
    org: Organization,
    run_on_of: Callable[[RecurringInvoiceTemplate], date | None],
    act: Callable[[OutsideAnswers], Awaitable[T]],
) -> T:
    """Run ``act``, which locks the template and generates, with what the checks
    need from outside already asked (decisions §886, §934): neither the anomaly
    model nor the FX provider is called under the template's row lock.

    ``run_on_of`` says from an unlocked read which period ``act`` would raise,
    or None when it will refuse; ``act`` decides again under the lock. A
    template that changed while an answer was awaited is asked about again,
    ``OUTSIDE_ASK_ATTEMPTS`` times in all, then refused as any failed
    generation is.
    """
    attempt = 1
    while True:
        template = await _get_scoped(db, template_id, entity_id)
        run_on = run_on_of(template)
        ahead = NOTHING_ASKED
        if run_on is not None:
            period_key = svc.period_key_for(template.cadence, run_on)
            try:
                ahead = await svc.ask_ahead(db, template, run_on=run_on, org_settings=org.settings)
            except Exception as exc:  # noqa: BLE001 — answered and recorded, as inline
                raise await _generation_refused(
                    db, template_id, period_key=period_key, user=user, exc=exc
                ) from exc
        # Expires the unlocked copy, so `act` reads the row it locks.
        await db.rollback()
        try:
            return await act(ahead)
        except OutsideAnswerOutdated as exc:
            await db.rollback()
            if attempt >= OUTSIDE_ASK_ATTEMPTS:
                raise await _generation_refused(
                    db, template_id, period_key=exc.args[0], user=user, exc=exc
                ) from exc
            attempt += 1


@router.post(
    "/{template_id}/pause",
    response_model=RecurringTemplateResponse,
    responses=refusal_responses(
        {404: "No such recurring template.", 409: "Only an active template can be paused."}
    ),
)
async def pause_template(
    template_id: uuid.UUID,
    db: AsyncSession = Depends(get_tenant_db),
    user: User = Depends(require_roles(*_WRITE_ROLES)),
    org_id: uuid.UUID = Depends(get_org_id),
    entity_id: uuid.UUID | None = Depends(get_entity_id),
):
    template = await _get_scoped(db, template_id, entity_id, for_update=True)
    if template.status != STATUS_ACTIVE:
        raise HTTPException(status_code=409, detail="Only an active template can be paused")
    template.status = STATUS_PAUSED
    await _audit_lifecycle(db, template, org_id, user.id, "recurring_template.paused")
    await db.commit()
    await db.refresh(template)
    return await _respond(db, template)


@router.post(
    "/{template_id}/resume",
    response_model=RecurringTemplateResponse,
    responses=refusal_responses(
        {
            404: "No such recurring template.",
            409: "The template is not paused, or its failed period cannot be back-filled.",
        }
    ),
)
async def resume_template(
    template_id: uuid.UUID,
    body: RecurringResumeRequest | None = None,
    db: AsyncSession = Depends(get_tenant_db),
    user: User = Depends(require_roles(*_WRITE_ROLES)),
    org_id: uuid.UUID = Depends(get_org_id),
    entity_id: uuid.UUID | None = Depends(get_entity_id),
    org: Organization = Depends(get_tenant),
):
    backfill = body is not None and body.backfill_failed_period

    async def resume(ahead: OutsideAnswers) -> RecurringTemplateResponse:
        return await _resume_locked(
            db,
            template_id,
            entity_id,
            backfill=backfill,
            user=user,
            org_id=org_id,
            org=org,
            ahead=ahead,
        )

    if not backfill:
        return await resume(NOTHING_ASKED)
    return await _generating(
        db, template_id, entity_id, user=user, org=org, run_on_of=_backfill_run_on, act=resume
    )


def _backfill_run_on(template: RecurringInvoiceTemplate) -> date | None:
    """The run date a back-filling ``resume`` would raise, if it would."""
    failed = svc.failed_period_run_on(template) if template.status == STATUS_PAUSED else None
    if failed is None or svc.past_end_date(template, failed[1]):
        return None
    return failed[1]


async def _resume_locked(
    db: AsyncSession,
    template_id: uuid.UUID,
    entity_id: uuid.UUID | None,
    *,
    backfill: bool,
    user: User,
    org_id: uuid.UUID,
    org: Organization,
    ahead: OutsideAnswers,
) -> RecurringTemplateResponse:
    # Locked first, in the sweep's order (template row, then any invoice
    # INSERT), since a back-filling resume generates.
    template = await _get_scoped(db, template_id, entity_id, for_update=True)
    if template.status != STATUS_PAUSED:
        raise HTTPException(status_code=409, detail="Only a paused template can be resumed")
    backfilled: str | None = None
    if backfill:
        backfilled = await _backfill_failed_period(db, template, user=user, org=org, ahead=ahead)
    template.status = STATUS_ACTIVE
    # Re-anchor from today so resuming never back-fires every historic period
    # the template slept through.
    _seed_next_run_on(template, after=max(utc_today(), template.start_date))
    # Resuming a template the SWEEP auto-paused is the operator saying it's
    # fixed — but only clear the marker if it actually is. A template resumed
    # still missing its vendor keeps it (and will re-trip the pause), because
    # the reason it names is still true.
    # A `generation_failed` streak ends here too: resuming is the operator's
    # call that the failure is dealt with, and its clock must not carry over.
    svc.clear_generation_skip_if_resolved(template, clears_failure=True)
    await _audit_lifecycle(
        db,
        template,
        org_id,
        user.id,
        "recurring_template.resumed",
        **({"backfilled_period_key": backfilled} if backfilled else {}),
    )
    await db.commit()
    await db.refresh(template)
    return await _respond(db, template)


async def _backfill_failed_period(
    db: AsyncSession,
    template: RecurringInvoiceTemplate,
    *,
    user: User,
    org: Organization,
    ahead: OutsideAnswers,
) -> str:
    """Raise the period a ``generation_failed`` streak was stuck on, before
    ``resume`` re-anchors the cursor from today (which would skip it for good).

    Refused (nothing changes, the template stays paused) when there is no such
    period, the template cannot generate, or the period lies past ``end_date``.
    An already-raised period is not raised twice. A generation that raises
    again is the coded 503 ``generate-now`` answers, recorded the same way.
    """
    failed = svc.failed_period_run_on(template)
    if failed is None:
        raise HTTPException(
            status_code=409,
            detail="This template has no failed period to back-fill",
        )
    period_key, run_on = failed
    if svc.not_generatable_reason(template) is not None:
        raise HTTPException(
            status_code=422,
            detail="Template needs a vendor and amount before it can generate an invoice",
        )
    if svc.past_end_date(template, run_on):
        raise HTTPException(
            status_code=409,
            detail="The failed period lies past the template's end date",
        )
    existing = (
        await db.execute(
            select(Invoice.id).where(
                Invoice.recurring_template_id == template.id,
                Invoice.recurring_period_key == period_key,
            )
        )
    ).scalar_one_or_none()
    if existing is None:
        await _generate_or_refuse(
            db,
            template,
            run_on=run_on,
            period_key=period_key,
            user=user,
            org=org,
            ahead=ahead,
        )
    return period_key


@router.post(
    "/{template_id}/end",
    response_model=RecurringTemplateResponse,
    responses=refusal_responses(
        {404: "No such recurring template.", 409: "The template is already ended."}
    ),
)
async def end_template(
    template_id: uuid.UUID,
    db: AsyncSession = Depends(get_tenant_db),
    user: User = Depends(require_roles(*_WRITE_ROLES)),
    org_id: uuid.UUID = Depends(get_org_id),
    entity_id: uuid.UUID | None = Depends(get_entity_id),
):
    template = await _get_scoped(db, template_id, entity_id, for_update=True)
    if template.status == STATUS_ENDED:
        raise HTTPException(status_code=409, detail="Template is already ended")
    template.status = STATUS_ENDED
    template.next_run_on = None  # terminal — nothing pending
    await _audit_lifecycle(db, template, org_id, user.id, "recurring_template.ended")
    await db.commit()
    await db.refresh(template)
    return await _respond(db, template)


# --------------------------------------------------------------------------- #
# Generate-now (idempotent) / upcoming schedule / history
# --------------------------------------------------------------------------- #


@router.post(
    "/{template_id}/generate-now",
    status_code=status.HTTP_201_CREATED,
    responses=refusal_responses(
        {404: "No such recurring template.", 409: "The template has ended."}
    ),
)
async def generate_now(
    template_id: uuid.UUID,
    db: AsyncSession = Depends(get_tenant_db),
    user: User = Depends(require_roles(*_WRITE_ROLES)),
    entity_id: uuid.UUID | None = Depends(get_entity_id),
    org: Organization = Depends(get_tenant),
):
    async def generate(ahead: OutsideAnswers) -> Response:
        return await _generate_now_locked(
            db, template_id, entity_id, user=user, org=org, ahead=ahead
        )

    return await _generating(
        db, template_id, entity_id, user=user, org=org, run_on_of=_current_run_on, act=generate
    )


def _current_run_on(template: RecurringInvoiceTemplate) -> date | None:
    """The run date ``generate-now`` would raise today, if it would."""
    if template.status == STATUS_ENDED:
        return None
    run_on = svc.current_due_run_on(
        template.cadence,
        template.day_of_period,
        today=utc_today(),
        start_date=template.start_date,
    )
    return None if svc.past_end_date(template, run_on) else run_on


async def _generate_now_locked(
    db: AsyncSession,
    template_id: uuid.UUID,
    entity_id: uuid.UUID | None,
    *,
    user: User,
    org: Organization,
    ahead: OutsideAnswers,
) -> Response:
    # Locked, and before anything else, in the sweep's order: template row, then
    # the invoice INSERT. Read unlocked, a generate-now racing the sweep waited on
    # the sweep's uncommitted unique-index entry while the sweep could wait on its
    # template UPDATE (a deadlock), and a lost race answered 201 for the sweep's
    # invoice. Queued here, the period pre-check below reads what the sweep
    # committed and answers the idempotent 200.
    template = await _get_scoped(db, template_id, entity_id, for_update=True)
    if template.status == STATUS_ENDED:
        raise HTTPException(status_code=409, detail="Cannot generate from an ended template")
    # Same verdict the sweep reaches — one condition, so a manual generate-now
    # can never disagree with what the background sweep decided about this
    # template (and skipped a period over).
    if svc.not_generatable_reason(template) is not None:
        raise HTTPException(
            status_code=422,
            detail="Template needs a vendor and amount before it can generate an invoice",
        )

    # The current due period — a pure function of (schedule, today), NOT the
    # mutable next_run_on cursor, so a re-call on the same day always resolves
    # to the SAME period and short-circuits to the existing invoice (idempotent
    # regardless of how far the sweep has since advanced the cursor).
    run_on = svc.current_due_run_on(
        template.cadence,
        template.day_of_period,
        today=utc_today(),
        start_date=template.start_date,
    )
    period_key = svc.period_key_for(template.cadence, run_on)
    # `run_on` comes from today, not from the cursor, so the cursor's own
    # `end_date` cap never applied here: a template whose end date passed
    # without anyone calling `/end` is still `active`, and one click raised a
    # payable for a period its standing instruction no longer covers.
    if svc.past_end_date(template, run_on):
        raise HTTPException(
            status_code=409,
            detail="Template's end date has passed; there is no current period to generate",
        )

    # Pre-check for an already-generated period → idempotent 200, no duplicate.
    existing = (
        await db.execute(
            select(Invoice).where(
                Invoice.recurring_template_id == template.id,
                Invoice.recurring_period_key == period_key,
            )
        )
    ).scalar_one_or_none()
    if existing is not None:
        # This period is already satisfied and the guard above proved the
        # template is generatable, so a leftover skip marker is stale. The
        # idempotent branch never reaches `generate_one`'s own clear, and a
        # stale `consecutive` would make the next single sweep miss trip the
        # auto-pause meant for three. A failure marker for another period
        # still owed is kept: it is what resume back-fills.
        svc.clear_generation_skip_after_generating(template, period_key)
        await db.commit()
        return Response(
            content=_generate_payload(existing, period_key),
            media_type="application/json",
            status_code=200,
        )

    invoice = await _generate_or_refuse(
        db,
        template,
        run_on=run_on,
        period_key=period_key,
        user=user,
        org=org,
        ahead=ahead,
    )
    if invoice is None:
        raise HTTPException(status_code=422, detail="Template could not generate an invoice")
    await db.commit()
    await db.refresh(invoice)
    return Response(
        content=_generate_payload(invoice, invoice.recurring_period_key or period_key),
        media_type="application/json",
        status_code=201,
    )


def _generate_payload(invoice: Invoice, period_key: str) -> str:
    return json.dumps(
        {
            "invoice_id": str(invoice.id),
            "invoice_number": invoice.invoice_number,
            "period_key": period_key,
            "status": invoice.status.value
            if hasattr(invoice.status, "value")
            else str(invoice.status),
        }
    )


@router.get(
    "/{template_id}/upcoming-schedule",
    response_model=UpcomingScheduleResponse,
    responses=refusal_responses({404: "No such recurring template."}),
)
async def upcoming_schedule(
    template_id: uuid.UUID,
    count: int = Query(6, ge=1, le=60),
    db: AsyncSession = Depends(get_tenant_db),
    user: User = Depends(require_roles(*_READ_ROLES)),
    entity_id: uuid.UUID | None = Depends(get_entity_id),
):
    template = await _get_scoped(db, template_id, entity_id)
    occurrences = svc.project_schedule(template, count=count)
    return UpcomingScheduleResponse(
        template_id=str(template.id),
        occurrences=[
            ScheduleOccurrence(
                period_key=pk,
                run_on=run_on.isoformat(),
                amount=template.amount,
                currency=template.currency,
            )
            for pk, run_on in occurrences
        ],
    )


@router.get(
    "/{template_id}/history",
    response_model=GeneratedHistoryResponse,
    responses=refusal_responses({404: "No such recurring template."}),
)
async def template_history(
    template_id: uuid.UUID,
    db: AsyncSession = Depends(get_tenant_db),
    user: User = Depends(require_roles(*_READ_ROLES)),
    entity_id: uuid.UUID | None = Depends(get_entity_id),
):
    template = await _get_scoped(db, template_id, entity_id)
    rows = list(
        (
            await db.execute(
                select(Invoice)
                .where(Invoice.recurring_template_id == template.id)
                .order_by(Invoice.created_at.desc())
            )
        )
        .scalars()
        .all()
    )
    items = [
        GeneratedInvoiceItem(
            invoice_id=str(inv.id),
            invoice_number=inv.invoice_number,
            period_key=inv.recurring_period_key,
            amount=inv.amount,
            currency=inv.currency,
            status=inv.status.value if hasattr(inv.status, "value") else str(inv.status),
            created_at=inv.created_at.isoformat() if inv.created_at else "",
        )
        for inv in rows
    ]
    return GeneratedHistoryResponse(template_id=str(template.id), items=items, total=len(items))

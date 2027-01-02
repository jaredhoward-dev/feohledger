"""Invoice CRUD endpoints."""

import csv
import io
import logging
import traceback
import uuid
import xml.etree.ElementTree as ET
from datetime import UTC, datetime
from decimal import Decimal

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, UploadFile, status
from fastapi.responses import Response
from pydantic import BaseModel, Field
from sqlalchemy import delete as sa_delete
from sqlalchemy import false, func, select
from sqlalchemy import update as sa_update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.api.deps import (
    ALL_ROLES,
    ROLE_ADMIN,
    ROLE_AP_MANAGER,
    ROLE_CFO,
    get_current_user,
    get_org_id,
    require_roles,
)
from app.api.file_proxy import serve_owned_file
from app.api.held_by import held_by_entity_scope, held_by_ids
from app.api.invoice_entry import (
    ENTRY_BULK_STATUS_SOURCES,
    ENTRY_BULK_STATUS_TARGETS,
    INVOICE_ENTRY_ROLES,
    INVOICE_ENTRY_WINDOW_CLOSED,
    INVOICE_IMPORT_ROLES,
    document_lock_refusal,
    financial_lock_refusal,
    in_entry_window,
    is_entry_only,
    may_import_history,
    missing_required_fields,
    refuse_edit_under_a_read,
    refuse_entry_only_outside_window,
    stamp_entry_editor,
    still_extracting,
)
from app.api.invoice_version import (
    INVOICE_STALE_APPROVAL,
    INVOICE_STALE_EDIT,
    STALE_APPROVAL_MESSAGE,
    matches_loaded_version,
)
from app.api.money_filters import snap_lower_bound, snap_upper_bound
from app.api.openapi_refusals import refusal_responses
from app.api.pagination import (
    MAX_SELECT_ALL_IDS,
    MatchingIdsResponse,
    PaginationParams,
    pagination_params,
)
from app.api.permissions import PERM_INVOICE_APPROVE, effective_permissions
from app.api.refusals import (
    coded_refusal,
    invoice_currency,
    places_refusal,
    refuse_due_before_invoice_date,
    refuse_places_beyond,
)
from app.api.sorting import SortParams, resolve_order_by, sort_params
from app.database import get_control_db
from app.models.agent_decision import AgentDecision
from app.models.contract import Contract
from app.models.credit_memo import CreditMemo
from app.models.discount import DiscountOffer
from app.models.entity import Entity
from app.models.exception import Exception as ExceptionModel
from app.models.invoice import Invoice, InvoiceExtractionResult, InvoiceLineItem
from app.models.invoice import InvoiceStatus as DBInvoiceStatus
from app.models.invoice_status import POST_APPROVAL_LOCKED_STATUSES
from app.models.organization import Organization
from app.models.payment import Payment, PaymentSchedule
from app.models.peppol_transmission import PeppolTransmission
from app.models.supplier_chat import (
    ChatAuthorRole,
    ChatThreadStatus,
    SupplierChatMessage,
    SupplierChatThread,
)
from app.models.user import User
from app.models.vendor import Vendor
from app.models.vendor_statement_recon import VendorStatementReconLine
from app.models.virtual_card import CardRevealToken, VirtualCard
from app.models.workflow import WorkflowInstance, WorkflowStep
from app.schemas.dates import IsoDate
from app.schemas.invoice import (
    AuditSummaryResponse,
    BulkDeleteRequest,
    BulkDeleteResponse,
    BulkExportRequest,
    BulkRecodeGLRequest,
    BulkStatusPartial,
    BulkStatusRequest,
    BulkStatusResponse,
    BulkStatusSkip,
    ChatAttachmentOut,
    ChatMessageCreate,
    ChatMessageResponse,
    ChatTemplate,
    ChatThreadResponse,
    InvoiceCountsResponse,
    InvoiceCreate,
    InvoiceListItem,
    InvoiceListResponse,
    InvoiceResponse,
    InvoiceTotalByCurrency,
    InvoiceUpdate,
    RouteIntercompanyRequest,
)
from app.schemas.money import json_money, json_money_string
from app.services import audit_summary
from app.services.applied_credit_integrity import refuse_edit_stranding_applied_credits
from app.services.approval_chain import SoleUserLookup
from app.services.audit_access import build_field_diff
from app.services.audit_dispatch import dispatch_audit
from app.services.bulk_outside_answers import BatchAnswers
from app.services.card_locks import lock_payments_then_invoices
from app.services.csv_import import MAX_CSV_IMPORT_SIZE, import_invoices_csv
from app.services.erp_export_gate import live_claims
from app.services.erp_payment_writeback import (
    PENDING_CREDITS_KEY,
    PENDING_VOID_CREDITS_KEY,
    PENDING_VOIDS_KEY,
    PENDING_WRITES_KEY,
)
from app.services.gl_chart import refuse_gl_codes_outside_chart
from app.services.gl_recode import RecodeFilter, bulk_recode_gl
from app.services.invoice_objects import queue_invoice_objects
from app.services.invoice_warnings import (
    reconcile_line_totals,
    refresh_document_duplicate,
    refresh_warnings,
)
from app.services.memberships import bound_members, members_query
from app.services.open_ap_due import overdue_invoice_ids
from app.services.outside_answers import (
    INVOICE_CHECKS_UNSETTLED,
    NOTHING_ASKED,
    OutsideAnswerNeeded,
    OutsideAnswers,
    OutsideQuestions,
    settle,
    with_outside_answers,
)
from app.services.paid_invoice_freeze import (
    invoice_has_payment,
    payee_of,
    refuse_money_edit_with_payments,
    refuse_payee_change_with_payments,
    refuse_recode_with_payments,
)
from app.services.payment_runs import blocking_exception_types
from app.services.report_export import csv_safe_cell
from app.services.storage import (
    invoice_file_display_name,
    upload_chat_file,
    upload_invoice_file,
    upload_refusal_detail,
)
from app.services.supplier_chat import (
    CHAT_TEMPLATES,
    attachment_url,
    chat_enabled,
    get_or_create_thread,
    get_thread,
    is_valid_template_key,
    list_messages,
    notify_ap_mentions,
    notify_supplier_of_ap_message,
)
from app.services.vendor_matching import match_and_link_vendor
from app.services.workflow_engine import (
    create_workflow_instance,
    get_invoice_for_update,
    transition_invoice,
)
from app.tenant import (
    apply_entity_scope,
    ensure_in_entity_scope,
    get_entity_id,
    get_tenant,
    get_tenant_db,
    get_write_entity_id,
)
from app.utils.body_limits import read_upload_or_413
from app.utils.currency_code import iso_currency_or_none
from app.utils.dates import resolve_day_first_preference, utc_today
from app.utils.http import content_disposition_attachment, detail_text
from app.utils.minor_units import excess_places
from app.utils.search import ilike_contains

# Past approval and handed onward: no edit, delete or bulk change. One set,
# owned by `models/invoice_status` and shared with `services/gl_recode`.
IMMUTABLE_STATUSES = POST_APPROVAL_LOCKED_STATUSES

# An invoice may be transmitted over PEPPOL only once it has cleared AP
# approval (mirrors the ERP-send / payment-run gate). `approved` plus every
# post-approval state; never `new` / `pending` / `ready_for_review` /
# `rejected` / `failed`.
_PEPPOL_SENDABLE_STATUSES = {DBInvoiceStatus.approved} | IMMUTABLE_STATUSES

# Once an invoice is approved, its financial content is frozen. The approval
# signature (services/approval_signature.py) is computed over the exact amount,
# and the payment run reads `Invoice.amount` straight off the row — so editing
# the amount / line items after sign-off would pay out a figure nobody approved
# and silently invalidate the signature. `approved` was the first gap:
# IMMUTABLE_STATUSES only starts at `sending_to_erp`. `failed` after an
# approval was the second: a failed ERP push sits there and `/retry-erp`
# re-pushes it with no new approval. Both doors below ask the one predicate,
# `models/invoice_status.financially_locked`, through
# `invoice_entry.financial_lock_refusal` (409 `invoice_financially_locked`);
# the source document freezes on the same predicate (decisions §363, §370).
# WHO gets paid is frozen alongside HOW MUCH. `_execute_single_payment` resolves
# the payee's `Vendor.bank_details` through `Invoice.vendor_id` at execution
# time, and this PATCH re-runs `match_and_link_vendor` whenever the vendor name
# is re-saved — so re-typing `vendor` on an `approved` invoice silently
# re-pointed the payment at a different supplier's bank account. That is the BEC
# redirect the dual-control `VendorChangeRequest` gate exists to stop, reached
# without touching a single vendor row: the approval signature covers the amount
# and the actor, not the payee, so nothing downstream contradicts it either.
# `vendor` is the wire name (`InvoiceUpdate.vendor`) — the check below runs
# BEFORE the vendor → vendor_name remap, so both spellings are listed.
# `remit_to_address` joins them as the other payment-destination field (it is
# what `fraud_bank_change` watches, and the remittance advice falls back to it
# when the vendor row carries no address).
# `invoice_number` freezes too. It is the identity the duplicate detector keys
# on (`invoice_warnings`, `(vendor, invoice_number)`), the bill reference the
# ERP push books and the remittance advice quotes: renaming an approved invoice
# lets the next bill carrying the original number from the same vendor pass as
# new — a second payment of a signed debt — and sends a reference the vendor
# never issued. A wrong number is corrected the way a wrong amount is: recall
# the approval (`/recall-approval`), fix it, approve again.
# `po_number` and `payment_method` freeze with it. The PO number is what PO
# matching resolves the purchase order by (`po_matching`, the receiving and
# inspection segregation sets, the payment-blocking `po_mismatch` hold), so
# re-pointing it after sign-off moves the invoice onto a PO, receipts and
# inspections the approver never saw. The payment method is the rail the
# approver signed for: the approval link's digest binds it
# (`email_action_token`), the ERP push books it (`services/erp`) and an
# outbound e-invoice states it as the payment means. Both change through a
# recall and re-approval, like the amount.
_FINANCIAL_FIELDS = frozenset(
    {
        "invoice_number",
        "po_number",
        "payment_method",
        "amount",
        "currency",
        "subtotal",
        "tax_amount",
        "discount_amount",
        "shipping_amount",
        "tax_rate",
        "vendor",
        "vendor_name",
        "remit_to_address",
    }
)

_log = logging.getLogger(__name__)

router = APIRouter(prefix="/invoices", tags=["invoices"])

# `sort=` allowlist for `GET /invoices` — see `api/sorting.py`. The client
# sends one of these keys; the raw value is never interpolated into SQL. `.id`
# is always appended as the final tie-break regardless of which column is
# picked (same reasoning as the pre-existing `created_at, id` default order).
INVOICE_SORTABLE_COLUMNS: dict[str, object] = {
    "created_at": Invoice.created_at,
    "due_date": Invoice.due_date,
    "amount": Invoice.amount,
    "vendor_name": Invoice.vendor_name,
    "invoice_number": Invoice.invoice_number,
    "status": Invoice.status,
}


def _invoice_list_filters(
    query,
    *,
    status: str | None = None,
    vendor: str | None = None,
    invoice_number: str | None = None,
    po_number: str | None = None,
    description: str | None = None,
    amount_min: Decimal | None = None,
    amount_max: Decimal | None = None,
    currency: str | None = None,
    due_date_from: IsoDate | None = None,
    due_date_to: IsoDate | None = None,
    search: str | None = None,
    exclude_status: str | None = None,
    assigned_to_id: uuid.UUID | None = None,
    vendor_id: uuid.UUID | None = None,
    overdue: bool = False,
    only_ids: list[uuid.UUID] | None = None,
):
    """Apply the invoice-list filters to ``query``.

    Shared by ``GET /api/invoices`` and ``GET /api/invoices/ids`` so the
    "select all N matching" affordance resolves EXACTLY the set the table is
    showing — a second, independently-maintained filter builder is how the
    two would silently drift apart. ``exclude_status`` is ``/ids``-only (the
    list endpoint has no use for it): it lets the frontend ask for only the
    ids a bulk action can actually act on, e.g. excluding the system-managed
    statuses `SYSTEM_MANAGED_STATUSES` never lets a user check in the first
    place. ``assigned_to_id`` powers both the "Assigned to" filter and the
    "My Approvals" quick view (the caller's own id) — an exact match, not a
    search, since it's always a real user id from the assignable-reviewers
    picker or `auth.user.id`, never free text.

    ``vendor_id`` is the exact counterpart of the free-text ``vendor`` leg: an
    equality on the resolved ``Invoice.vendor_id`` link, never a name match
    (``vendor=Acme`` also matches "Acme Holdings"). An invoice whose link is
    NULL matches no vendor id. It is also the vendor leg of the credit-memo
    invoice picker's eligible set (``credit_memos._eligible_invoices_query``
    composes this builder), so "this vendor's invoices" means one thing on
    both surfaces — ``docs/decisions.md`` §202.

    ``overdue`` narrows to the invoices ``GET /api/dashboard`` counts as
    ``overdue_count``: ``services/open_ap_due.overdue_invoice_ids``, the
    predicate the dashboard and the /cfo card read, never restated here (the
    effective due date is the latest payment schedule's, so ``due_date_to``
    is not the same filter). "Today" is the UTC date, as on the dashboard.

    ``only_ids`` narrows to a set an endpoint resolved first — the
    ``awaiting_my_decision`` queue (``services/approval_queue``), which needs
    the approval gates and so cannot be a column predicate. An empty list
    matches nothing.

    ``currency`` narrows to the invoices in that ISO 4217 code, matched as
    the summary groups it (trimmed, uppercased), so an amount range read with
    it is in one currency's money and steps at that currency's places. It
    filters on its own too: a currency with no amount is "this currency's
    invoices". An amount range without it compares face values across every
    currency, as it always has. A malformed code is a 422, never "no filter"
    (``docs/decisions.md`` §855).

    Every parameter defaults to "not filtered", so a caller names only the
    legs it applies.
    """
    if status:
        statuses = [s.strip() for s in status.split(",")]
        query = query.where(Invoice.status.in_(statuses))
    if exclude_status:
        excluded = [s.strip() for s in exclude_status.split(",")]
        query = query.where(Invoice.status.notin_(excluded))
    if vendor:
        query = query.where(ilike_contains(Invoice.vendor_name, vendor))
    if invoice_number:
        query = query.where(ilike_contains(Invoice.invoice_number, invoice_number))
    if po_number:
        query = query.where(ilike_contains(Invoice.po_number, po_number))
    if description:
        query = query.where(ilike_contains(Invoice.description, description))
    # `Decimal`, not `float`: a bound routed through a float is rounded to the
    # nearest double before any code here sees it. Snapped onto the column's own
    # 2dp grid in the direction of the comparison because SQLAlchemy casts the
    # bind parameter to `NUMERIC(15, 2)`, which would otherwise round an
    # over-precise bound back onto the boundary row it was written to exclude —
    # here for the `/counts` chips and the `/ids` "select all N matching" set as
    # well, since both share this builder. See `api/money_filters`.
    if amount_min is not None:
        query = query.where(Invoice.amount >= snap_lower_bound(amount_min, Invoice.amount))
    if amount_max is not None:
        query = query.where(Invoice.amount <= snap_upper_bound(amount_max, Invoice.amount))
    if currency is not None and currency.strip():
        code = iso_currency_or_none(currency)
        if code is None:
            raise HTTPException(
                status_code=422,
                detail="currency must be a three-letter ISO 4217 code, such as USD or KWD",
            )
        query = query.where(func.upper(func.trim(Invoice.currency)) == code)
    if due_date_from:
        query = query.where(Invoice.due_date >= due_date_from)
    if due_date_to:
        query = query.where(Invoice.due_date <= due_date_to)
    if search:
        query = query.where(
            ilike_contains(Invoice.vendor_name, search)
            | ilike_contains(Invoice.invoice_number, search)
            | ilike_contains(Invoice.po_number, search)
            | ilike_contains(Invoice.description, search)
        )
    if assigned_to_id:
        query = query.where(Invoice.assigned_to_id == assigned_to_id)
    if vendor_id:
        query = query.where(Invoice.vendor_id == vendor_id)
    if overdue:
        query = query.where(Invoice.id.in_(overdue_invoice_ids(utc_today())))
    if only_ids is not None:
        query = query.where(Invoice.id.in_(only_ids)) if only_ids else query.where(false())
    return query


async def _awaiting(
    awaiting_my_decision: bool, db: AsyncSession, user: User, org: Organization, entity_id
):
    """The ``awaiting_my_decision`` queue (``approval_queue.AwaitingDecision``:
    its ids for ``_invoice_list_filters(only_ids=)`` and their verdicts), or
    ``None`` when the caller did not ask for it."""
    if not awaiting_my_decision:
        return None
    from app.services.approval_queue import awaiting_decision

    return await awaiting_decision(db, user, org_settings=org.settings, entity_id=entity_id)


async def _awaiting_ids(
    awaiting_my_decision: bool, db: AsyncSession, user: User, org: Organization, entity_id
) -> list[uuid.UUID] | None:
    """The ``awaiting_my_decision`` set for ``_invoice_list_filters(only_ids=)``,
    or ``None`` when the caller did not ask for it."""
    queue = await _awaiting(awaiting_my_decision, db, user, org, entity_id)
    return queue.ids if queue is not None else None


async def _held_by_ids(
    held_by: uuid.UUID | None,
    waiting_on: uuid.UUID | None,
    user: User,
    org: Organization,
    steps_on: uuid.UUID | None = None,
) -> set[uuid.UUID] | None:
    """``?held_by=<user id>``: the open invoices that hold that person's
    delete or erasure (``api/held_by``, decisions §819).
    ``?waiting_on=<user id>``: the invoices waiting on them, assigned or by a
    named approver seat, which hold it as ``open_approvals`` (decisions §835).
    ``?steps_on=<user id>``: the invoices with an approval step not yet
    completed that is (or was, before an escalation) theirs, which hold it as
    ``open_approval_steps`` (decisions §852).
    Kinds of one refusal, each resolved by the pass that counted it; several
    asked, an invoice must be in each. ``None`` when none was asked."""
    from app.services.segregation_holds import (
        KIND_OPEN_APPROVAL_STEPS,
        KIND_OPEN_APPROVALS,
        KIND_OPEN_INVOICES,
    )

    result: set[uuid.UUID] | None = None
    for person, kind in (
        (held_by, KIND_OPEN_INVOICES),
        (waiting_on, KIND_OPEN_APPROVALS),
        (steps_on, KIND_OPEN_APPROVAL_STEPS),
    ):
        found = await held_by_ids(person, kind, user, org)
        if found is not None:
            result = found if result is None else result & found
    return result


def _narrowed(only_ids: list[uuid.UUID] | None, held: set[uuid.UUID] | None):
    """Both resolved sets at once: ``None`` when neither was asked for."""
    if held is None:
        return only_ids
    if only_ids is None:
        return sorted(held)
    return [i for i in only_ids if i in held]


#: What ``GET /api/invoices?include=`` may name.
_LIST_INCLUDES = frozenset({"review_actions"})


@router.get("", response_model=InvoiceListResponse)
async def list_invoices(
    pagination: PaginationParams = Depends(pagination_params),
    status: str | None = None,
    vendor: str | None = None,
    invoice_number: str | None = None,
    po_number: str | None = None,
    description: str | None = None,
    amount_min: Decimal | None = None,
    amount_max: Decimal | None = None,
    currency: str | None = None,
    due_date_from: IsoDate | None = None,
    due_date_to: IsoDate | None = None,
    search: str | None = None,
    assigned_to_id: uuid.UUID | None = None,
    vendor_id: uuid.UUID | None = None,
    overdue: bool = False,
    awaiting_my_decision: bool = False,
    held_by: uuid.UUID | None = None,
    waiting_on: uuid.UUID | None = None,
    steps_on: uuid.UUID | None = None,
    include: str | None = None,
    sort: SortParams = Depends(sort_params),
    db: AsyncSession = Depends(get_tenant_db),
    org: Organization = Depends(get_tenant),
    user: User = Depends(get_current_user),
    entity_id: uuid.UUID | None = Depends(get_entity_id),
):
    """The invoice list. ``?include=review_actions`` adds each row's
    ``review_actions`` — the caller's ``approve`` / ``reject`` verdicts,
    ``review.review_refusals_by_invoice`` (the rule ``GET /{id}/review-actions``
    serves, batched over the page) — so an approvals queue offers its swipe
    actions from one request instead of one verdict read per row. Opt-in: the
    plain list never runs the approval gates."""
    # The refusal counted the whole workspace (decisions §819).
    entity_id = held_by_entity_scope(held_by or waiting_on or steps_on, entity_id)
    includes = {part.strip() for part in (include or "").split(",") if part.strip()}
    unknown = includes - _LIST_INCLUDES
    if unknown:
        # 422 spelled out: this handler's `status` parameter is the status
        # filter, which shadows the `fastapi.status` module here.
        raise HTTPException(
            status_code=422,
            detail=f"Unknown include: {', '.join(sorted(unknown))}",
        )
    queue = await _awaiting(awaiting_my_decision, db, user, org, entity_id)
    only_ids = _narrowed(
        queue.ids if queue is not None else None,
        await _held_by_ids(held_by, waiting_on, user, org, steps_on),
    )
    # Scope to the selected entity (None = consolidated, all entities).
    query = apply_entity_scope(select(Invoice), Invoice, entity_id)
    query = _invoice_list_filters(
        query,
        status=status,
        vendor=vendor,
        invoice_number=invoice_number,
        po_number=po_number,
        description=description,
        amount_min=amount_min,
        amount_max=amount_max,
        currency=currency,
        due_date_from=due_date_from,
        due_date_to=due_date_to,
        search=search,
        assigned_to_id=assigned_to_id,
        vendor_id=vendor_id,
        overdue=overdue,
        only_ids=only_ids,
    )

    # Count
    count_query = select(func.count()).select_from(query.subquery())
    total = (await db.execute(count_query)).scalar() or 0

    # Paginate. Eager-load extraction_results so priors_summary can be
    # computed without N+1 queries per row — and load ONLY the two columns
    # `schemas.invoice._priors_summary` reads. `raw_result` is the provider's
    # whole response (an AWS Textract AnalyzeExpense payload is tens of KB of
    # block geometry), fetched, de-TOASTed and JSON-decoded for every
    # extraction of every row on the page and then thrown away: at 100 rows
    # with two extractions each that was ~10 MB per page load and ~250 ms of
    # the request. `docs/decisions.md` §218.
    # `created_at` is not unique (bulk/seed inserts share a timestamp), so it
    # alone gives Postgres no stable order across OFFSET/LIMIT pages — page 2
    # could re-return a page-1 row, which the frontend's keyed list rejects as a
    # duplicate id. Tie-break on the unique PK for deterministic pagination.
    # `sort=`/`order=` (validated against `INVOICE_SORTABLE_COLUMNS`) override
    # the default when supplied — see `api/sorting.py`.
    order_by = resolve_order_by(
        sort,
        INVOICE_SORTABLE_COLUMNS,
        id_column=Invoice.id,
        default=[Invoice.created_at.desc(), Invoice.id.desc()],
    )
    query = query.order_by(*order_by)
    query = query.offset(pagination.offset).limit(pagination.limit)
    query = query.options(
        selectinload(Invoice.extraction_results).load_only(
            InvoiceExtractionResult.created_at, InvoiceExtractionResult.priors_metadata
        )
    )
    result = await db.execute(query)
    invoices = result.scalars().all()

    from app.services.review import review_refusals_by_invoice

    if "review_actions" not in includes:
        verdicts = {}
    elif queue is not None:
        # Every row of the queue was judged to build it; the page is a slice.
        verdicts = {inv.id: queue.verdicts[inv.id] for inv in invoices}
    else:
        verdicts = await review_refusals_by_invoice(
            db, invoices, actor=user, org_settings=org.settings
        )
    items = []
    for inv in invoices:
        item = InvoiceListItem(**InvoiceResponse.from_db(inv).model_dump())
        if inv.id in verdicts:
            item.review_actions = verdicts[inv.id]
        items.append(item)
    return InvoiceListResponse(
        items=items,
        total=total,
        page=pagination.page,
        page_size=pagination.page_size,
    )


@router.get("/counts", response_model=InvoiceCountsResponse)
async def invoice_counts(
    vendor: str | None = None,
    invoice_number: str | None = None,
    po_number: str | None = None,
    description: str | None = None,
    amount_min: Decimal | None = None,
    amount_max: Decimal | None = None,
    currency: str | None = None,
    due_date_from: IsoDate | None = None,
    due_date_to: IsoDate | None = None,
    search: str | None = None,
    assigned_to_id: uuid.UUID | None = None,
    vendor_id: uuid.UUID | None = None,
    overdue: bool = False,
    awaiting_my_decision: bool = False,
    held_by: uuid.UUID | None = None,
    waiting_on: uuid.UUID | None = None,
    steps_on: uuid.UUID | None = None,
    db: AsyncSession = Depends(get_tenant_db),
    org: Organization = Depends(get_tenant),
    user: User = Depends(get_current_user),
    entity_id: uuid.UUID | None = Depends(get_entity_id),
):
    """Per-status invoice tallies for the list-page filter chips.

    A single GROUP BY so the "All" chip and each status chip stay correct
    regardless of how many invoices the tenant has — the previous client-side
    tally over the first page of results undercounted past that window.

    Takes the list's population filters (`search` + the advanced filters +
    `assigned_to_id` + `vendor_id`) through the SAME `_invoice_list_filters` builder as
    `GET /api/invoices`, so the chips describe exactly the rows the list would
    return — searching "acme" no longer leaves the chips reading `All 1284`
    over a 3-row table. Deliberately NOT `status`: status is the dimension
    being tallied, so applying it would zero every other chip (the sibling
    `purchase_orders.py::purchase_order_status_counts` states the same rule).
    Scoped to the selected entity so the chips match the entity-scoped list.

    `totals` is the money of the same rows, per currency at face value (never
    summed across currencies; a row with no code groups under `null`). It is
    folded from the SAME statement as the counts, grouped by status and
    currency, so the two cannot describe different sets: every `totals`
    `count` adds up to `total`. `?awaiting_my_decision=true` therefore answers
    both "how many invoices await my decision" and "what are they worth".
    """
    # The refusal counted the whole workspace (decisions §819).
    entity_id = held_by_entity_scope(held_by or waiting_on or steps_on, entity_id)
    only_ids = _narrowed(
        await _awaiting_ids(awaiting_my_decision, db, user, org, entity_id),
        await _held_by_ids(held_by, waiting_on, user, org, steps_on),
    )
    # The dashboard's grouping key (`dashboard_metrics.overdue_and_due_soon`):
    # one code per currency however it was typed, blank as unknown.
    ccy = func.nullif(func.upper(func.trim(Invoice.currency)), "")
    counts_q = _invoice_list_filters(
        apply_entity_scope(
            select(
                Invoice.status, ccy, func.count(), func.coalesce(func.sum(Invoice.amount), 0)
            ).select_from(Invoice),
            Invoice,
            entity_id,
        ),
        status=None,
        vendor=vendor,
        invoice_number=invoice_number,
        po_number=po_number,
        description=description,
        amount_min=amount_min,
        amount_max=amount_max,
        currency=currency,
        due_date_from=due_date_from,
        due_date_to=due_date_to,
        search=search,
        assigned_to_id=assigned_to_id,
        vendor_id=vendor_id,
        overdue=overdue,
        only_ids=only_ids,
    ).group_by(Invoice.status, ccy)
    result = await db.execute(counts_q)
    counts: dict[str, int] = {}
    by_currency: dict[str | None, list] = {}
    for db_status, group_ccy, count, amount in result.all():
        key = db_status.value if hasattr(db_status, "value") else str(db_status)
        counts[key] = counts.get(key, 0) + count
        fold = by_currency.setdefault(group_ccy, [Decimal("0"), 0])
        fold[0] += Decimal(str(amount))
        fold[1] += count
    totals = [
        InvoiceTotalByCurrency(currency=currency, amount=json_money_string(amount), count=n)
        # Coded currencies in order, the unknown-currency group last.
        for currency, (amount, n) in sorted(
            by_currency.items(), key=lambda kv: (kv[0] is None, kv[0] or "")
        )
    ]
    return InvoiceCountsResponse(counts=counts, total=sum(counts.values()), totals=totals)


# Registered BEFORE the parametric `/{invoice_id}` route — same reason
# `/counts` sits above it.
class InvoiceMatchingIdsResponse(MatchingIdsResponse):
    """`MatchingIdsResponse` plus each id's version.

    A "select all matching" set reaches rows the page never loaded, so the
    client has no `updated_at` of its own to bind a bulk approval to. `versions`
    is the version at selection time — what the approver chose to act on — and
    `POST /bulk/status` skips any row that changed after it
    (`api/invoice_version.py`).
    """

    versions: dict[str, str]


@router.get("/ids", response_model=InvoiceMatchingIdsResponse)
async def list_invoice_ids(
    status: str | None = None,
    vendor: str | None = None,
    invoice_number: str | None = None,
    po_number: str | None = None,
    description: str | None = None,
    amount_min: Decimal | None = None,
    amount_max: Decimal | None = None,
    currency: str | None = None,
    due_date_from: IsoDate | None = None,
    due_date_to: IsoDate | None = None,
    search: str | None = None,
    exclude_status: str | None = None,
    assigned_to_id: uuid.UUID | None = None,
    vendor_id: uuid.UUID | None = None,
    overdue: bool = False,
    awaiting_my_decision: bool = False,
    held_by: uuid.UUID | None = None,
    waiting_on: uuid.UUID | None = None,
    steps_on: uuid.UUID | None = None,
    db: AsyncSession = Depends(get_tenant_db),
    org: Organization = Depends(get_tenant),
    user: User = Depends(get_current_user),
    entity_id: uuid.UUID | None = Depends(get_entity_id),
):
    """Every invoice id matching the caller's list filters — the resolver
    behind "select all N matching" on the invoices list page.

    The bulk endpoints (`/bulk/delete`, `/bulk/status`, `/bulk/export`) only
    accept an explicit id list, and the list page only ever has the currently
    LOADED page of rows client-side. A "select all" that captured only those
    silently skipped every row past the first page with no warning. This
    endpoint resolves the whole filtered set server-side so the client can
    select it for real. Same filters as `GET /invoices` (so the two describe
    the same set) plus `exclude_status`, used by the frontend to drop the
    system-managed statuses a row's checkbox is already disabled for.
    """
    # The refusal counted the whole workspace (decisions §819).
    entity_id = held_by_entity_scope(held_by or waiting_on or steps_on, entity_id)
    only_ids = _narrowed(
        await _awaiting_ids(awaiting_my_decision, db, user, org, entity_id),
        await _held_by_ids(held_by, waiting_on, user, org, steps_on),
    )
    query = apply_entity_scope(select(Invoice.id, Invoice.updated_at), Invoice, entity_id)
    query = _invoice_list_filters(
        query,
        status=status,
        vendor=vendor,
        invoice_number=invoice_number,
        po_number=po_number,
        description=description,
        amount_min=amount_min,
        amount_max=amount_max,
        currency=currency,
        due_date_from=due_date_from,
        due_date_to=due_date_to,
        search=search,
        exclude_status=exclude_status,
        assigned_to_id=assigned_to_id,
        vendor_id=vendor_id,
        overdue=overdue,
        only_ids=only_ids,
    )

    total = (await db.execute(select(func.count()).select_from(query.subquery()))).scalar() or 0
    query = query.order_by(Invoice.created_at.desc(), Invoice.id.desc()).limit(MAX_SELECT_ALL_IDS)
    rows = (await db.execute(query)).all()
    ids = [str(row.id) for row in rows]
    return InvoiceMatchingIdsResponse(
        ids=ids,
        total=int(total),
        truncated=int(total) > len(ids),
        versions={str(row.id): row.updated_at.isoformat() for row in rows},
    )


class AssignableReviewerResponse(BaseModel):
    """The minimal projection of a user the approver picker needs.

    Deliberately NOT `AdminUserResponse`: this list is readable by everyone who
    may assign a reviewer, so it carries only the display name that already
    appears on the invoice's `assigned_to` — no email, no roles, no last-login.
    """

    id: str
    full_name: str
    is_active: bool


class VendorSuggestionResponse(BaseModel):
    """A vendor the invoice form may name: its id, name and status, nothing
    else. Readable by an AP clerk, who cannot read `/api/vendors` (bank
    details, tax ids, contacts), so it carries only what the invoice already
    shows once linked."""

    id: str
    name: str
    status: str


#: How many vendors the invoice form suggests per keystroke.
VENDOR_SUGGESTION_LIMIT = 8


# Literal path, so registered before `/{invoice_id}` (see below).
@router.get(
    "/vendor-suggestions",
    response_model=list[VendorSuggestionResponse],
    responses=refusal_responses({404: "No such invoice."}),
)
async def list_vendor_suggestions(
    search: str = Query("", max_length=255),
    invoice_id: uuid.UUID | None = None,
    db: AsyncSession = Depends(get_tenant_db),
    user: User = Depends(require_roles(*INVOICE_ENTRY_ROLES)),
    entity_id: uuid.UUID | None = Depends(get_entity_id),
):
    """Existing vendors whose name contains ``search``, for the invoice form's
    vendor field (sandbox journey F04).

    The vendor field is free text that the matcher resolves on save, creating
    an unverified vendor when nothing matches, so one typo made a duplicate
    supplier. These are the candidates that matcher would consider: active or
    unverified vendors in the invoice's entity ∪ unstamped ones
    (`vendor_matching.scope_vendor_candidates`), or the caller's entity before
    the invoice exists. Open to every invoice-entry role because keying an
    invoice is theirs; the projection is the name alone.
    """
    from app.services.vendor_matching import _MATCHABLE_STATUSES, scope_vendor_candidates
    from app.utils.search import escape_like, ilike_contains

    term = search.strip()
    if len(term) < 2:
        return []
    scope_entity = entity_id
    if invoice_id is not None:
        await ensure_in_entity_scope(db, Invoice, invoice_id, entity_id, detail="Invoice not found")
        invoice = await db.get(Invoice, invoice_id)
        if invoice is None:
            raise HTTPException(status_code=404, detail="Invoice not found")
        scope_entity = invoice.entity_id
    # Prefix matches first, then by name, in SQL so the limit cuts the ordered
    # list; the scope's own order (an entity's row before an unstamped one)
    # breaks ties. One row per name below.
    prefix = func.lower(Vendor.name).like(escape_like(term.lower()) + "%", escape="\\")
    query = scope_vendor_candidates(
        select(Vendor)
        .where(Vendor.status.in_(_MATCHABLE_STATUSES), ilike_contains(Vendor.name, term))
        .order_by(prefix.desc(), func.lower(Vendor.name)),
        scope_entity,
    )
    rows = (await db.execute(query.limit(VENDOR_SUGGESTION_LIMIT * 4))).scalars().all()
    seen: set[str] = set()
    picked: list[Vendor] = []
    for vendor in rows:
        key = vendor.name.strip().lower()
        if key in seen:
            continue
        seen.add(key)
        picked.append(vendor)
        if len(picked) == VENDOR_SUGGESTION_LIMIT:
            break
    return [VendorSuggestionResponse(id=str(v.id), name=v.name, status=v.status) for v in picked]


# Registered BEFORE the parametric `/{invoice_id}` route — FastAPI matches in
# declaration order and the literal segment would otherwise be parsed as a UUID
# and 422. Same reason `/counts` sits above it.
@router.get(
    "/assignable-reviewers",
    response_model=list[AssignableReviewerResponse],
    responses=refusal_responses({404: "No such invoice."}),
)
async def list_assignable_reviewers(
    invoice_id: uuid.UUID | None = None,
    control_db: AsyncSession = Depends(get_control_db),
    db: AsyncSession = Depends(get_tenant_db),
    user: User = Depends(require_roles(ROLE_ADMIN, ROLE_AP_MANAGER)),
    org_id: uuid.UUID = Depends(get_org_id),
    entity_id: uuid.UUID | None = Depends(get_entity_id),
):
    """Who `POST /api/invoices/{id}/assign` could actually be given.

    The approver picker used to source `GET /api/admin/users`, which is
    `require_roles(ROLE_ADMIN)`. For an ap_manager — a role the assign endpoint
    itself accepts — that call 403'd, so the picker stayed empty and an invoice
    on a workflow whose approval step is `approver_strategy: "manual"` (the
    seeded default) could not be submitted at all.

    The fix is a narrower endpoint, not a wider `/admin/users`: this response
    carries ONLY the id, display name and active flag. The email, roles and
    audit metadata on the admin directory are exactly what makes that route
    admin-only, and none of it is needed to pick an approver.

    RBAC mirrors `POST /api/invoices/{invoice_id}/assign`
    (`require_roles(ROLE_ADMIN, ROLE_AP_MANAGER)`) — reading the candidate list
    and acting on it are the same privilege, so the two must not diverge.

    Candidates are the org's ACTIVE users holding a role that confers
    `invoice.approve` — resolved through `effective_permissions`, so a CUSTOM
    role granted that permission is offered and a role without it (an ap_clerk)
    is not. Offering someone who cannot approve would route the invoice into a
    dead end. Without ``invoice_id`` the caller is NOT filtered out: segregation
    of duties is a property of an invoice, and the frontend drops the current
    user from its own picker. With it, the people segregation refuses on that
    invoice are filtered out (`review.segregated_from_approving`).
    """
    # With ``invoice_id``: only who can be assigned THAT invoice — the people
    # segregation of duties refuses as its approver are left out, exactly as
    # `POST /{id}/assign` refuses them (issue #804). The invoice is resolved
    # within the caller's entity, like every invoice read.
    segregated: frozenset[str] = frozenset()
    if invoice_id is not None:
        from app.services.review import segregated_from_approving

        await ensure_in_entity_scope(db, Invoice, invoice_id, entity_id, detail="Invoice not found")
        invoice = await db.get(Invoice, invoice_id)
        if invoice is None:
            raise HTTPException(status_code=404, detail="Invoice not found")
        segregated = await segregated_from_approving(db, invoice)

    # Active members of this workspace, each judged by THIS membership's roles
    # (#614 Phase 2, decisions §698), never by their roles anywhere else.
    candidates = await bound_members(control_db, members_query(org_id).order_by(User.full_name))
    return [
        AssignableReviewerResponse(
            id=str(candidate.id),
            full_name=candidate.full_name,
            is_active=candidate.is_active,
        )
        for candidate in candidates
        if PERM_INVOICE_APPROVE in effective_permissions(candidate.roles)
        and str(candidate.id) not in segregated
    ]


@router.get(
    "/{invoice_id}",
    response_model=InvoiceResponse,
    responses=refusal_responses({404: "No such invoice."}),
)
async def get_invoice(
    invoice_id: uuid.UUID,
    db: AsyncSession = Depends(get_tenant_db),
    user: User = Depends(get_current_user),
    entity_id: uuid.UUID | None = Depends(get_entity_id),
):
    await ensure_in_entity_scope(db, Invoice, invoice_id, entity_id, detail="Invoice not found")
    # selectinload extraction_results so InvoiceResponse.from_db ->
    # _priors_summary can read the relationship without triggering an
    # async-illegal lazy load. list_invoices already does this.
    result = await db.execute(
        select(Invoice)
        .options(selectinload(Invoice.extraction_results))
        .where(Invoice.id == invoice_id)
    )
    invoice = result.scalar_one_or_none()
    if not invoice:
        raise HTTPException(status_code=404, detail="Invoice not found")
    # The payment freeze (decisions §857), stated so an edit screen greys the
    # frozen fields instead of learning it from the save's 409 (§863).
    response = InvoiceResponse.from_db(invoice)
    response.has_payment = await invoice_has_payment(db, invoice.id)
    return response


@router.get("/{invoice_id}/priors", responses=refusal_responses({404: "No such invoice."}))
async def get_invoice_priors(
    invoice_id: uuid.UUID,
    db: AsyncSession = Depends(get_tenant_db),
    user: User = Depends(get_current_user),
    entity_id: uuid.UUID | None = Depends(get_entity_id),
):
    """Return priors metadata from the most recent extraction.

    Shape:
        {
          "vendor_cache_applied": ["currency", "tax_rate", ...],
          "rag_neighbors": [
            {"invoice_id": "...", "similarity": 0.87, "vendor_name": "...",
             "invoice_number": "...", "amount": "..."},
          ]
        }

    Used by the invoice detail UI to show the reviewer which past corrections
    shaped the AI's output. Returns empty arrays when RAG/cache didn't fire.
    """
    await ensure_in_entity_scope(db, Invoice, invoice_id, entity_id, detail="Invoice not found")
    result = await db.execute(
        select(InvoiceExtractionResult)
        .where(InvoiceExtractionResult.invoice_id == invoice_id)
        .order_by(InvoiceExtractionResult.created_at.desc())
        .limit(1)
    )
    row = result.scalar_one_or_none()
    metadata = (row.priors_metadata if row else None) or {}
    return {
        "vendor_cache_applied": metadata.get("vendor_cache_applied", []),
        "rag_neighbors": metadata.get("rag_neighbors", []),
    }


async def _load_invoice_for_summary(db: AsyncSession, invoice_id: uuid.UUID) -> Invoice:
    """Load an invoice with extraction_results eager-loaded (so the summary
    service can read the relationship without an async-illegal lazy load).
    404s when missing — same shape for wrong-tenant (the tenant DB simply
    won't contain the row) so the response never enumerates."""
    result = await db.execute(
        select(Invoice)
        .options(selectinload(Invoice.extraction_results))
        .where(Invoice.id == invoice_id)
    )
    invoice = result.scalar_one_or_none()
    if not invoice:
        raise HTTPException(status_code=404, detail="Invoice not found")
    return invoice


@router.get(
    "/{invoice_id}/summary",
    response_model=AuditSummaryResponse,
    responses=refusal_responses({404: "No such invoice."}),
)
async def get_invoice_summary(
    invoice_id: uuid.UUID,
    db: AsyncSession = Depends(get_tenant_db),
    control_db: AsyncSession = Depends(get_control_db),
    org: Organization = Depends(get_tenant),
    user: User = Depends(require_roles(*ALL_ROLES)),
    entity_id: uuid.UUID | None = Depends(get_entity_id),
):
    """One-paragraph natural-language summary of the invoice's audit timeline.

    Lazily generated on first open after the audit log changes; cached on
    `invoices.meta["audit_summary"]` and keyed to an audit-log fingerprint so
    it regenerates only when the timeline actually moves. Read-shaped: it may
    write the cache, but the write is fingerprint-idempotent and moves no money,
    so no idempotency key is required.
    """
    await ensure_in_entity_scope(db, Invoice, invoice_id, entity_id, detail="Invoice not found")
    invoice = await _load_invoice_for_summary(db, invoice_id)
    return await audit_summary.get_or_build_summary(
        db, control_db, invoice, org_settings=org.settings
    )


@router.post(
    "/{invoice_id}/summary/regenerate",
    response_model=AuditSummaryResponse,
    responses=refusal_responses({404: "No such invoice."}),
)
async def regenerate_invoice_summary(
    invoice_id: uuid.UUID,
    db: AsyncSession = Depends(get_tenant_db),
    control_db: AsyncSession = Depends(get_control_db),
    org: Organization = Depends(get_tenant),
    user: User = Depends(require_roles(ROLE_ADMIN, ROLE_AP_MANAGER)),
    entity_id: uuid.UUID | None = Depends(get_entity_id),
):
    """Force-regenerate the audit summary, ignoring the cached fingerprint.
    Manager/admin only — backs the optional "Regenerate" button in the modal."""
    await ensure_in_entity_scope(db, Invoice, invoice_id, entity_id, detail="Invoice not found")
    invoice = await _load_invoice_for_summary(db, invoice_id)
    return await audit_summary.get_or_build_summary(
        db, control_db, invoice, org_settings=org.settings, force=True
    )


def _buyer_identity_from_org(org: Organization, entity_name: str | None = None):
    """The buyer party (us) for an e-invoice export: the org's company profile
    (`e_invoice.buyer_identity_from_company`, shared with the supplier portal's
    export, decisions §817), named by `organizations.name` (§811) unless an
    entity name overrides it."""
    from app.services.e_invoice import buyer_identity_from_company

    return buyer_identity_from_company(entity_name or org.name, org.settings)


@router.get(
    "/{invoice_id}/einvoice",
    responses=refusal_responses(
        {400: "The e-invoice format is not supported.", 404: "No such invoice."}
    ),
)
async def export_einvoice(
    invoice_id: uuid.UUID,
    format: str = "ubl",
    db: AsyncSession = Depends(get_tenant_db),
    org: Organization = Depends(get_tenant),
    user: User = Depends(require_roles(*ALL_ROLES)),
    entity_id: uuid.UUID | None = Depends(get_entity_id),
):
    """Generate a standards-compliant e-invoice for an invoice.

    Maps the invoice (+ its line items + our org/entity identity as the buyer)
    into the normalized model, asserts it is valid for the requested format
    (422 on failure — an AP user must not emit a non-compliant document), then
    serializes to that format's XML.

    `format` selects the dialect: `ubl` (default, PEPPOL BIS Billing 3.0),
    `cii` (UN/CEFACT Cross-Industry Invoice — the Factur-X / ZUGFeRD dialect),
    or a registered national format — `fatturapa` (IT), `cfdi` (MX), `nfe` (BR),
    `dian` (CO). An unknown format is a 400. The national generators are
    pre-clearance documents; live government clearance (SdI / SAT-PAC / SEFAZ /
    DIAN) is a tracked follow-up — see `docs/e-invoicing.md`.
    """
    await ensure_in_entity_scope(db, Invoice, invoice_id, entity_id, detail="Invoice not found")
    from app.models.entity import Entity
    from app.services.e_invoice import (
        EInvoiceValidationError,
        assert_two_decimal_amounts,
        assert_valid,
        error_payload,
        generate_cii,
        generate_ubl,
        get_country_format,
        invoice_to_einvoice_document,
    )

    # `ubl` / `cii` keep the original built-in path (shared normalized model +
    # `assert_valid` tax guard); any other token resolves a registered national
    # format (None → unsupported).
    builtin_generators = {"ubl": generate_ubl, "cii": generate_cii}
    country_format = None
    if format not in builtin_generators:
        country_format = get_country_format(format)
        if country_format is None:
            raise HTTPException(status_code=400, detail="Unsupported e-invoice format")

    invoice = (
        await db.execute(select(Invoice).where(Invoice.id == invoice_id))
    ).scalar_one_or_none()
    if not invoice:
        raise HTTPException(status_code=404, detail="Invoice not found")

    line_items = list(
        (
            await db.execute(
                select(InvoiceLineItem)
                .where(InvoiceLineItem.invoice_id == invoice_id)
                .order_by(InvoiceLineItem.line_number)
            )
        )
        .scalars()
        .all()
    )

    entity_name: str | None = None
    if invoice.entity_id is not None:
        entity = (
            await db.execute(select(Entity).where(Entity.id == invoice.entity_id))
        ).scalar_one_or_none()
        if entity is not None:
            entity_name = entity.name

    buyer = _buyer_identity_from_org(org, entity_name=entity_name)
    doc = invoice_to_einvoice_document(invoice, line_items, buyer)

    # Every amount must be on the cent grid: EN 16931 allows two decimals
    # (BR-DEC-*) and every generator states amounts at two, so a fils amount
    # would otherwise be rounded on a document a third party receives
    # (decisions §823). Same structured 422 body as the checks below.
    try:
        assert_two_decimal_amounts(doc)
    except EInvoiceValidationError as exc:
        raise HTTPException(status_code=422, detail=exc.payload) from exc

    base = invoice.invoice_number or invoice.id
    if country_format is None:
        # Built-in UBL / CII path — shared tax guard, format-specific generator.
        try:
            assert_valid(doc)
        except EInvoiceValidationError as exc:
            # Structured, PII-free: field path + reason code + the human
            # sentence, in FastAPI's own validation-error item shape. See
            # `e_invoice.validate.error_payload`.
            raise HTTPException(status_code=422, detail=exc.payload) from exc
        xml_bytes = builtin_generators[format](doc)
        media_type = "application/xml"
        tag = "" if format == "ubl" else f"-{format}"
        filename = f"einvoice-{base}{tag}.xml"
    else:
        # National format path — validate via the format, then generate.
        errors = country_format.validate(doc)
        if errors:
            # Same PII-free structured body as the built-in path.
            raise HTTPException(status_code=422, detail=error_payload(errors))
        xml_bytes = country_format.generate(doc)
        media_type = country_format.media_type
        filename = f"einvoice-{base}-{country_format.format_code}.{country_format.file_extension}"

    return Response(
        content=xml_bytes,
        media_type=media_type,
        headers={"Content-Disposition": content_disposition_attachment(filename)},
    )


class PeppolSendRequest(BaseModel):
    receiver_scheme: str  # EAS code, e.g. "9930"
    receiver_value: str  # receiver registered id
    sender_scheme: str | None = None  # falls back to org settings.peppol.sender_scheme
    sender_value: str | None = None  # falls back to org settings.peppol.sender_value


class PeppolSendResponse(BaseModel):
    transmission_id: uuid.UUID
    status: str  # "sent" | "failed" | (existing status on re-send)
    message_id: str | None
    direction: str  # "outbound"
    already_sent: bool  # True when the idempotency short-circuit hit


@router.post(
    "/{invoice_id}/peppol-send",
    response_model=PeppolSendResponse,
    responses=refusal_responses(
        {
            400: "The invoice cannot be sent: a participant id is missing or not valid.",
            404: "No such invoice.",
        }
    ),
)
async def peppol_send(
    invoice_id: uuid.UUID,
    body: PeppolSendRequest,
    db: AsyncSession = Depends(get_tenant_db),
    org: Organization = Depends(get_tenant),
    user: User = Depends(require_roles(ROLE_ADMIN, ROLE_AP_MANAGER, ROLE_CFO)),
    entity_id: uuid.UUID | None = Depends(get_entity_id),
):
    """Transmit an invoice over the PEPPOL network via the configured Access Point.

    Reuses the e-invoice pipeline (map → tax-validate → UBL) then hands the UBL
    to the PEPPOL adapter (mock default; ``as4_gateway`` when configured).
    Idempotent: a second call for the same invoice returns the existing
    transmission with ``already_sent=True`` and does not re-transmit (enforced
    at the data layer by a partial unique index).

    422 on a tax-invalid invoice or an unregistered receiver; 400 on a malformed
    participant id; 404 if the invoice is missing. PII-free error bodies.
    """
    await ensure_in_entity_scope(db, Invoice, invoice_id, entity_id, detail="Invoice not found")
    from app.models.entity import Entity
    from app.services.e_invoice import EInvoiceValidationError
    from app.services.peppol_adapters import ParticipantId, PeppolSendError
    from app.services.peppol_send import (
        live_outbound_transmission,
        resolve_receiver,
        send_invoice_over_peppol,
    )

    # Unlocked pre-checks, before any network: an unapproved invoice is refused
    # and an already-sent one answered `already_sent` without an SMP lookup.
    # Column reads, not the ORM row, so the locked read below is not served
    # stale from the identity map. Both are re-checked under the lock.
    current_status = (
        await db.execute(select(Invoice.status).where(Invoice.id == invoice_id))
    ).scalar_one_or_none()
    if current_status is None:
        raise HTTPException(status_code=404, detail="Invoice not found")
    if current_status not in _PEPPOL_SENDABLE_STATUSES:
        raise HTTPException(status_code=422, detail="invoice_not_approved")
    existing = await live_outbound_transmission(db, invoice_id)
    if existing is not None:
        return _peppol_send_response(existing, already_sent=True)
    # End the read transaction: nothing is held open across the SMP lookup.
    await db.commit()

    # Everything that needs no network next: a malformed participant id or a
    # missing sender is a 400 before any lookup.
    # The Access Point key is sealed (decisions §659): resolve it here, once,
    # for the SMP lookup and the send below.
    from app.services.provider_credentials import org_adapter_config

    peppol_config = await org_adapter_config(org, "peppol") or {}
    sender_scheme = body.sender_scheme or peppol_config.get("sender_scheme")
    sender_value = body.sender_value or peppol_config.get("sender_value")
    if not sender_scheme or not sender_value:
        raise HTTPException(status_code=400, detail="sender participant id is not configured")

    try:
        sender_id = ParticipantId(scheme=str(sender_scheme), value=str(sender_value))
        # Round-trip through parse to validate the scheme format (PII-free error).
        ParticipantId.parse(sender_id.format())
        receiver_id = ParticipantId.parse(f"{body.receiver_scheme}:{body.receiver_value}")
    except ValueError as exc:
        # str(exc) names the field only — never the value (PII-free).
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    # Reserve → commit → call → record (decisions §578). The SMP lookup is a
    # network call, so it runs BEFORE the invoice row is locked; then, under the
    # lock, the status is checked and `send_invoice_over_peppol` reserves the
    # `sending` row and commits it, releasing the lock before the AS4 transmit.
    # The approval recall (`review.recall_refusal`) locks this row too and
    # refuses on any transmission not `failed`, so a send and a recall
    # serialize without holding a lock across the network: the send re-reads
    # the status a recall left, and a recall sees the committed reservation.
    try:
        adapter = await resolve_receiver(peppol_config, receiver_id)
    except PeppolSendError as exc:
        raise HTTPException(status_code=422, detail=exc.code) from exc
    invoice = await get_invoice_for_update(db, invoice_id)

    # PEPPOL transmission is a compliance-significant outbound to a counterparty
    # (inserts a row, emits to the network, writes an audit row) — gate it on AP
    # approval, exactly like the ERP-send / payment-run paths. A new / rejected /
    # failed invoice must not be transmittable.
    if invoice.status not in _PEPPOL_SENDABLE_STATUSES:
        raise HTTPException(status_code=422, detail="invoice_not_approved")

    line_items = list(
        (
            await db.execute(
                select(InvoiceLineItem)
                .where(InvoiceLineItem.invoice_id == invoice_id)
                .order_by(InvoiceLineItem.line_number)
            )
        )
        .scalars()
        .all()
    )

    entity_name: str | None = None
    if invoice.entity_id is not None:
        entity = (
            await db.execute(select(Entity).where(Entity.id == invoice.entity_id))
        ).scalar_one_or_none()
        if entity is not None:
            entity_name = entity.name

    buyer = _buyer_identity_from_org(org, entity_name=entity_name)

    try:
        transmission, already_sent = await send_invoice_over_peppol(
            db,
            invoice=invoice,
            line_items=line_items,
            buyer=buyer,
            sender_id=sender_id,
            receiver_id=receiver_id,
            organization_id=invoice.organization_id,
            entity_id=invoice.entity_id,
            actor_id=user.id,
            peppol_config=peppol_config,
            adapter=adapter,
        )
    except EInvoiceValidationError as exc:
        # Structured + PII-free. The BIS Billing 3.0 conformance pass reports
        # the EN 16931 rule id as the `code` (`due_date: BR-CO-25`) — the same
        # identifier the receiving Access Point's validator names — so it rides
        # both `type` and the message.
        raise HTTPException(status_code=422, detail=exc.payload) from exc
    except PeppolSendError as exc:
        raise HTTPException(status_code=422, detail=exc.code) from exc

    return _peppol_send_response(transmission, already_sent=already_sent)


def _peppol_send_response(transmission, *, already_sent: bool) -> PeppolSendResponse:
    return PeppolSendResponse(
        transmission_id=transmission.id,
        status=transmission.status,
        message_id=transmission.message_id,
        direction=transmission.direction,
        already_sent=already_sent,
    )


class PeppolTransmissionSummary(BaseModel):
    """One `peppol_transmissions` row, PII-free.

    `participant_value` / `sender_value` are the counterparty's and our own
    org / tax ids — they live legitimately on the row and inside the UBL
    payload but never leave it (model docstring), so they are deliberately
    absent here. The schemes are bare registry codes (EAS `9930`), not
    identifiers of anyone.
    """

    id: uuid.UUID
    direction: str  # "outbound" | "inbound"
    status: str  # "sending" | "sent" | "delivered" | "failed"
    provider: str
    participant_scheme: str
    message_id: str | None
    failure_reason: str | None  # PII-free reason code only
    transmitted_at: datetime | None
    created_at: datetime


class PeppolTransmissionListResponse(BaseModel):
    transmissions: list[PeppolTransmissionSummary]


@router.get(
    "/{invoice_id}/peppol-transmissions",
    response_model=PeppolTransmissionListResponse,
    responses=refusal_responses({404: "No such invoice."}),
)
async def list_peppol_transmissions(
    invoice_id: uuid.UUID,
    db: AsyncSession = Depends(get_tenant_db),
    entity_id: uuid.UUID | None = Depends(get_entity_id),
    user: User = Depends(require_roles(*ALL_ROLES)),
):
    """Every PEPPOL transmission recorded for this invoice, newest first.

    A sub-resource rather than a field on the invoice detail: `GET
    /api/invoices/{id}` is the hottest read in the app (list rows, the modal,
    every poll) and PEPPOL concerns a minority of tenants, so a second query
    on every invoice read would be paid by everyone to serve a few. It also
    matches the shape its siblings already use — `/line-items`, `/summary`,
    `/einvoice`, `/chat` all hang off the invoice.

    Exists because `POST /peppol-send` reports `already_sent` on the response
    and nowhere else: the UI could describe the outcome of a send it had just
    made, but on opening an invoice it could not say whether the invoice had
    ever been transmitted, and so said nothing at all.

    Read-gated `ALL_ROLES`, matching `GET /{id}/einvoice` — the same subject,
    read-only, and PII-free. The network-touching `POST /peppol-send` stays
    narrower (admin / ap_manager / cfo).
    """
    invoice = (
        await db.execute(
            apply_entity_scope(select(Invoice).where(Invoice.id == invoice_id), Invoice, entity_id)
        )
    ).scalar_one_or_none()
    if not invoice:
        raise HTTPException(status_code=404, detail="Invoice not found")

    rows = (
        (
            await db.execute(
                select(PeppolTransmission)
                .where(
                    PeppolTransmission.invoice_id == invoice_id,
                    PeppolTransmission.organization_id == invoice.organization_id,
                )
                .order_by(PeppolTransmission.created_at.desc(), PeppolTransmission.id.desc())
            )
        )
        .scalars()
        .all()
    )

    return PeppolTransmissionListResponse(
        transmissions=[
            PeppolTransmissionSummary(
                id=row.id,
                direction=row.direction,
                status=row.status,
                provider=row.provider,
                participant_scheme=row.participant_scheme,
                message_id=row.message_id,
                failure_reason=row.failure_reason,
                transmitted_at=row.transmitted_at,
                created_at=row.created_at,
            )
            for row in rows
        ]
    )


@router.get("/{invoice_id}/line-items", responses=refusal_responses({404: "No such invoice."}))
async def get_invoice_line_items(
    invoice_id: uuid.UUID,
    db: AsyncSession = Depends(get_tenant_db),
    user: User = Depends(get_current_user),
    entity_id: uuid.UUID | None = Depends(get_entity_id),
):
    await ensure_in_entity_scope(db, Invoice, invoice_id, entity_id, detail="Invoice not found")
    from app.models.invoice import InvoiceLineItem

    result = await db.execute(
        select(InvoiceLineItem)
        .where(InvoiceLineItem.invoice_id == invoice_id)
        .order_by(InvoiceLineItem.line_number)
    )
    items = result.scalars().all()
    return [
        {
            "id": str(li.id),
            "line_number": li.line_number,
            "item_code": li.item_code,
            "description": li.description,
            # `is not None`, never truthiness: a zero-rated line's `0.00` tax is
            # a value, and reading it back as null made the next save write NULL.
            "quantity": float(li.quantity) if li.quantity is not None else None,
            "unit_price": json_money(li.unit_price),
            "tax": json_money(li.tax),
            "total": json_money(li.total),
            "gl_account": li.gl_account,
        }
        for li in items
    ]


class _LineItemInput(BaseModel):
    """Validated shape for a single line item posted to PUT /{id}/line-items.

    The handler used to accept ``list[dict]``, which let any payload
    through and threw a 500 on shape mismatches (with a full traceback
    in debug mode). Defining the shape moves shape errors to a clean 422.

    Digits match ``invoice_line_items`` — ``quantity`` ``Numeric(12, 4)``, the
    money columns ``Numeric(18, 3)`` (13 integer digits at the input). Unbounded,
    an over-range value cleared
    validation and raised ``NumericValueOutOfRangeError`` at the flush: the same
    500-that-should-be-a-422 the schema modules carried. Deliberately NOT
    ``ge=0`` — a line can legitimately be a credit or a rebate.
    ``tests/test_schema_decimal_bounds.py`` guards this alongside the
    ``app/schemas/`` models; it walks request bodies wherever they are declared,
    which is what surfaced this one.
    """

    line_number: int | None = None
    item_code: str | None = None
    description: str | None = None
    quantity: Decimal | None = Field(default=None, max_digits=12, decimal_places=4)
    # Up to three places here; the handler then holds each to the invoice's
    # own currency (`refusals.refuse_places_beyond`): a KWD line keeps its
    # fils, a USD one with a third place is still a 422 (decisions §824).
    unit_price: Decimal | None = Field(default=None, max_digits=16, decimal_places=3)
    tax: Decimal | None = Field(default=None, max_digits=16, decimal_places=3)
    total: Decimal | None = Field(default=None, max_digits=16, decimal_places=3)
    gl_account: str | None = None


# Column order shared by the before/after line-item snapshots the line-items PUT
# diffs. Keep the DB SELECT and the in-memory tuple build in this exact order.
_LINE_SNAPSHOT_FIELDS = (
    "line_number",
    "item_code",
    "description",
    "quantity",
    "unit_price",
    "tax",
    "total",
    "gl_account",
)
_LINE_TOTAL_IDX = _LINE_SNAPSHOT_FIELDS.index("total")
_LINE_GL_IDX = _LINE_SNAPSHOT_FIELDS.index("gl_account")


def _canonical_lines(rows) -> list[tuple[str, ...]]:
    """Normalize line-item snapshot rows into sorted, comparable string tuples.

    The two sides come from different places — one from Postgres (`Numeric`
    scale applied: `Decimal("1.0000")`), one straight off the request body
    (`Decimal("1")`) — so a raw tuple comparison would report a change that
    didn't happen. Decimals are compared by VALUE via `normalize()`; NULL gets a
    sentinel so it can't collide with an empty string. Stringifying also makes
    the sort total (raw tuples mixing `None` and `str` raise `TypeError`).
    """

    def _val(v) -> str:
        if v is None:
            return "\x00"
        if isinstance(v, Decimal):
            return format(v.normalize(), "f")
        return str(v)

    return sorted(tuple(_val(v) for v in row) for row in rows)


@router.put(
    "/{invoice_id}/line-items",
    responses=refusal_responses(
        {
            404: "No such invoice.",
            409: "The invoice's lines cannot be changed as it stands, or an AI read is "
            "under way that would replace them (`invoice_still_extracting`).",
        }
    ),
)
async def save_invoice_line_items(
    invoice_id: uuid.UUID,
    body: list[_LineItemInput],
    db: AsyncSession = Depends(get_tenant_db),
    org: Organization = Depends(get_tenant),
    user: User = Depends(require_roles(*INVOICE_ENTRY_ROLES)),
    entity_id: uuid.UUID | None = Depends(get_entity_id),
):
    """Replace all line items for an invoice.

    Line items are financial content, so this carries the same discipline as the
    header ``PATCH``: an append-only audit row, a re-derivation of the invoice's
    warnings, and an explicit reconciliation of the summed lines against the
    header money fields.

    The header ``amount`` is deliberately **not** recomputed from the lines — see
    ``invoice_warnings.reconcile_line_totals`` for why (line ``total`` is
    tax-inclusive on one ingest path and tax-exclusive on another, and lines are
    often partial, so an overwrite would move money with no approval behind it).
    A sum that reconciles under neither convention raises an ``error`` warning
    plus a ``line_total_mismatch`` exception, so the divergence reaches a human
    before the invoice can be approved and paid. The response reports the
    outcome so the editor sees it immediately.

    An exchange rate or anomaly-model answer the checks need is asked with the
    row unlocked (decisions §934).
    """
    return await with_outside_answers(
        db,
        org_settings=org.settings,
        edit=lambda ahead: _save_line_items_locked(
            db, invoice_id, body, org=org, user=user, entity_id=entity_id, ahead=ahead
        ),
    )


async def _save_line_items_locked(
    db: AsyncSession,
    invoice_id: uuid.UUID,
    body: list[_LineItemInput],
    *,
    org: Organization,
    user: User,
    entity_id: uuid.UUID | None,
    ahead: OutsideAnswers,
) -> dict:
    """One attempt at ``PUT /{id}/line-items``; may be run again from the top."""
    await ensure_in_entity_scope(db, Invoice, invoice_id, entity_id, detail="Invoice not found")
    from app.models.invoice import InvoiceLineItem

    # Row-lock the invoice: the delete-and-reinsert below is not atomic on its
    # own, and the status guard right after must not be read from a stale row.
    invoice = await get_invoice_for_update(db, invoice_id)
    refuse_entry_only_outside_window(user, invoice)
    await refuse_edit_under_a_read(db, invoice)
    # Line items are financial content — frozen once the invoice is approved
    # (the approved amount was signed off; payment reads it), including at a
    # failed ERP push after approval. See `invoice_entry.financial_lock_refusal`.
    locked = financial_lock_refusal(invoice)
    if locked is not None:
        raise HTTPException(status_code=409, detail=locked)
    # The body carries no currency: each line is held to the invoice's own,
    # so an unchanged extracted KWD line echoed back with its fils is kept
    # and a USD line with a third place is refused (decisions §824).
    for i, item in enumerate(body):
        refuse_places_beyond(
            ((f"{i}.{name}", getattr(item, name)) for name in _LINE_MONEY),
            invoice.currency,
        )
    # An invoice with a payment row keeps its lines' figures; descriptions,
    # item codes and line GL coding stay editable (decisions §857).
    await refuse_money_edit_with_payments(db, invoice, lines=body)

    # Snapshot the outgoing lines. The audit row reports counts + exact Decimal
    # totals + GL codes (never a float; never the free-form line text), but the
    # change DETECTION compares every column — a re-code that swaps a GL account
    # without moving the count or the total is still a change the trail must
    # record.
    before_rows = [
        tuple(r)
        for r in (
            await db.execute(
                select(*(getattr(InvoiceLineItem, f) for f in _LINE_SNAPSHOT_FIELDS)).where(
                    InvoiceLineItem.invoice_id == invoice_id
                )
            )
        ).all()
    ]
    before_totals = [r[_LINE_TOTAL_IDX] for r in before_rows if r[_LINE_TOTAL_IDX] is not None]
    before = {
        "line_item_count": len(before_rows),
        "line_items_total": sum(before_totals, Decimal("0")) if before_totals else None,
        "gl_accounts": sorted({r[_LINE_GL_IDX] for r in before_rows if r[_LINE_GL_IDX]}),
    }

    # A line GL code must resolve in the invoice's own chart — never another
    # entity's, and an active account of it whenever it has any — the same rule
    # the header PATCH applies (`services/gl_chart`, decisions §194/§199). Only
    # codes NEW to the invoice's lines are checked: this is a delete-and-reinsert
    # of the whole set, so a code merely carried over from the previous lines
    # (even one whose account has since been retired) is not a coding decision.
    await refuse_gl_codes_outside_chart(
        db,
        organization_id=invoice.organization_id,
        entity_id=invoice.entity_id,
        codes={item.gl_account for item in body if item.gl_account} - set(before["gl_accounts"]),
        on_lines=True,
    )

    # Every refusal is behind us and nothing is audited yet. The rate and the
    # anomaly rule read the header only, which this save does not change.
    ahead = await settle(db, invoice, org_settings=org.settings, known=ahead)

    # Delete existing line items
    await db.execute(sa_delete(InvoiceLineItem).where(InvoiceLineItem.invoice_id == invoice_id))

    # Insert new line items
    new_total: Decimal | None = None
    after_rows: list[tuple] = []
    for i, item in enumerate(body):
        line_number = item.line_number if item.line_number is not None else i + 1
        li = InvoiceLineItem(
            invoice_id=invoice_id,
            line_number=line_number,
            item_code=item.item_code,
            description=item.description,
            quantity=item.quantity,
            unit_price=item.unit_price,
            tax=item.tax,
            total=item.total,
            gl_account=item.gl_account,
        )
        db.add(li)
        after_rows.append(
            (
                line_number,
                item.item_code,
                item.description,
                item.quantity,
                item.unit_price,
                item.tax,
                item.total,
                item.gl_account,
            )
        )
        if item.total is not None:
            new_total = item.total if new_total is None else new_total + item.total
    await db.flush()
    lines_changed = _canonical_lines(before_rows) != _canonical_lines(after_rows)
    if lines_changed:
        # Lines keyed into a failed read are keying it as much as a header
        # field is (decisions §697): the same takeover and preparer stamp as
        # `PATCH`. Before the refresh below, so it judges the draft.
        from app.services.workflow_engine import record_hand_keying

        await record_hand_keying(db, invoice, actor_id=user.id, via="line_items")

    after = {
        "line_item_count": len(body),
        "line_items_total": new_total,
        "gl_accounts": sorted({r[_LINE_GL_IDX] for r in after_rows if r[_LINE_GL_IDX]}),
    }

    # Re-derive every warning this invoice owns. The lines feed PO-match
    # variance, price variance and the new line-total reconciliation, all of
    # which were computed against the PREVIOUS lines until now.
    await refresh_warnings(db, invoice, org_settings=org.settings, ahead=ahead)
    mismatch = reconcile_line_totals(invoice, new_total) if new_total is not None else None

    # SOX change history: the lines moved, so the trail must say so. PII-free —
    # counts, exact string-Decimal money and GL codes only (the same shape
    # `bulk_recode_gl` records). Written whenever ANY column moved, even when
    # the count and the total are unchanged.
    if lines_changed:
        stamp_entry_editor(user, invoice)
        # The lines are this invoice's content, but they live in another table,
        # so a re-coded or re-described line with the same totals moves no
        # header column and `onupdate` never fires. Move the version by hand:
        # it is what an approval is bound to (`api/invoice_version.py`), and an
        # approver holding the pre-edit version must be refused, not approve
        # these lines unseen (decisions §263).
        invoice.updated_at = func.now()
        field_diff = build_field_diff(
            before, after, ["line_item_count", "line_items_total", "gl_accounts"]
        )
        await dispatch_audit(
            db,
            correlation_id=invoice.correlation_id,
            organization_id=invoice.organization_id,
            actor_id=user.id,
            action="invoice.line_items_edited",
            entity_type="invoice",
            entity_id=invoice.id,
            details={
                "changes": field_diff,
                "header_amount": str(invoice.amount),
                "reconciles_with_header": mismatch is None,
            },
        )

    await db.commit()
    await db.refresh(invoice, ["updated_at", "amount"])
    return {
        "saved": len(body),
        # Exact decimal strings — never float (project invariant: money is exact).
        "line_items_total": str(new_total) if new_total is not None else None,
        "header_amount": str(invoice.amount),
        "reconciles_with_header": mismatch is None,
        # The invoice's version after this save, so a client that edited the
        # lines can keep approving the invoice it now shows.
        "updated_at": invoice.updated_at.isoformat(),
    }


@router.post("", response_model=InvoiceResponse, status_code=status.HTTP_201_CREATED)
async def create_invoice(
    body: InvoiceCreate,
    db: AsyncSession = Depends(get_tenant_db),
    org: Organization = Depends(get_tenant),
    user: User = Depends(require_roles(*INVOICE_ENTRY_ROLES)),
    entity_id: uuid.UUID = Depends(get_write_entity_id),
):
    """Key an invoice in by hand.

    An exchange rate or anomaly-model answer its checks need is asked with no
    tenant transaction open (decisions §975): the attempt that found it needed
    one is rolled back, invoice and all, and the create runs again.
    """
    return await with_outside_answers(
        db,
        org_settings=org.settings,
        edit=lambda ahead: _create_invoice_once(
            db, body, org=org, user=user, entity_id=entity_id, ahead=ahead
        ),
    )


async def _create_invoice_once(
    db: AsyncSession,
    body: InvoiceCreate,
    *,
    org: Organization,
    user: User,
    entity_id: uuid.UUID,
    ahead: OutsideAnswers,
) -> InvoiceResponse:
    """One attempt at ``POST /invoices``; may be run again from the top."""
    # The code is resolved against the chart of the entity this invoice lands
    # under — never another subsidiary's, and an active account of it whenever
    # it has any (`services/gl_chart`, decisions §194/§199).
    await refuse_gl_codes_outside_chart(
        db, organization_id=org.id, entity_id=entity_id, codes=[body.gl_account]
    )
    refuse_due_before_invoice_date(body.invoice_date, body.due_date)
    # A create states its currency: an omitted, blank or malformed code is the
    # coded 422, never a USD default (decisions §473).
    currency = invoice_currency(body.currency, creating=True)
    invoice = Invoice(
        organization_id=org.id,
        entity_id=entity_id,
        # Same authorship tracking a file upload gets (app/api/workflow.py) —
        # manual entry is not exempt from segregation of duties. Without this,
        # `approval_chain.violates_segregation` treats every hand-keyed invoice
        # as NULL-uploader "pre-existing" and lets the creator self-approve.
        uploaded_by_id=user.id,
        invoice_number=body.invoice_number,
        vendor_name=body.vendor,
        description=body.description,
        amount=body.amount,
        currency=currency,
        invoice_date=body.invoice_date,
        received_date=body.received_date,
        due_date=body.due_date,
        payment_terms=body.payment_terms,
        # Always enter the workflow at `new`; status is not caller-settable on
        # create (see InvoiceCreate). Reaching any later state goes through the
        # transition endpoints + state machine, never a create payload.
        status=DBInvoiceStatus.new,
        po_number=body.po_number,
        subtotal=body.subtotal,
        tax_amount=body.tax_amount,
        discount_amount=body.discount_amount,
        shipping_amount=body.shipping_amount,
        remit_to_address=body.remit_to_address,
        bill_to_address=body.bill_to_address,
        vendor_address=body.vendor_address,
        vendor_tax_id=body.vendor_tax_id,
        ship_to_address=body.ship_to_address,
        tax_rate=body.tax_rate,
        payment_method=body.payment_method,
        reference_number=body.reference_number,
        notes=body.notes,
        gl_account=body.gl_account,
        cost_center=body.cost_center,
        department=body.department,
        project=body.project,
    )
    db.add(invoice)
    await db.flush()
    # Resolve the vendor LINK, not just the typed-in name. Manual entry runs no
    # extraction, so nothing else would ever populate `vendor_id` — and an
    # invoice with a NULL `vendor_id` is an invoice whose vendor cannot be
    # proven, which is exactly what the credit-memo vendor guard needs to
    # compare against (see app/api/credit_memos.py). Same matcher the extraction
    # pipeline uses, so a manual entry and an extracted one land on the same
    # vendor row; an unmatched name creates an `unverified` vendor stamped
    # `source="manual"` for an AP steward to confirm.
    _, vendor_action = await match_and_link_vendor(db, invoice, org.id, source="manual")
    # Every refusal is behind us, the vendor link the anomaly rule reads is
    # resolved, and nothing is audited yet.
    ahead = await settle(db, invoice, org_settings=org.settings, known=ahead)
    # Manual entry is the one ingest path that produced NO audit row at all: the
    # invoice stays at `new`, so `transition_invoice` never fires, and every
    # sibling path (`invoice.uploaded`, `invoice.file_attached`,
    # `invoice.edited`) audits. A SOX export therefore opened at
    # `invoice.approved` with the creation event, its actor and its timestamp
    # missing. PII-free — the invoice number, the exact-string amount, the
    # currency and the vendor-LINK outcome, matching what
    # `services/recurring_invoices` records for a generated invoice.
    await dispatch_audit(
        db,
        correlation_id=invoice.correlation_id,
        organization_id=org.id,
        actor_id=user.id,
        action="invoice.created",
        entity_type="invoice",
        entity_id=invoice.id,
        details={
            "source": "manual",
            "invoice_number": invoice.invoice_number,
            # Exact decimal string — money is never a float on the wire.
            "amount": str(invoice.amount),
            "currency": invoice.currency,
            "vendor_action": vendor_action,
            "status": DBInvoiceStatus.new.value,
        },
    )
    # Run the same duplicate/fraud detection every extracted invoice gets.
    # Manual entry runs no extraction, so without this the exact-match
    # duplicate check, round-amount/rush-payment heuristics, etc. are dark
    # for the entire create-then-approve path — a byte-identical resubmission
    # could clear approval with zero warning or exception.
    await refresh_warnings(db, invoice, org_settings=org.settings, ahead=ahead)
    # Snapshot the active workflow definition onto this invoice so any
    # later config edits don't retroactively change its routing.
    await create_workflow_instance(db, invoice)
    # Re-fetch with extraction_results eager-loaded so InvoiceResponse.from_db
    # → _priors_summary doesn't trigger an async-illegal lazy load.
    result = await db.execute(
        select(Invoice)
        .options(selectinload(Invoice.extraction_results))
        .where(Invoice.id == invoice.id)
    )
    invoice = result.scalar_one()
    return InvoiceResponse.from_db(invoice)


def _refuse_locked_document(invoice: Invoice) -> None:
    """409 ``invoice_document_locked`` from the file routes once the document is
    frozen (`invoice_entry.document_locked`). The verdict the modal reads is
    `invoice_entry.manage_file_refusal`, built on the same check."""
    refused = document_lock_refusal(invoice)
    if refused is not None:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=refused)


@router.post(
    "/{invoice_id}/file",
    response_model=InvoiceResponse,
    status_code=status.HTTP_201_CREATED,
    responses=refusal_responses(
        {
            400: "The file was refused (type, size or content).",
            404: "No such invoice.",
            409: "The invoice already has a file, or its document is locked.",
        }
    ),
)
async def attach_invoice_file(
    invoice_id: uuid.UUID,
    file: UploadFile = File(...),
    db: AsyncSession = Depends(get_tenant_db),
    org: Organization = Depends(get_tenant),
    user: User = Depends(require_roles(*INVOICE_ENTRY_ROLES)),
    org_id: uuid.UUID = Depends(get_org_id),
    entity_id: uuid.UUID | None = Depends(get_entity_id),
):
    """Attach a source file to a manually-entered invoice that has none yet.

    Manual entry (``create_invoice``) never runs extraction, so a caller who
    wants to keep the source document alongside a manually-keyed invoice
    attaches it as a second step. Attach-only: refuses once the invoice
    already has a file rather than silently replacing it (`PUT` replaces).
    Refused once the document is frozen (`invoice_document_locked`, from
    `approved` on): a document added after sign-off is one nobody approved
    against (decisions §363).
    """
    await ensure_in_entity_scope(db, Invoice, invoice_id, entity_id, detail="Invoice not found")
    # Row-locked: the entry-window guard and the editor stamp below must not
    # be read from a row a concurrent approval or edit is changing.
    invoice = await get_invoice_for_update(db, invoice_id)
    refuse_entry_only_outside_window(user, invoice)
    if invoice.file_key:
        raise HTTPException(status_code=409, detail="Invoice already has a file attached.")
    _refuse_locked_document(invoice)

    try:
        # Versioned: a document removed earlier is kept under its own key, and a
        # new upload of the same name must not overwrite it.
        file_key, file_url, file_sha256 = await upload_invoice_file(
            org_id, invoice.id, file, versioned=True
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=upload_refusal_detail(exc))

    invoice.file_key = file_key
    invoice.file_url = file_url
    invoice.file_sha256 = file_sha256
    stamp_entry_editor(user, invoice)
    # The file alone can say it is a copy of a document already stored on
    # another bill in this entity (sandbox journey F05, decisions §772).
    await refresh_document_duplicate(db, invoice, org_settings=org.settings)
    await dispatch_audit(
        db,
        correlation_id=invoice.correlation_id,
        organization_id=invoice.organization_id,
        actor_id=user.id,
        action="invoice.file_attached",
        entity_type="invoice",
        entity_id=invoice.id,
        details={
            "filename": invoice_file_display_name(file_key),
            "file_key": file_key,
            "content_type": file.content_type,
        },
    )
    await db.flush()
    result = await db.execute(
        select(Invoice)
        .options(selectinload(Invoice.extraction_results))
        .where(Invoice.id == invoice.id)
    )
    invoice = result.scalar_one()
    return InvoiceResponse.from_db(invoice)


@router.put(
    "/{invoice_id}/file",
    response_model=InvoiceResponse,
    status_code=status.HTTP_200_OK,
    responses=refusal_responses(
        {
            400: "The file was refused (type, size or content).",
            404: "No such invoice, or it has no file to replace.",
            409: "The invoice's document is locked.",
        }
    ),
)
async def replace_invoice_file(
    invoice_id: uuid.UUID,
    file: UploadFile = File(...),
    db: AsyncSession = Depends(get_tenant_db),
    org: Organization = Depends(get_tenant),
    user: User = Depends(require_roles(*INVOICE_ENTRY_ROLES)),
    org_id: uuid.UUID = Depends(get_org_id),
    entity_id: uuid.UUID | None = Depends(get_entity_id),
):
    """Replace an invoice's existing file — the companion to `attach_invoice_file`.

    `attach_invoice_file` only works when the invoice has no file yet; this
    endpoint is the reverse — it requires one to already be present (404
    otherwise, pointing the caller at attach instead) and swaps it for a new
    upload. Refused once the document is frozen (`invoice_document_locked`, from
    `approved` on, with the financial fields). Before that the superseded object
    is KEPT, under its own key, and the audit row names it
    (``previous_file_key``): a reviewer may have read it, and a rejection may
    have been made against it (decisions §363).
    """
    await ensure_in_entity_scope(db, Invoice, invoice_id, entity_id, detail="Invoice not found")
    # Row-locked for the same reason as attach.
    invoice = await get_invoice_for_update(db, invoice_id)
    # A clerk may swap a wrongly-uploaded document before submitting; after it,
    # the file is the evidence an approver reviews and signs against.
    refuse_entry_only_outside_window(user, invoice)
    if not invoice.file_key:
        raise HTTPException(status_code=404, detail="No file to replace. Use upload to attach one.")
    _refuse_locked_document(invoice)

    old_file_key = invoice.file_key
    try:
        # Versioned, so the new object never lands on the key of the one it
        # supersedes (or of any earlier version) when the filenames match.
        file_key, file_url, file_sha256 = await upload_invoice_file(
            org_id, invoice.id, file, versioned=True
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=upload_refusal_detail(exc))

    invoice.file_key = file_key
    invoice.file_url = file_url
    invoice.file_sha256 = file_sha256
    stamp_entry_editor(user, invoice)
    # The file alone can say it is a copy of a document already stored on
    # another bill in this entity (sandbox journey F05, decisions §772).
    await refresh_document_duplicate(db, invoice, org_settings=org.settings)
    await dispatch_audit(
        db,
        correlation_id=invoice.correlation_id,
        organization_id=invoice.organization_id,
        actor_id=user.id,
        action="invoice.file_replaced",
        entity_type="invoice",
        entity_id=invoice.id,
        details={
            "previous_filename": invoice_file_display_name(old_file_key),
            # The superseded object, kept: the audit row is its reference.
            # Storage keys carry ids and the sanitized filename only.
            "previous_file_key": old_file_key,
            "filename": invoice_file_display_name(file_key),
            "file_key": file_key,
            "content_type": file.content_type,
        },
    )
    await db.commit()
    result = await db.execute(
        select(Invoice)
        .options(selectinload(Invoice.extraction_results))
        .where(Invoice.id == invoice.id)
    )
    invoice = result.scalar_one()
    return InvoiceResponse.from_db(invoice)


@router.delete(
    "/{invoice_id}/file",
    response_model=InvoiceResponse,
    status_code=status.HTTP_200_OK,
    responses=refusal_responses(
        {404: "No such invoice, or it has no file.", 409: "The invoice's document is locked."}
    ),
)
async def delete_invoice_file(
    invoice_id: uuid.UUID,
    db: AsyncSession = Depends(get_tenant_db),
    org: Organization = Depends(get_tenant),
    user: User = Depends(require_roles(*INVOICE_ENTRY_ROLES)),
    entity_id: uuid.UUID | None = Depends(get_entity_id),
):
    """Remove an invoice's file without replacing it.

    Detaches the document from the invoice; the stored object is KEPT and the
    audit row names it (``file_key``), as for a replace (decisions §363).
    Refused once the document is frozen (`invoice_document_locked`).
    """
    await ensure_in_entity_scope(db, Invoice, invoice_id, entity_id, detail="Invoice not found")
    invoice = await get_invoice_for_update(db, invoice_id)
    refuse_entry_only_outside_window(user, invoice)
    if not invoice.file_key:
        raise HTTPException(status_code=404, detail="No file to delete.")
    _refuse_locked_document(invoice)

    detached_file_key = invoice.file_key
    invoice.file_key = None
    invoice.file_url = None
    # No document, no digest: a bill holding nothing can neither duplicate a
    # file nor be the original another upload is flagged against.
    invoice.file_sha256 = None
    await refresh_document_duplicate(db, invoice, org_settings=org.settings)
    stamp_entry_editor(user, invoice)
    await dispatch_audit(
        db,
        correlation_id=invoice.correlation_id,
        organization_id=invoice.organization_id,
        actor_id=user.id,
        action="invoice.file_deleted",
        entity_type="invoice",
        entity_id=invoice.id,
        details={
            "filename": invoice_file_display_name(detached_file_key),
            "file_key": detached_file_key,
        },
    )
    await db.commit()
    result = await db.execute(
        select(Invoice)
        .options(selectinload(Invoice.extraction_results))
        .where(Invoice.id == invoice.id)
    )
    invoice = result.scalar_one()
    return InvoiceResponse.from_db(invoice)


#: Header and line money an invoice's currency governs (decisions §823).
_HEADER_MONEY = ("amount", "subtotal", "tax_amount", "discount_amount", "shipping_amount")
_LINE_MONEY = ("unit_price", "tax", "total")


async def refuse_places_beyond_currency(
    db: AsyncSession, invoice: Invoice, update_data: dict
) -> None:
    """Hold every money figure to the currency the invoice will have after
    this edit: the body's, else its stored one (decisions §823).

    A body without a currency cannot be checked by the schema, so an amount of
    ``1.234`` on a stored KWD invoice is accepted here and on a USD one
    refused. A currency change re-judges the figures the edit does NOT touch,
    header and lines: re-coding a KWD ``1234.567`` invoice to USD is a 422
    naming the field, never a silent round to ``1234.57`` of money nobody
    edited."""
    currency = update_data.get("currency", invoice.currency)
    recoded = "currency" in update_data and currency != invoice.currency
    for name in _HEADER_MONEY:
        if name in update_data:
            value = update_data[name]
        elif recoded:
            value = getattr(invoice, name)
        else:
            continue
        if excess_places(value, currency):
            raise places_refusal(name, currency)
    if not recoded:
        return
    rows = (
        await db.execute(
            select(*(getattr(InvoiceLineItem, n) for n in _LINE_MONEY)).where(
                InvoiceLineItem.invoice_id == invoice.id
            )
        )
    ).all()
    for row in rows:
        for name, value in zip(_LINE_MONEY, row, strict=True):
            if excess_places(value, currency):
                raise places_refusal(f"line_items.{name}", currency)


@router.patch(
    "/{invoice_id}",
    response_model=InvoiceResponse,
    responses=refusal_responses(
        {
            404: "No such invoice.",
            409: "The invoice cannot be edited as it stands, it changed since it was loaded, "
            "or an AI read is under way that would replace the edit "
            "(`invoice_still_extracting`).",
        }
    ),
)
async def update_invoice(
    invoice_id: uuid.UUID,
    body: InvoiceUpdate,
    db: AsyncSession = Depends(get_tenant_db),
    org: Organization = Depends(get_tenant),
    user: User = Depends(require_roles(*INVOICE_ENTRY_ROLES)),
    entity_id: uuid.UUID | None = Depends(get_entity_id),
):
    """Edit an invoice's header. An exchange rate or anomaly-model answer its
    checks need is asked with the row unlocked (decisions §934)."""
    return await with_outside_answers(
        db,
        org_settings=org.settings,
        edit=lambda ahead: _update_invoice_locked(
            db, invoice_id, body, org=org, user=user, entity_id=entity_id, ahead=ahead
        ),
    )


async def _update_invoice_locked(
    db: AsyncSession,
    invoice_id: uuid.UUID,
    body: InvoiceUpdate,
    *,
    org: Organization,
    user: User,
    entity_id: uuid.UUID | None,
    ahead: OutsideAnswers,
) -> InvoiceResponse:
    """One attempt at ``PATCH /invoices/{id}``; may be run again from the top."""
    await ensure_in_entity_scope(db, Invoice, invoice_id, entity_id, detail="Invoice not found")
    # Row-locked read (same pattern as every status transition —
    # `get_invoice_for_update` — and needed here for the same reason: without
    # the lock, two concurrent PATCHes can both read the pre-edit row, both
    # pass the `expected_updated_at` check against it, and the second commit
    # still silently clobbers the first). Also does the selectinload +
    # 404 `get_invoice` needs.
    invoice = await get_invoice_for_update(db, invoice_id)
    if invoice.status in IMMUTABLE_STATUSES:
        raise HTTPException(status_code=409, detail="Cannot update invoice in this status")
    # A clerk enters and codes an invoice until they submit it; the metadata clean-up
    # a manager may still do in the `approved` window is not theirs.
    refuse_entry_only_outside_window(user, invoice)

    update_data = body.model_dump(exclude_unset=True)
    # Optimistic-concurrency guard (If-Unmodified-Since style). Omitted
    # entirely → unchanged behavior (every caller that predates this field).
    # Supplied → must match the row's CURRENT `updated_at`, taken under the
    # row lock above, or refuse rather than overwrite a change the client
    # never saw. Popped out of `update_data` immediately — it's a request
    # concurrency token, not an `Invoice` column, and the generic
    # `setattr(invoice, field, value)` loop below has no idea it isn't one.
    expected_updated_at = update_data.pop("expected_updated_at", None)
    if expected_updated_at is not None:
        if not matches_loaded_version(invoice, expected_updated_at):
            raise HTTPException(
                status_code=409,
                detail=coded_refusal(
                    INVOICE_STALE_EDIT,
                    "This invoice was modified since you loaded it. "
                    "Reload and reapply your changes.",
                ),
            )
    # After the stale check: a client that loaded the invoice before the read
    # began is told to reload, and then finds it locked with the reason. Every
    # field, not only the money: a read rewrites the description, the addresses
    # and the GL code too.
    await refuse_edit_under_a_read(db, invoice)
    # An approved invoice is financially frozen — the signed-off amount is what
    # the payment run pays — and so is one whose ERP push failed after approval
    # (`/retry-erp` re-pushes it unapproved). Non-financial edits (notes,
    # addresses, GL coding) stay allowed there so AP can keep cleaning up
    # metadata. (Past ERP-send the IMMUTABLE_STATUSES check above has already
    # blocked the whole edit.)
    if _FINANCIAL_FIELDS & set(update_data):
        locked = financial_lock_refusal(invoice)
        if locked is not None:
            raise HTTPException(status_code=409, detail=locked)
    # A GL code NEW to this invoice must resolve in the invoice's own chart
    # (shared ∪ its entity): not another subsidiary's, and an active account of
    # it whenever it has any (`services/gl_chart`, decisions §194/§199). Only a
    # changed value is checked: a save that echoes the stored code back is not a
    # coding decision, and refusing it would freeze an invoice whose account was
    # retired after it was coded — an unrelated edit must still go through.
    new_gl = update_data.get("gl_account")
    if new_gl and new_gl != invoice.gl_account:
        await refuse_gl_codes_outside_chart(
            db,
            organization_id=invoice.organization_id,
            entity_id=invoice.entity_id,
            codes=[new_gl],
        )
    # An edit may change the currency, never clear it: a blank, a `null` or a
    # malformed code is a coded 422, never `""` written to the NOT NULL column
    # as "no currency" (decisions §457, §460). Only when the edit names it,
    # so a legacy row already holding `""` stays editable for everything else.
    if "currency" in update_data:
        update_data["currency"] = invoice_currency(update_data["currency"])
    await refuse_recode_with_payments(db, invoice, update_data)
    await refuse_money_edit_with_payments(db, invoice, header=update_data)
    await refuse_places_beyond_currency(db, invoice, update_data)
    # Map frontend field name to DB column
    if "vendor" in update_data:
        update_data["vendor_name"] = update_data.pop("vendor")
    # `status` is intentionally NOT an editable field here (it was removed from
    # InvoiceUpdate). A status change is a workflow transition — it must run
    # through validate_transition + segregation + thresholds + the CFO gate +
    # the approval signature + the immutable audit row, all of which live on the
    # dedicated transition endpoints (services.review / workflow_engine). A bare
    # setattr here would bypass every one of them. Defensively drop it in case a
    # caller smuggles it in (Pydantic already strips it from update_data, so this
    # is belt-and-suspenders against a future schema edit re-adding the field).
    update_data.pop("status", None)

    # Capture a per-field before/after diff for the audit trail (SOX change
    # history). Money fields serialise as string-Decimal inside the diff.
    if update_data.keys() & {"invoice_date", "due_date"}:
        # Judged on the pair as it will stand, so an edit that fixes one date
        # while the other is still wrong is refused, and one that corrects
        # either is not.
        refuse_due_before_invoice_date(
            update_data.get("invoice_date", invoice.invoice_date),
            update_data.get("due_date", invoice.due_date),
        )
    payee_before = payee_of(invoice)
    before = {field: getattr(invoice, field, None) for field in update_data}
    for field, value in update_data.items():
        setattr(invoice, field, value)
    if invoice.vendor_name != before.get("vendor_name", invoice.vendor_name):
        invoice.vendor_name_origin = "given"  # typed here (decisions §1040)

    # Re-resolve the vendor LINK whenever the vendor name is (re)saved and the
    # link is stale or absent. `vendor_id` — not `vendor_name` — is what the
    # credit-memo vendor guard compares against, so a rename that left the old
    # link in place would let vendor A's credit apply to what is now vendor B's
    # invoice, and an invoice that never got a link at all (manual entry keyed
    # in before create_invoice resolved one) could never be credited. Re-saving
    # the vendor name is therefore also the supported, audited way to resolve a
    # legacy unlinked invoice — no backfill migration guesses at it.
    #
    # Clearing the name clears the LINK too. `match_and_link_vendor` no-ops on a
    # blank name, which would otherwise leave a nameless invoice still pointing
    # at the previous vendor — a link nothing visible corroborates, yet one the
    # credit guard would happily accept. Blank name → no provable vendor → NULL,
    # i.e. un-creditable until someone names the vendor again.
    diff_fields = list(update_data.keys())
    if "vendor_name" in update_data and (
        before.get("vendor_name") != invoice.vendor_name or invoice.vendor_id is None
    ):
        before["vendor_id"] = invoice.vendor_id
        if (invoice.vendor_name or "").strip():
            await match_and_link_vendor(db, invoice, org.id, source="manual")
        else:
            invoice.vendor_id = None
        diff_fields.append("vendor_id")

    # A credit memo already applied here was checked against this invoice's
    # vendor, currency and balance when it was applied, and can never be undone.
    # Re-saving any of those must not quietly break that pairing (decisions §214).
    # An invoice with a payment row keeps its payee, judged on the link the
    # re-save above resolved (decisions §857).
    await refuse_payee_change_with_payments(db, invoice, payee_before)

    if update_data.keys() & {"vendor_name", "currency", "amount"}:
        await refuse_edit_stranding_applied_credits(
            db, invoice, currency_edited="currency" in update_data
        )

    # Every refusal is behind us and nothing is audited yet.
    ahead = await settle(db, invoice, org_settings=org.settings, known=ahead)

    after = {field: getattr(invoice, field, None) for field in diff_fields}

    field_diff = build_field_diff(before, after, diff_fields)
    if field_diff:
        stamp_entry_editor(user, invoice)
        await dispatch_audit(
            db,
            correlation_id=invoice.correlation_id,
            organization_id=invoice.organization_id,
            actor_id=user.id,
            action="invoice.edited",
            entity_type="invoice",
            entity_id=invoice.id,
            details={"changes": field_diff},
        )
        # Level sign-offs already on a multi-level chain were given to the
        # figures / payee / routing this edit just changed: discard them and
        # re-route, so the chain cannot complete on the old routing.
        from app.services.review import reset_signed_chain_on_change

        await reset_signed_chain_on_change(
            db,
            invoice,
            actor_id=user.id,
            changed_fields=field_diff.keys(),
            org_settings=org.settings,
        )
        # Keying in a document the AI could not read takes it out of `failed`
        # and into draft, where Submit for review lives, and makes whoever keys
        # it a preparer while it is a draft (decisions §697). A no-op for every
        # other invoice.
        from app.services.workflow_engine import record_hand_keying

        await record_hand_keying(db, invoice, actor_id=user.id, via="edit")

    await refresh_warnings(db, invoice, org_settings=org.settings, ahead=ahead)
    await db.flush()
    # The in-memory `invoice` already reflects setattr + refresh_warnings,
    # and selectinload(extraction_results) was applied on the initial fetch
    # at the top of this function. Build the response directly from it —
    # re-selecting hits the session's identity map and could surface stale
    # state in some pool/connection interleavings.
    return InvoiceResponse.from_db(invoice)


class LinkContractRequest(BaseModel):
    contract_id: str


@router.post(
    "/{invoice_id}/link-contract",
    response_model=InvoiceResponse,
    responses=refusal_responses(
        {
            400: "The contract id is not a valid id.",
            404: "No such invoice, or no such contract in the invoice's entity.",
        }
    ),
)
async def link_contract(
    invoice_id: uuid.UUID,
    body: LinkContractRequest,
    db: AsyncSession = Depends(get_tenant_db),
    org: Organization = Depends(get_tenant),
    user: User = Depends(require_roles(ROLE_ADMIN, ROLE_AP_MANAGER, ROLE_CFO)),
    entity_id: uuid.UUID | None = Depends(get_entity_id),
):
    """Attribute this invoice's spend to a contract.

    Linking is allowed in any invoice status (spend attribution on a paid
    invoice is exactly when you want it). Re-running ``refresh_warnings``
    recomputes the contract-compliance flags for the new link.

    An exchange rate or anomaly-model answer that refresh needs is asked with
    the row unlocked (decisions §975).
    """
    return await with_outside_answers(
        db,
        org_settings=org.settings,
        edit=lambda ahead: _set_contract_link_locked(
            db, invoice_id, body.contract_id, org=org, user=user, entity_id=entity_id, ahead=ahead
        ),
    )


@router.post(
    "/{invoice_id}/unlink-contract",
    response_model=InvoiceResponse,
    responses=refusal_responses({404: "No such invoice."}),
)
async def unlink_contract(
    invoice_id: uuid.UUID,
    db: AsyncSession = Depends(get_tenant_db),
    org: Organization = Depends(get_tenant),
    user: User = Depends(require_roles(ROLE_ADMIN, ROLE_AP_MANAGER, ROLE_CFO)),
    entity_id: uuid.UUID | None = Depends(get_entity_id),
):
    """Take this invoice off its contract. Outside answers as for the link."""
    return await with_outside_answers(
        db,
        org_settings=org.settings,
        edit=lambda ahead: _set_contract_link_locked(
            db, invoice_id, None, org=org, user=user, entity_id=entity_id, ahead=ahead
        ),
    )


async def _set_contract_link_locked(
    db: AsyncSession,
    invoice_id: uuid.UUID,
    contract_id: str | None,
    *,
    org: Organization,
    user: User,
    entity_id: uuid.UUID | None,
    ahead: OutsideAnswers,
) -> InvoiceResponse:
    """One attempt at linking (``contract_id``) or unlinking (``None``) a
    contract; may be run again from the top."""
    await ensure_in_entity_scope(db, Invoice, invoice_id, entity_id, detail="Invoice not found")
    # Row-lock the invoice: the refresh below rewrites its warnings and may
    # lock its reporting amount, and an edit landing between an unlocked read
    # and this save would have both worked out from the row as it was.
    invoice = await get_invoice_for_update(db, invoice_id)

    contract_uuid: uuid.UUID | None = None
    contract: Contract | None = None
    if contract_id is not None:
        try:
            contract_uuid = uuid.UUID(contract_id)
        except ValueError:
            raise HTTPException(status_code=400, detail="Invalid contract_id")
        # The contract must sit in the INVOICE's entity (or be unstamped), as a
        # contract's own vendor link is (`vendor_matching.get_vendor_in_scope`):
        # an id-only lookup attributed subsidiary A's spend to B's contract,
        # from A's selector or the consolidated view. Out of scope is the same
        # opaque 404 as an unknown id. An entity-less invoice falls back to the
        # caller's selector.
        contract = (
            await db.execute(
                apply_entity_scope(
                    select(Contract).where(Contract.id == contract_uuid),
                    Contract,
                    invoice.entity_id if invoice.entity_id is not None else entity_id,
                    include_shared=True,
                )
            )
        ).scalar_one_or_none()
        if not contract:
            raise HTTPException(status_code=404, detail="Contract not found")

    if invoice.contract_id != contract_uuid:
        invoice.contract_id = contract_uuid
        # Every refusal is behind us and nothing is audited yet. The rate and
        # the anomaly rule do not read the link, but a bill never checked since
        # the rule was turned on, or with no rate locked yet, still asks.
        ahead = await settle(db, invoice, org_settings=org.settings, known=ahead)
        await dispatch_audit(
            db,
            correlation_id=invoice.correlation_id,
            organization_id=invoice.organization_id,
            actor_id=user.id,
            action="invoice.contract_linked" if contract else "invoice.contract_unlinked",
            entity_type="invoice",
            entity_id=invoice.id,
            details=(
                {"contract_id": str(contract_uuid), "contract_number": contract.contract_number}
                if contract
                else None
            ),
        )
        await refresh_warnings(db, invoice, org_settings=org.settings, ahead=ahead)
    await db.flush()
    return InvoiceResponse.from_db(invoice)


@router.post(
    "/{invoice_id}/route-intercompany",
    response_model=InvoiceResponse,
    responses=refusal_responses(
        {
            400: "The counterparty is not a valid id, or is the invoice's own entity.",
            404: "No such invoice or counterparty entity.",
            409: "The invoice has already been routed inter-company.",
        }
    ),
)
async def route_intercompany(
    invoice_id: uuid.UUID,
    body: RouteIntercompanyRequest,
    db: AsyncSession = Depends(get_tenant_db),
    user: User = Depends(require_roles(ROLE_ADMIN, ROLE_AP_MANAGER)),
    entity_id: uuid.UUID | None = Depends(get_entity_id),
):
    """Generate the mirror payable for an inter-company charge (multi-entity).

    Sets the named counterparty entity on this invoice, then routes it: a mirror
    payable Invoice is created under the counterparty entity, linked back to this
    one. Idempotent at the boundary — calling twice returns the same mirror and
    never creates a second. Idempotency is enforced at *three* layers, because a
    duplicate live payable is a double liability:

      1. the origin row is taken ``FOR UPDATE`` here, so two concurrent callers
         serialize and the loser re-reads the (now-set) ``intercompany_mirror_id``;
      2. the routing service short-circuits on that column;
      3. the partial unique index ``uq_invoice_intercompany_mirror`` makes a
         second mirror impossible to persist even if a future caller bypasses
         the lock — the losing INSERT surfaces here as a clean 409.

    Returns the mirror invoice.
    """
    await ensure_in_entity_scope(db, Invoice, invoice_id, entity_id, detail="Invoice not found")
    from app.services.intercompany import route_intercompany_invoice

    # Row-lock the origin BEFORE the dedupe check. Without the lock two
    # concurrent calls both observed `intercompany_mirror_id IS NULL` and each
    # created a live mirror payable under the counterparty entity — the orphan
    # could then be approved and paid on its own. `get_invoice_for_update`
    # eager-loads extraction_results, same as the plain select did.
    invoice = await get_invoice_for_update(db, invoice_id)

    try:
        counterparty_uuid = uuid.UUID(body.counterparty_entity_id)
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid counterparty_entity_id")

    # Validate the counterparty is a real entity in THIS tenant (the entities
    # table is tenant-local, so an unknown id can't point at another tenant's
    # subsidiary — same guard `app.tenant.get_entity_id` uses).
    exists = (
        await db.execute(select(Entity.id).where(Entity.id == counterparty_uuid))
    ).scalar_one_or_none()
    if exists is None:
        raise HTTPException(status_code=404, detail="Unknown counterparty entity for this tenant")

    # Only stamp the counterparty when this invoice has NOT been routed yet.
    # Once the mirror exists the pairing is settled: re-pointing the origin at a
    # different entity here would leave it claiming a counterparty its mirror
    # doesn't sit under, with no second mirror ever generated. Re-routing is a
    # reject-and-re-route operation, not a silent field edit.
    if invoice.intercompany_mirror_id is None:
        invoice.counterparty_entity_id = counterparty_uuid
    try:
        mirror = await route_intercompany_invoice(db, invoice, actor_id=user.id)
    except ValueError as exc:
        # Self-billing or a missing counterparty — a client error, PII-free.
        raise HTTPException(status_code=400, detail=str(exc))
    except IntegrityError:
        # The uq_invoice_intercompany_mirror backstop fired: another writer
        # already generated this origin's mirror. Nothing was persisted — roll
        # back and report the conflict. PII-free.
        await db.rollback()
        raise HTTPException(
            status_code=409,
            detail="This invoice has already been routed inter-company",
        )
    await db.flush()

    # Re-fetch the mirror with extraction_results eager-loaded so
    # InvoiceResponse.from_db → _priors_summary doesn't trigger a lazy load.
    mirror_row = (
        await db.execute(
            select(Invoice)
            .options(selectinload(Invoice.extraction_results))
            .where(Invoice.id == mirror.id)
        )
    ).scalar_one()
    return InvoiceResponse.from_db(mirror_row)


# ---------------------------------------------------------------------------
# Supplier chat (AP side). Service logic lives in services/supplier_chat.py;
# these handlers own the HTTP shape + RBAC. Datetimes serialize as ISO strings
# (invoice.py convention). See backend/docs/supplier-chat.md.
# ---------------------------------------------------------------------------


def _chat_message_to_response(
    msg: SupplierChatMessage, invoice_id: uuid.UUID
) -> ChatMessageResponse:
    return ChatMessageResponse(
        id=str(msg.id),
        thread_id=str(msg.thread_id),
        author_role=str(msg.author_role),
        author_user_id=str(msg.author_user_id) if msg.author_user_id else None,
        author_name=msg.author_name,
        body=msg.body,
        mention_user_ids=[str(m) for m in (msg.mentions or [])],
        template_key=msg.template_key,
        attachments=[
            ChatAttachmentOut(
                file_url=attachment_url(a, invoice_id=invoice_id, surface="ap"),
                filename=a.get("filename", ""),
                content_type=a.get("content_type", ""),
                size=a.get("size", 0),
            )
            for a in (msg.attachments or [])
        ],
        created_at=msg.created_at.isoformat() if msg.created_at else "",
    )


async def _chat_thread_response(db: AsyncSession, invoice: Invoice) -> ChatThreadResponse:
    thread = await get_thread(db, invoice.id)
    if thread is None:
        return ChatThreadResponse(
            id=None,
            invoice_id=str(invoice.id),
            status=ChatThreadStatus.open.value,
            messages=[],
        )
    messages = await list_messages(db, thread.id)
    return ChatThreadResponse(
        id=str(thread.id),
        invoice_id=str(invoice.id),
        status=str(thread.status),
        resolved_at=thread.resolved_at.isoformat() if thread.resolved_at else None,
        resolved_by=str(thread.resolved_by) if thread.resolved_by else None,
        messages=[_chat_message_to_response(m, invoice.id) for m in messages],
    )


async def _load_invoice_or_404(db: AsyncSession, invoice_id: uuid.UUID) -> Invoice:
    invoice = (
        await db.execute(select(Invoice).where(Invoice.id == invoice_id))
    ).scalar_one_or_none()
    if not invoice:
        raise HTTPException(status_code=404, detail="Invoice not found")
    return invoice


class ChatMentionableUserResponse(BaseModel):
    """The minimal projection of a teammate the @mention picker needs.

    Same shape and the same reasoning as `AssignableReviewerResponse`: a display
    name and nothing else. The picker used to be handed `AdminUser` rows and
    rendered each candidate's EMAIL under their name, which is a directory of
    every colleague's address rebuilt inside a chat composer.
    """

    id: str
    full_name: str
    is_active: bool


async def _org_chat_members(control_db: AsyncSession, org_id: uuid.UUID) -> list[User]:
    """The org's ACTIVE members — the set an AP chat mention may name.

    One query behind both halves of the mention contract: the list the picker
    offers, and the check the POST applies to what comes back. Deriving both
    from the same place is what stops the two drifting into a picker that offers
    someone the post then refuses. By membership in this workspace (#614 Phase
    2), each returned bound to it.
    """
    return await bound_members(control_db, members_query(org_id).order_by(User.full_name))


@router.get("/chat/mentionable-users", response_model=list[ChatMentionableUserResponse])
async def list_chat_mentionable_users(
    control_db: AsyncSession = Depends(get_control_db),
    user: User = Depends(get_current_user),
    org_id: uuid.UUID = Depends(get_org_id),
):
    """Who an AP chat message can @mention.

    The picker had no source at all: the frontend read a store populated only by
    `/admin` and `/workflows/[id]`, so landing on `/invoices` directly left it
    permanently empty, and arriving via `/admin` first made it work — the same
    feature behaving differently by navigation path.

    The fix is this endpoint rather than the two that already exist, because
    neither fits:

    * `GET /api/admin/users` is `require_permission(user.manage)` and returns
      emails, roles and last-login. Every non-admin would 403 — the identical
      bug already fixed once for the approver picker — and none of that payload
      belongs in a chat composer.
    * `GET /api/invoices/assignable-reviewers` is PII-free but is gated
      admin/ap_manager and scoped to holders of `invoice.approve`. Mentioning is
      broader than approving in both directions: an ap_clerk or CFO can post to
      this thread (both POST routes take `get_current_user`) yet could not read
      that list, and a clerk is a perfectly reasonable person to mention.

    So the gate here is `get_current_user` — exactly what posting a mention
    requires. Reading the candidate list and acting on it are the same
    privilege; a narrower read gate would leave a role able to mention but
    unable to see who, and a wider payload would hand every employee a
    directory. Scoped to the caller's own org, active users only, name + id +
    flag only.

    The caller is not filtered out; the composer drops itself, and
    `notify_ap_mentions` already excludes the poster from the recipients.
    """
    return [
        ChatMentionableUserResponse(
            id=str(member.id),
            full_name=member.full_name,
            is_active=member.is_active,
        )
        for member in await _org_chat_members(control_db, org_id)
    ]


@router.get("/chat/templates", response_model=list[ChatTemplate])
async def get_chat_templates(
    user: User = Depends(get_current_user),
):
    """Static, in-code canned templates (the source of truth)."""
    return [ChatTemplate(**t) for t in CHAT_TEMPLATES]


@router.get("/chat/file/{file_key:path}")
async def get_chat_file(
    file_key: str,
    db: AsyncSession = Depends(get_tenant_db),
    user: User = Depends(get_current_user),
    entity_id: uuid.UUID | None = Depends(get_entity_id),
):
    """Proxy a stored chat attachment from S3, by key alone.

    Keys are stamped ``<org_id>/chat/<invoice_id>/<message_id>/<filename>``; the
    invoice the key names is resolved within the caller's selected entity, so
    the key is never the whole authorisation (``api/file_proxy``,
    ``docs/decisions.md`` §226). Same 404 for every refusal and a missing file.
    """
    return await serve_owned_file(
        db, file_key, org_id=user.workspace_id, entity_id=entity_id, kind="chat"
    )


@router.get("/{invoice_id}/chat/file/{file_key:path}")
async def get_invoice_chat_file(
    invoice_id: uuid.UUID,
    file_key: str,
    db: AsyncSession = Depends(get_tenant_db),
    user: User = Depends(get_current_user),
    entity_id: uuid.UUID | None = Depends(get_entity_id),
):
    """Proxy a chat attachment of ``invoice_id`` — the URL every AP-side
    attachment's ``file_url`` names (``supplier_chat.attachment_url``).

    The invoice is resolved within the caller's selected entity and the key
    must live under THAT invoice's chat prefix, mirroring the portal's route:
    a key under any other invoice is the same 404 as a missing file.
    """
    return await serve_owned_file(
        db,
        file_key,
        org_id=user.workspace_id,
        entity_id=entity_id,
        kind="chat",
        owner_id=invoice_id,
    )


@router.get(
    "/{invoice_id}/chat",
    response_model=ChatThreadResponse,
    responses=refusal_responses({404: "No such invoice."}),
)
async def get_invoice_chat(
    invoice_id: uuid.UUID,
    db: AsyncSession = Depends(get_tenant_db),
    org: Organization = Depends(get_tenant),
    user: User = Depends(get_current_user),
    entity_id: uuid.UUID | None = Depends(get_entity_id),
):
    await ensure_in_entity_scope(db, Invoice, invoice_id, entity_id, detail="Invoice not found")
    invoice = await _load_invoice_or_404(db, invoice_id)
    # Feature off → empty thread (never lazy-create on a read either way).
    if not chat_enabled(org):
        return ChatThreadResponse(
            id=None,
            invoice_id=str(invoice.id),
            status=ChatThreadStatus.open.value,
            messages=[],
        )
    return await _chat_thread_response(db, invoice)


async def _post_ap_chat_message(
    db: AsyncSession,
    control_db: AsyncSession,
    org: Organization,
    user: User,
    invoice: Invoice,
    *,
    body: str,
    mention_user_ids: list[str],
    template_key: str | None,
    attachments: list[dict] | None,
) -> ChatMessageResponse:
    """Shared core for the JSON and multipart AP message POSTs."""
    if not is_valid_template_key(template_key):
        raise HTTPException(status_code=400, detail="Unknown template_key")

    parsed_mentions: list[uuid.UUID] = []
    for raw in mention_user_ids:
        try:
            parsed_mentions.append(uuid.UUID(raw))
        except (ValueError, TypeError):
            raise HTTPException(status_code=400, detail="Invalid mention_user_ids")

    # A well-formed UUID was the only thing checked, so any id at all could be
    # persisted onto `mentions` — a column read back on every GET of the thread.
    # Nothing LEAKED (`notify_event`'s recipient load is org-scoped, so a
    # foreign id simply resolves to nobody), but the record then asserted a
    # mention of someone who was never notified and whose name no reader can
    # resolve. Hold it to the same roster `GET /chat/mentionable-users` offers:
    # a mention names an active colleague, or it is a client error like a
    # malformed one. Refusing rather than silently dropping keeps the two
    # halves honest — a stale selection surfaces instead of vanishing from a
    # message the author believes they sent.
    if parsed_mentions:
        allowed = {member.id for member in await _org_chat_members(control_db, org.id)}
        if not set(parsed_mentions).issubset(allowed):
            raise HTTPException(status_code=400, detail="Invalid mention_user_ids")

    thread = await get_or_create_thread(db, invoice)
    msg = SupplierChatMessage(
        thread_id=thread.id,
        author_role=ChatAuthorRole.ap_team,
        author_user_id=user.id,
        author_name=user.full_name,
        body=body,
        mentions=[str(m) for m in parsed_mentions] or None,
        attachments=attachments or None,
        template_key=template_key,
    )
    db.add(msg)
    await db.flush()

    # Audit (PII-free: ids/roles/booleans only — no body/email/filename).
    await dispatch_audit(
        db,
        correlation_id=invoice.correlation_id,
        organization_id=invoice.organization_id,
        actor_id=user.id,
        action="chat_message_posted",
        entity_type="invoice",
        entity_id=invoice.id,
        details={
            "thread_id": str(thread.id),
            "message_id": str(msg.id),
            "author_role": str(msg.author_role),
            "has_attachment": bool(msg.attachments),
            "template_key": msg.template_key,
        },
    )

    # In-app notifications to mentioned teammates (gated by notifications_enabled
    # inside notify_event); adds rows onto this same tenant txn → call before commit.
    await notify_ap_mentions(
        db,
        invoice=invoice,
        mention_user_ids=parsed_mentions,
        actor_id=user.id,
    )

    # Direct supplier email (best-effort, PII-free, gated internally).
    vendor = None
    if invoice.vendor_id:
        vendor = (
            await db.execute(select(Vendor).where(Vendor.id == invoice.vendor_id))
        ).scalar_one_or_none()
    await notify_supplier_of_ap_message(db, org=org, invoice=invoice, vendor=vendor)

    await db.commit()
    await db.refresh(msg)
    return _chat_message_to_response(msg, invoice.id)


@router.post(
    "/{invoice_id}/chat",
    response_model=ChatMessageResponse,
    status_code=status.HTTP_201_CREATED,
    responses=refusal_responses(
        {
            400: "Unknown message template, or a mentioned id that is not valid.",
            404: "No such invoice.",
        }
    ),
)
async def post_invoice_chat(
    invoice_id: uuid.UUID,
    payload: ChatMessageCreate,
    db: AsyncSession = Depends(get_tenant_db),
    control_db: AsyncSession = Depends(get_control_db),
    org: Organization = Depends(get_tenant),
    user: User = Depends(get_current_user),
    entity_id: uuid.UUID | None = Depends(get_entity_id),
):
    await ensure_in_entity_scope(db, Invoice, invoice_id, entity_id, detail="Invoice not found")
    if not chat_enabled(org):
        raise HTTPException(status_code=403, detail="Supplier chat is disabled")
    invoice = await _load_invoice_or_404(db, invoice_id)
    return await _post_ap_chat_message(
        db,
        control_db,
        org,
        user,
        invoice,
        body=payload.body,
        mention_user_ids=payload.mention_user_ids,
        template_key=payload.template_key,
        attachments=None,
    )


@router.post(
    "/{invoice_id}/chat/attachments",
    response_model=ChatMessageResponse,
    status_code=status.HTTP_201_CREATED,
    responses=refusal_responses(
        {
            400: "The file was refused (type, size or content), or the message is not valid.",
            404: "No such invoice.",
        }
    ),
)
async def post_invoice_chat_attachment(
    invoice_id: uuid.UUID,
    file: UploadFile = File(...),
    body: str = Form(default=""),
    mention_user_ids: list[str] = Form(default=[]),
    template_key: str | None = Form(default=None),
    db: AsyncSession = Depends(get_tenant_db),
    control_db: AsyncSession = Depends(get_control_db),
    org: Organization = Depends(get_tenant),
    user: User = Depends(get_current_user),
    entity_id: uuid.UUID | None = Depends(get_entity_id),
):
    await ensure_in_entity_scope(db, Invoice, invoice_id, entity_id, detail="Invoice not found")
    if not chat_enabled(org):
        raise HTTPException(status_code=403, detail="Supplier chat is disabled")
    invoice = await _load_invoice_or_404(db, invoice_id)

    message_id = uuid.uuid4()
    try:
        file_key, filename, content_type, size = await upload_chat_file(
            org.id, invoice.id, message_id, file
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=upload_refusal_detail(exc)) from exc

    attachment = {
        "file_key": file_key,
        "file_url": f"/api/invoices/{invoice.id}/chat/file/{file_key}",
        "filename": filename,
        "content_type": content_type,
        "size": size,
    }
    return await _post_ap_chat_message(
        db,
        control_db,
        org,
        user,
        invoice,
        body=body or filename,
        mention_user_ids=mention_user_ids,
        template_key=template_key,
        attachments=[attachment],
    )


@router.post(
    "/{invoice_id}/chat/resolve",
    response_model=ChatThreadResponse,
    responses=refusal_responses({404: "No such invoice, or it has no chat."}),
)
async def resolve_invoice_chat(
    invoice_id: uuid.UUID,
    db: AsyncSession = Depends(get_tenant_db),
    org: Organization = Depends(get_tenant),
    user: User = Depends(require_roles(ROLE_ADMIN, ROLE_AP_MANAGER, ROLE_CFO)),
    entity_id: uuid.UUID | None = Depends(get_entity_id),
):
    await ensure_in_entity_scope(db, Invoice, invoice_id, entity_id, detail="Invoice not found")
    invoice = await _load_invoice_or_404(db, invoice_id)
    thread = await get_thread(db, invoice.id)
    if thread is None:
        raise HTTPException(status_code=404, detail="No chat thread found")
    thread.status = ChatThreadStatus.resolved
    thread.resolved_at = datetime.now(UTC)
    thread.resolved_by = user.id
    await dispatch_audit(
        db,
        correlation_id=invoice.correlation_id,
        organization_id=invoice.organization_id,
        actor_id=user.id,
        action="chat_thread_resolved",
        entity_type="invoice",
        entity_id=invoice.id,
        details={"thread_id": str(thread.id)},
    )
    await db.commit()
    return await _chat_thread_response(db, invoice)


@router.post(
    "/{invoice_id}/chat/reopen",
    response_model=ChatThreadResponse,
    responses=refusal_responses({404: "No such invoice, or it has no chat."}),
)
async def reopen_invoice_chat(
    invoice_id: uuid.UUID,
    db: AsyncSession = Depends(get_tenant_db),
    org: Organization = Depends(get_tenant),
    user: User = Depends(require_roles(ROLE_ADMIN, ROLE_AP_MANAGER, ROLE_CFO)),
    entity_id: uuid.UUID | None = Depends(get_entity_id),
):
    await ensure_in_entity_scope(db, Invoice, invoice_id, entity_id, detail="Invoice not found")
    invoice = await _load_invoice_or_404(db, invoice_id)
    thread = await get_thread(db, invoice.id)
    if thread is None:
        raise HTTPException(status_code=404, detail="No chat thread found")
    thread.status = ChatThreadStatus.open
    thread.resolved_at = None
    thread.resolved_by = None
    await dispatch_audit(
        db,
        correlation_id=invoice.correlation_id,
        organization_id=invoice.organization_id,
        actor_id=user.id,
        action="chat_thread_reopened",
        entity_type="invoice",
        entity_id=invoice.id,
        details={"thread_id": str(thread.id)},
    )
    await db.commit()
    return await _chat_thread_response(db, invoice)


#: An `approved` invoice is not in `IMMUTABLE_STATUSES`, yet one of our rails
#: can already be paying it: a live `Payment` in a run (exported to the bank as
#: a NACHA file, say), or a live virtual card — bearer-spendable for the face
#: amount, or already charged. Deleting the invoice cascaded either away while
#: the money still moved, so the ledger stopped matching it (decisions §577).
#: The claim has to be cancelled or voided first, which is the audited way out.
#: "Live" is the rails' own predicate, read by `erp_export_gate.live_claims`, as
#: the recall, close and ERP-push doors read it.
INVOICE_DELETE_CLAIMED = "invoice_delete_claimed"
_DELETE_CLAIM_MESSAGES = {
    "payment": (
        "FeohLedger is already paying this invoice: it has a live payment. Cancel its "
        "payment run or void the payment before deleting the invoice."
    ),
    "virtual_card": (
        "A virtual card has been issued to pay this invoice. Cancel the card before "
        "deleting the invoice."
    ),
}


def _delete_claim_refusal(claim: str) -> dict:
    return coded_refusal(INVOICE_DELETE_CLAIMED, _DELETE_CLAIM_MESSAGES[claim], claim=claim)


#: A voided payment returns the invoice to `approved`, so it is deletable, while
#: the ERP side of the void (or of a discount credit) may still be unfinished:
#: `WorkflowInstance.state_data` holds the payment ids the status-sync sweep has
#: yet to reverse, apply or record (`erp_payment_writeback`'s four pending maps). The
#: cascade deletes that instance, and the BillPayment / VendorCredit would stand
#: in the ERP with nothing left to finish or report them (decisions §580).
INVOICE_DELETE_ERP_REVERSAL_PENDING = "invoice_delete_erp_reversal_pending"
_DELETE_ERP_REVERSAL_MESSAGE = (
    "A payment on this invoice is still being reversed in the ERP, or its discount "
    "credit is still being booked there. Wait for the ERP sync to finish it, or resolve "
    "the ERP exception on this invoice, before deleting the invoice."
)
_ERP_PENDING_KEYS = (
    PENDING_VOIDS_KEY,
    PENDING_VOID_CREDITS_KEY,
    PENDING_CREDITS_KEY,
    # A payment write whose outcome was never recorded: our BillPayment may
    # stand on the bill with nothing else naming it (decisions §584).
    PENDING_WRITES_KEY,
)

#: A push whose bill may already be in the ERP (`services.erp.possibly_posted`:
#: an outcome never learned, an unconfirmed ERP job, a bill an attempt left
#: behind, or a confirmed reference) on an invoice that is deletable again — a
#: `failed` push, or a recall from one. The cascade deletes the workflow state
#: that is the only local record of that bill, and the bill would stand in the
#: ERP, payable there, with nothing here naming it (decisions §812).
INVOICE_DELETE_ERP_POSSIBLY_POSTED = "invoice_delete_erp_possibly_posted"
_DELETE_ERP_POSSIBLY_POSTED_MESSAGE = (
    "An ERP push of this invoice may have left a bill in the ERP. Retry the push so it "
    "finds that bill, or find and void it in the ERP, before deleting the invoice."
)

#: A confirmed push's bill (`services.erp.ERP_REFERENCE_KEY`) on an invoice
#: that is deletable again: a payment voided back to `approved` (§580, §646),
#: or a later push of it that failed. The bill stands in the ERP, payable there,
#: and neither a retry nor a recall is open to take it away from `approved`
#: (the recall refuses while an ERP bill holds the invoice, §374), so the
#: invoice stays as its record here (decisions §812, amended a fourth time).
INVOICE_DELETE_ERP_BILL_STANDS = "invoice_delete_erp_bill_stands"
_DELETE_ERP_BILL_STANDS_MESSAGE = (
    "This invoice's bill was posted to the ERP and still stands there, payable. The "
    "invoice is that bill's record here and can't be deleted."
)

#: Any outbound PEPPOL transmission not `failed` (`sending` counts: its outcome
#: is unknown) is the local record of an e-invoice the receiver may hold. A
#: transmitted e-invoice is corrected by a credit note, not erased — the rule
#: §573 applies to the recall (decisions §580).
INVOICE_DELETE_PEPPOL_TRANSMITTED = "invoice_delete_peppol_transmitted"
_DELETE_PEPPOL_MESSAGE = (
    "This invoice has been sent over PEPPOL, and the receiver may hold it. Issue a "
    "credit note to cancel it; the invoice and its transmission record can't be deleted."
)


#: An open or escalated payment-blocking exception on the invoice
#: (`payment_gates.PAYMENT_BLOCKING_EXCEPTION_TYPES`) is the record of something
#: a person must still reconcile — a card that cleared after its cancel (§549), a
#: settled payment that was voided (§646), a duplicate or fraud flag. The cascade
#: would delete it with the invoice, so the delete waits until it is resolved or
#: dismissed by someone the segregation rule allows (decisions §810).
INVOICE_DELETE_OPEN_EXCEPTION = "invoice_delete_open_exception"
_DELETE_OPEN_EXCEPTION_MESSAGE = (
    "This invoice has an open exception that blocks its payment. Resolve or dismiss "
    "the exception before deleting the invoice."
)


async def _delete_refusals(db: AsyncSession, invoice_ids) -> dict[uuid.UUID, dict]:
    """The coded refusal, per invoice id, of everything that stops a hard delete
    beyond the status check: a live claim (§577), an unfinished ERP reversal
    (§580) or a bill an ERP push may have left (§812), an unresolved
    payment-blocking exception (§810) and a PEPPOL transmission (§580), named
    in that order — a claim is cleared first, and a transmission is never
    cleared."""
    ids = list(invoice_ids)
    if not ids:
        return {}
    refusals: dict[uuid.UUID, dict] = {}
    for inv_id, claim in (await live_claims(db, ids)).items():
        refusals[inv_id] = _delete_claim_refusal(claim)
    # Locked, after the invoice rows the doors already hold (the order the
    # write-back takes too, decisions §581): a discount credit's reservation
    # or a void re-armed by a write-back that is committing now is waited for
    # and seen, never read from the snapshot before it and then cascaded away.
    states = (
        await db.execute(
            select(WorkflowInstance.invoice_id, WorkflowInstance.state_data)
            .where(WorkflowInstance.invoice_id.in_(ids))
            .order_by(WorkflowInstance.invoice_id)
            .with_for_update()
        )
    ).all()
    from app.services.erp import ERP_REFERENCE_KEY, possibly_posted

    for inv_id, state in states:
        if inv_id not in refusals and any((state or {}).get(k) for k in _ERP_PENDING_KEYS):
            refusals[inv_id] = coded_refusal(
                INVOICE_DELETE_ERP_REVERSAL_PENDING, _DELETE_ERP_REVERSAL_MESSAGE
            )
        elif inv_id not in refusals and (state or {}).get(ERP_REFERENCE_KEY):
            refusals[inv_id] = coded_refusal(
                INVOICE_DELETE_ERP_BILL_STANDS, _DELETE_ERP_BILL_STANDS_MESSAGE
            )
        elif inv_id not in refusals and possibly_posted(state):
            refusals[inv_id] = coded_refusal(
                INVOICE_DELETE_ERP_POSSIBLY_POSTED, _DELETE_ERP_POSSIBLY_POSTED_MESSAGE
            )
    # The same predicate the payment run reads (open or escalated), so a flag
    # that holds the money also holds the delete. Read after the invoice locks
    # the doors hold: the card webhook takes payment then invoice (§803), so a
    # flag it is opening on this invoice has committed before this read, or
    # waits and finds the card detached (§810).
    for inv_id, exception_type in (await blocking_exception_types(db, ids)).items():
        refusals.setdefault(
            inv_id,
            coded_refusal(
                INVOICE_DELETE_OPEN_EXCEPTION,
                _DELETE_OPEN_EXCEPTION_MESSAGE,
                exception_type=exception_type,
            ),
        )
    transmitted = (
        await db.execute(
            select(PeppolTransmission.invoice_id)
            .where(
                PeppolTransmission.invoice_id.in_(ids),
                PeppolTransmission.direction == "outbound",
                PeppolTransmission.status != "failed",
            )
            .distinct()
        )
    ).scalars()
    for inv_id in transmitted:
        refusals.setdefault(
            inv_id, coded_refusal(INVOICE_DELETE_PEPPOL_TRANSMITTED, _DELETE_PEPPOL_MESSAGE)
        )
    return refusals


@router.delete(
    "/{invoice_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    responses=refusal_responses(
        {
            404: "No such invoice.",
            409: "The invoice's status, or what is recorded against it, does not allow "
            "deleting it.",
        }
    ),
)
async def delete_invoice(
    invoice_id: uuid.UUID,
    db: AsyncSession = Depends(get_tenant_db),
    user: User = Depends(require_roles(ROLE_ADMIN, ROLE_AP_MANAGER, ROLE_CFO)),
    entity_id: uuid.UUID | None = Depends(get_entity_id),
):
    await ensure_in_entity_scope(db, Invoice, invoice_id, entity_id, detail="Invoice not found")
    # Row-locked: the status and live-claim reads below decide a hard delete,
    # and the lock is what serialises them against a payment run inserting a
    # payment for this invoice (the FK takes a share lock on this row) and the
    # card mint, which locks the invoice row too. Every payment the cascade
    # deletes is locked FIRST, then the invoice: the void, dispatch and card
    # webhook take payment then invoice (§800, §803).
    locked = await lock_payments_then_invoices(
        db, select(Invoice).where(Invoice.id == invoice_id), [invoice_id], live_only=False
    )
    if not locked:
        raise HTTPException(status_code=404, detail="Invoice not found")
    invoice = locked[0]
    if invoice.status in IMMUTABLE_STATUSES:
        raise HTTPException(status_code=409, detail="Cannot delete invoice in this status")
    refusal = (await _delete_refusals(db, [invoice.id])).get(invoice.id)
    if refusal is not None:
        raise HTTPException(status_code=409, detail=refusal)
    # Audit BEFORE the cascade: afterwards there is no row left to describe.
    # `_delete_invoice_cascade` deliberately does not touch `audit_log`, so this
    # row (and the invoice's whole prior trail) survives the delete — which is
    # the point. A hard delete that cascades exceptions, payments, workflow
    # instances, extraction results and chat threads (and detaches cancelled
    # virtual cards, §810) was the one destructive tenant operation leaving no
    # record of who did it.
    await _audit_invoice_deleted(db, invoice, actor_id=user.id, bulk=False)
    await _delete_invoice_cascade(db, invoice_id, actor_id=user.id)
    await db.commit()


async def _audit_invoice_deleted(
    db: AsyncSession, invoice: Invoice, *, actor_id: uuid.UUID, bulk: bool
) -> None:
    """PII-free terminal record for a hard invoice delete.

    Carries the invoice NUMBER and status — the business reference an auditor
    needs to tie the deletion to the document — and the cancelled virtual cards
    the cascade detaches rather than deletes (decisions §810): their ids and last
    four, the same reference a card row's own audit carries, so the trail shows
    which surviving cards this delete left without an invoice. No vendor
    address, no tax id, no bank details, no full card number; the same posture
    as the chat and approval rows above.
    """
    detached = (
        await db.execute(
            select(VirtualCard.id, VirtualCard.last_four)
            .where(VirtualCard.invoice_id == invoice.id)
            .order_by(VirtualCard.id)
        )
    ).all()
    await dispatch_audit(
        db,
        correlation_id=invoice.correlation_id,
        organization_id=invoice.organization_id,
        actor_id=actor_id,
        action="invoice.deleted",
        entity_type="invoice",
        entity_id=invoice.id,
        details={
            "invoice_number": invoice.invoice_number,
            "status": getattr(invoice.status, "value", str(invoice.status)),
            "bulk": bulk,
            "detached_cards": [
                {"id": str(card_id), "last_four": last_four} for card_id, last_four in detached
            ],
        },
    )


# ---------- Helpers ----------


async def _delete_invoice_cascade(
    db: AsyncSession, invoice_id: uuid.UUID, *, actor_id: uuid.UUID
) -> None:
    """Delete an invoice and all related records across tables.

    Every FK referencing `invoices.id` (or transitively, `virtual_cards.id` /
    `supplier_chat_threads.id`) is `NO ACTION` — nothing cascades at the DB
    level, so a table missing from this function surfaces as an unhandled
    IntegrityError (500) the moment an invoice with one of those child rows
    is deleted, rather than a clean error or a real cascade. Records genuinely
    OWNED BY the invoice (created because of it) are deleted outright, same
    as the original six tables below — except a virtual card: only a cancelled
    one reaches here (§577), and it is detached and stamped, never deleted, so
    a late clearing on it still finds the row (decisions §810). Records that
    independently reference
    the invoice from an external/reconciliation feed — a corporate-card
    statement import, a vendor-statement reconciliation line, the other side
    of an inter-company mirror pair — are unlinked (FK set NULL) instead,
    so deleting the invoice doesn't destroy that external history.

    An INBOUND PEPPOL transmission is the second kind: the record of an
    e-invoice a supplier delivered to us. It is detached and stamped with
    ``actor_id`` and the time, never deleted, and kept under the
    ``peppol_transmissions`` retention class (decisions §586). Outbound rows
    reaching here are only ``failed`` ones — `_delete_refusals` refuses any
    other (§580) — and are deleted: they never left.
    """
    # Grandchildren first: supplier chat messages (child of chat threads) and
    # virtual card reveal tokens (children of the cards detached below).
    thread_ids_q = select(SupplierChatThread.id).where(SupplierChatThread.invoice_id == invoice_id)
    # Its stored documents go too, once this transaction commits: the folders
    # are queued in it, so a rolled-back delete keeps them (decisions §592).
    await queue_invoice_objects(db, invoice_id)
    await db.execute(
        sa_delete(SupplierChatMessage).where(SupplierChatMessage.thread_id.in_(thread_ids_q))
    )

    # Virtual cards outlive the invoice (decisions §810). Only a cancelled card
    # reaches here (a live one refuses the delete, §577), and a merchant's force
    # post can still clear it: the card webhook must find the row to open the
    # settlement-after-cancel flag (§549), so the card is detached and stamped,
    # the PEPPOL shape (§586), never deleted. Its payment is deleted below, so
    # the card's link to it goes; its rebate, its corporate-card match and its
    # transaction memory stay on the card. A reveal token is the vendor's link
    # to a card that will never be spendable again, so it goes.
    card_ids_q = select(VirtualCard.id).where(VirtualCard.invoice_id == invoice_id)
    await db.execute(sa_delete(CardRevealToken).where(CardRevealToken.card_id.in_(card_ids_q)))
    await db.execute(
        sa_update(VirtualCard)
        .where(VirtualCard.invoice_id == invoice_id)
        .values(
            invoice_id=None,
            payment_id=None,
            deleted_invoice_id=invoice_id,
            invoice_deleted_by_id=actor_id,
            invoice_deleted_at=func.now(),
        )
    )

    # Workflow steps (child of workflow_instances).
    wf_ids_q = select(WorkflowInstance.id).where(WorkflowInstance.invoice_id == invoice_id)
    await db.execute(sa_delete(WorkflowStep).where(WorkflowStep.instance_id.in_(wf_ids_q)))

    # Received e-invoices outlive the invoice (§586): detach, never delete.
    await db.execute(
        sa_update(PeppolTransmission)
        .where(
            PeppolTransmission.invoice_id == invoice_id,
            PeppolTransmission.direction == "inbound",
        )
        .values(
            invoice_id=None,
            deleted_invoice_id=invoice_id,
            invoice_deleted_by_id=actor_id,
            invoice_deleted_at=func.now(),
        )
    )

    # Direct children of invoices, owned outright.
    for model in (
        ExceptionModel,
        Payment,
        PaymentSchedule,
        WorkflowInstance,
        InvoiceExtractionResult,
        InvoiceLineItem,
        AgentDecision,
        PeppolTransmission,
        CreditMemo,
        DiscountOffer,
        SupplierChatThread,
    ):
        await db.execute(sa_delete(model).where(model.invoice_id == invoice_id))

    # Unlink (don't delete) records that reference this invoice from an
    # independent source.
    await db.execute(
        sa_update(VendorStatementReconLine)
        .where(VendorStatementReconLine.matched_invoice_id == invoice_id)
        .values(matched_invoice_id=None)
    )
    # Inter-company mirror pair: the other side's FK must be cleared before
    # this invoice can be deleted, whichever direction it points.
    await db.execute(
        sa_update(Invoice)
        .where(Invoice.intercompany_mirror_id == invoice_id)
        .values(intercompany_mirror_id=None)
    )

    await db.execute(sa_delete(Invoice).where(Invoice.id == invoice_id))


# ---------- Bulk operations ----------


def _invoice_to_export_dict(inv: Invoice) -> dict:
    return {
        "invoice_number": inv.invoice_number,
        "vendor": inv.vendor_name,
        "amount": str(inv.amount),
        "currency": inv.currency,
        "invoice_date": inv.invoice_date.isoformat() if inv.invoice_date else None,
        "due_date": inv.due_date.isoformat() if inv.due_date else None,
        "po_number": inv.po_number,
        "description": inv.description,
        "subtotal": str(inv.subtotal) if inv.subtotal else None,
        "tax_amount": str(inv.tax_amount) if inv.tax_amount else None,
        "gl_account": inv.gl_account,
        "cost_center": inv.cost_center,
        "correlation_id": str(inv.correlation_id),
    }


@router.post(
    "/import-csv",
    status_code=status.HTTP_200_OK,
    responses=refusal_responses({400: "The file is not UTF-8 encoded."}),
)
async def import_invoices_from_csv(
    file: UploadFile = File(...),
    db: AsyncSession = Depends(get_tenant_db),
    user: User = Depends(require_roles(*INVOICE_IMPORT_ROLES)),
    org_id: uuid.UUID = Depends(get_org_id),
    entity_id: uuid.UUID = Depends(get_write_entity_id),
    org: Organization = Depends(get_tenant),
):
    """Bulk-import historical invoices from a CSV export.

    Use this to load a new tenant's open AP + historical invoices on Day 0.
    Unknown vendors are auto-created with ``status='unverified'`` so rows
    always land. Duplicate detection: ``(vendor, invoice_number)``. Imported
    rows land under the selected (or default) entity. See
    ``backend/docs/csv-import.md`` for the column list and template.

    ``INVOICE_IMPORT_ROLES`` (admin / AP manager / AP clerk). Open AP (``new`` /
    ``rejected``) is entry and goes through approval with the importer stamped
    as uploader; a historical ``done`` / ``paid`` row is refused per row unless
    the caller holds a ``HISTORICAL_IMPORT_ROLES`` role (admin / AP manager).
    """
    raw = await read_upload_or_413(file, MAX_CSV_IMPORT_SIZE, what="CSV")
    try:
        csv_text = raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        raise HTTPException(status_code=400, detail="CSV must be UTF-8 encoded") from None

    result = await import_invoices_csv(
        db,
        org_id,
        csv_text,
        entity_id=entity_id,
        day_first=resolve_day_first_preference(org.settings or {}),
        actor_id=user.id,
        org_settings=org.settings,
        allow_historical=may_import_history(user),
    )

    await db.commit()
    return result.to_dict()


@router.post("/bulk/delete", response_model=BulkDeleteResponse)
async def bulk_delete(
    body: BulkDeleteRequest,
    db: AsyncSession = Depends(get_tenant_db),
    user: User = Depends(require_roles(ROLE_ADMIN, ROLE_AP_MANAGER, ROLE_CFO)),
    entity_id: uuid.UUID | None = Depends(get_entity_id),
):
    ids = body.ids
    # The same treatment `bulk/status` has: scoped to the selected entity like
    # the single-invoice DELETE, and row-locked in id order so the status and
    # live-claim reads below cannot come from a row a concurrent approval is
    # changing or a payment run (or card mint) is claiming. Without the scope,
    # another subsidiary's invoice could be deleted by id from a view that
    # never showed it. Every payment the cascade deletes is locked before the
    # invoices, the order the void, dispatch and card webhook take (§803).
    # Only the in-scope invoices' payments are locked: an id outside the
    # entity is skipped and must not hold another subsidiary's payments.
    scoped_invoices = apply_entity_scope(
        select(Invoice).where(Invoice.id.in_(ids)), Invoice, entity_id
    )
    in_scope = list(
        (await db.execute(scoped_invoices.with_only_columns(Invoice.id))).scalars().all()
    )
    invoices = await lock_payments_then_invoices(db, scoped_invoices, in_scope, live_only=False)

    deleted = 0
    # An id that does not exist, or sits outside the selected entity, is
    # reported as skipped rather than silently dropped from the count.
    found = {inv.id for inv in invoices}
    skipped: list[str] = [str(i) for i in ids if i not in found]
    # A live claim, an unfinished ERP reversal, an unresolved payment-blocking
    # exception or a PEPPOL transmission skips the row, as the single delete
    # refuses it (decisions §577, §580, §810).
    refused = await _delete_refusals(db, found)
    for inv in invoices:
        if inv.status in IMMUTABLE_STATUSES or inv.id in refused:
            skipped.append(str(inv.id))
        else:
            await _audit_invoice_deleted(db, inv, actor_id=user.id, bulk=True)
            await _delete_invoice_cascade(db, inv.id, actor_id=user.id)
            deleted += 1

    await db.commit()
    return BulkDeleteResponse(deleted=deleted, skipped=skipped)


# `POST /bulk/status` is a convenience wrapper over the ordinary queue/review
# transitions — NOT a second, ungated way into the payment or ERP path. Every
# target it may drive is whitelisted here and routed through the service that
# OWNS that transition; a target absent from the whitelist is refused with a 422
# naming the endpoint that does own it, rather than applied with a bare
# `transition_invoice` that skips every control living in that owner.
#
# `payment_scheduled` in particular used to be a legal edge off `approved`, so a
# bulk call could mark a batch scheduled with no PaymentRun / Payment behind it —
# past the payment-blocking exception gate, the CFO threshold, run segregation and
# the sanctions/KYC screen — and freeze it into IMMUTABLE_STATUSES with no payment
# to void.
BULK_STATUS_REFUSALS: dict[DBInvoiceStatus, str] = {
    DBInvoiceStatus.payment_scheduled: (
        "payment scheduling is owned by POST /api/payments/runs, which enforces the "
        "payment-blocking exception gate, the CFO threshold, run segregation and the "
        "sanctions/KYC screen"
    ),
    DBInvoiceStatus.paid: (
        "settlement is recorded by the payment processor's webhook, never set by hand"
    ),
    DBInvoiceStatus.sending_to_erp: "use POST /api/invoices/{id}/send-to-erp",
    DBInvoiceStatus.sent_to_erp: "the ERP adapter records its own confirmation",
    DBInvoiceStatus.posted_in_erp: "the inbound ERP webhook records the posting",
    DBInvoiceStatus.failed: (
        "the extraction reaper and the ERP push own this state; retry via "
        "POST /api/invoices/{id}/extract"
    ),
}


# The refusals `POST /bulk/status` states itself, beside the ones its services
# and the state machine raise. Coded like those (`api/refusals.coded_refusal`)
# so the list's toast states every skipped row in the reader's language; where
# an existing code already means the same thing it is reused instead
# (`invoice_entry_window_closed`, `invoice_stale_approval`,
# `invoice_required_fields_missing`).

#: An id that does not exist, or sits outside the selected entity.
INVOICE_BULK_NOT_FOUND = "invoice_bulk_not_found"

#: A row in `IMMUTABLE_STATUSES`; ``params.status`` (the
#: `invoice_not_completable` shape).
INVOICE_STATUS_IMMUTABLE = "invoice_status_immutable"

#: `→ ready_for_review` on a row holding a recallable approval: a recall goes
#: through `POST /{id}/recall-approval`, one invoice at a time (§374).
INVOICE_RECALL_ONE_AT_A_TIME = "invoice_recall_one_at_a_time"

#: A row a service or the engine refused with an uncoded ``detail``;
#: ``params.status`` is the target the row could not be moved to. The English
#: ``reason`` keeps the refusal's own sentence (decisions §465).
INVOICE_BULK_REFUSED = "invoice_bulk_refused"


def _refused_skip(
    invoice_id: uuid.UUID, exc: HTTPException, fallback: str, target: DBInvoiceStatus
) -> BulkStatusSkip:
    """The skip for a row a service or the engine refused with ``exc``.

    A coded refusal (`api/refusals.coded_refusal`: the engine's own 409s, the
    approval gates, the resubmit and review refusals) keeps its ``code`` and
    ``params`` beside the English, as §357's close refusal does, so the list
    states it in the reader's language.

    Anything else — a plain-string ``detail``, or a structured one that is not
    `{code, message, params}` (the GL-chart refusal) — is still a coded row:
    :data:`INVOICE_BULK_REFUSED` naming the ``target`` the row could not reach,
    with the refusal's own sentence (via `utils/http.detail_text`, never a
    stringified dict) or ``fallback`` as the English ``reason``. Every refusal
    those services raise today is coded, so this is the backstop that keeps a
    new uncoded one from landing English-only in a translated list
    (decisions §465).
    """
    detail = exc.detail
    if (
        isinstance(detail, dict)
        and isinstance(detail.get("code"), str)
        and isinstance(detail.get("params"), dict)
        and isinstance(detail.get("message"), str)
    ):
        return _coded_skip(invoice_id, detail)
    return _coded_skip(
        invoice_id,
        coded_refusal(INVOICE_BULK_REFUSED, detail_text(detail) or fallback, status=target.value),
    )


def _coded_skip(invoice_id: uuid.UUID, refusal: dict) -> BulkStatusSkip:
    """A bulk-status skip from a coded refusal (`api/refusals.coded_refusal`):
    its English as ``reason``, its code and params for the browser to state."""
    return BulkStatusSkip(
        id=str(invoice_id),
        reason=refusal["message"],
        code=refusal["code"],
        params=refusal["params"],
    )


# Targets a human may legitimately drive in bulk. Each is routed below through
# its owning service where one exists (`approved` / `rejected` / a resubmit).
BULK_STATUS_TARGETS: frozenset[DBInvoiceStatus] = frozenset(
    {
        DBInvoiceStatus.new,
        DBInvoiceStatus.pending,
        DBInvoiceStatus.ready_for_review,
        DBInvoiceStatus.approved,
        DBInvoiceStatus.rejected,
        DBInvoiceStatus.done,
    }
)


@router.post("/bulk/status", response_model=BulkStatusResponse, response_model_exclude_none=True)
async def bulk_status_change(
    body: BulkStatusRequest,
    db: AsyncSession = Depends(get_tenant_db),
    org: Organization = Depends(get_tenant),
    user: User = Depends(require_roles(*INVOICE_ENTRY_ROLES)),
    entity_id: uuid.UUID | None = Depends(get_entity_id),
):
    target = DBInvoiceStatus(body.status.value)
    if target not in BULK_STATUS_TARGETS:
        reason = BULK_STATUS_REFUSALS.get(target, "it is driven by the workflow engine")
        raise HTTPException(
            status_code=422,
            detail=(f"Bulk status change cannot set '{target.value}' — {reason}."),
        )
    # A clerk may bulk-submit for review, resubmit and send back to draft —
    # never approve, reject or close (`invoice_entry.ENTRY_BULK_STATUS_TARGETS`).
    if is_entry_only(user) and target not in ENTRY_BULK_STATUS_TARGETS:
        raise HTTPException(
            status_code=403,
            detail=coded_refusal(
                INVOICE_ENTRY_WINDOW_CLOSED,
                f"AP clerks cannot bulk-set invoices to '{target.value}'.",
                status=target.value,
            ),
        )

    reason_text = (body.reason or "").strip()
    if target == DBInvoiceStatus.rejected and not reason_text:
        # `review.reject_invoice` records the reason on the audit row AND on the
        # `review_rejected` exception the AP queue works from; a reasonless bulk
        # rejection would leave the supplier with nothing to correct.
        raise HTTPException(
            status_code=422,
            detail="A rejection reason is required when bulk-rejecting invoices.",
        )

    ids = body.ids
    # The version of each row the approver saw, keyed by invoice id. Only the
    # `approved` target reads it (`api/invoice_version.py`); once supplied, a
    # row missing from it is skipped like a stale one — the client opted in,
    # so an id it did not bind is one it cannot vouch for.
    expected_versions: dict[uuid.UUID, datetime] | None = None
    if body.expected_updated_at is not None:
        try:
            expected_versions = {uuid.UUID(k): v for k, v in body.expected_updated_at.items()}
        except ValueError:
            raise HTTPException(
                status_code=422, detail="expected_updated_at keys must be invoice ids."
            ) from None
    actor_roles = {r.name for r in user.roles}
    entry_only = is_entry_only(user)
    # One sole-user answer for the batch's segregation refusals, read only if
    # a row is refused (`approval_chain.SoleUserLookup`).
    sole_user = SoleUserLookup(user.id, user.workspace_id)

    # Judge every row, then move them. A move can need an exchange rate or an
    # anomaly-model answer (`refresh_warnings`), and the batch holds every
    # row's lock, so what is missing is asked with nothing held and the batch
    # is judged again from the lock (decisions §980). Nothing is written,
    # audited or sent before the last judging: an attempt that ends in a
    # question leaves no trace.
    answers = BatchAnswers(org.settings)
    began: dict[uuid.UUID, DBInvoiceStatus] = {}
    while True:
        # Scoped to the selected entity like the single-invoice routes, and
        # row-locked in id order: every status read below decides a transition,
        # so it must not come from a row a concurrent approval or edit is
        # changing.
        result = await db.execute(
            apply_entity_scope(select(Invoice).where(Invoice.id.in_(ids)), Invoice, entity_id)
            .order_by(Invoice.id)
            .with_for_update()
        )
        invoices = result.scalars().all()
        # Closing by hand asks the rule `/complete` asks
        # (`api/workflow.close_refusals`, decisions §357): only from `new` /
        # `approved`, and never while a live payment or card holds the invoice —
        # a staged or exported run, or a minted card, leaves it `approved`, and
        # `done` would take it off the payable set with our rail still paying
        # it. Read for the whole locked batch at once, under each attempt's lock.
        close_refused: dict[uuid.UUID, dict] = {}
        if target == DBInvoiceStatus.done:
            from app.api.workflow import close_refusals

            close_refused = await close_refusals(db, invoices)

        refused: dict[uuid.UUID, BulkStatusSkip] = {}
        settled: dict[uuid.UUID, OutsideAnswers] = {}
        unanswered: dict[uuid.UUID, OutsideQuestions] = {}
        for inv in invoices:
            source = began.setdefault(inv.id, inv.status)
            skip = _bulk_status_refusal(
                inv,
                target,
                entry_only=entry_only,
                close_refused=close_refused,
                expected_versions=expected_versions,
            )
            if skip is not None:
                refused[inv.id] = skip
            elif not _bulk_move_is_checked(inv, target):
                continue
            elif inv.status != source:
                # Someone moved it while the answers were awaited. From another
                # status this target is another action (a submit is not a
                # resubmit), so the caller decides again.
                refused[inv.id] = _unsettled_skip(inv.id)
            else:
                try:
                    settled[inv.id] = await answers.settle(db, inv)
                except OutsideAnswerNeeded as needed:
                    unanswered[inv.id] = needed.questions
        if not unanswered or not answers.can_ask:
            break
        await db.rollback()
        await answers.ask(unanswered)
    refused.update({invoice_id: _unsettled_skip(invoice_id) for invoice_id in unanswered})

    # Plain values: a row whose move is rolled back is expired with it.
    rows = [(inv.id, inv.invoice_number, inv) for inv in invoices]
    updated = 0
    partials: list[BulkStatusPartial] = []
    # An id that does not exist, or sits outside the selected entity, is
    # reported rather than silently dropped from the batch.
    found = {invoice_id for invoice_id, _number, _inv in rows}
    skipped: list[BulkStatusSkip] = [
        _coded_skip(i, coded_refusal(INVOICE_BULK_NOT_FOUND, "invoice not found"))
        for i in ids
        if i not in found
    ]
    # Who received and who inspected each invoice's goods, for the receiving /
    # inspecting ≠ approving gates in `approve_invoice` — resolved for the
    # whole locked batch up front rather than per row.
    receivers: dict[uuid.UUID, frozenset[str]] = {}
    inspectors: dict[uuid.UUID, frozenset[str]] = {}
    if target == DBInvoiceStatus.approved:
        from app.services.approval_chain import (
            inspection_recorders_by_invoice,
            receipt_recorders_by_invoice,
        )

        receivers = await receipt_recorders_by_invoice(db, invoices)
        inspectors = await inspection_recorders_by_invoice(db, invoices)

    for invoice_id, _number, inv in rows:
        if invoice_id in refused:
            skipped.append(refused[invoice_id])
            continue
        # A savepoint per row. A move can write before a control refuses (the
        # approval-chain routing in `state_data`, the embedding), and the batch
        # commits once at the end: a skipped row leaves nothing behind, and a
        # row that fails outright costs only itself, so the count and the skips
        # are what was saved. If the commit fails, nothing was.
        try:
            async with db.begin_nested():
                partial = await _bulk_status_move(
                    db,
                    inv,
                    target,
                    user=user,
                    actor_roles=actor_roles,
                    org_settings=org.settings,
                    reason=reason_text,
                    receipt_recorders=receivers.get(invoice_id, frozenset()),
                    inspection_recorders=inspectors.get(invoice_id, frozenset()),
                    sole_user=sole_user,
                    # Settled above, under this lock. Without an entry the move
                    # cannot need one; it is never left to ask from here.
                    ahead=settled.get(invoice_id, NOTHING_ASKED),
                )
        except HTTPException as exc:
            # The service's own `detail` names WHICH control fired; that's what
            # the caller needs to know, not a generic label.
            skipped.append(
                _refused_skip(
                    invoice_id,
                    exc,
                    _BULK_REFUSED_FALLBACK.get(target, "transition was refused"),
                    target,
                )
            )
            continue
        except Exception as exc:  # noqa: BLE001 — reported on the row, never dropped
            # Class name and where, never the message: a database error's text
            # can carry the row.
            frames = traceback.extract_tb(exc.__traceback__)
            _log.error(
                "bulk status change failed for invoice %s: %s at %s",
                invoice_id,
                exc.__class__.__name__,
                " > ".join(f"{f.name}:{f.lineno}" for f in frames),
            )
            skipped.append(
                _coded_skip(
                    invoice_id,
                    coded_refusal(
                        INVOICE_BULK_REFUSED,
                        "the change failed and this invoice was left as it was",
                        status=target.value,
                    ),
                )
            )
            continue
        updated += 1
        if partial is not None:
            partials.append(partial)
    await db.commit()

    numbers = {str(invoice_id): number for invoice_id, number, _inv in rows}
    for skip in skipped:
        skip.invoice_number = numbers.get(skip.id)
    return BulkStatusResponse(updated=updated, skipped=skipped, partially_approved=partials)


_BULK_REFUSED_FALLBACK = {
    DBInvoiceStatus.approved: "approval was refused",
    DBInvoiceStatus.rejected: "rejection was refused",
}


def _unsettled_skip(invoice_id: uuid.UUID) -> BulkStatusSkip:
    """A row whose checks got no answer that still fits it (decisions §980)."""
    return _coded_skip(
        invoice_id,
        coded_refusal(
            INVOICE_CHECKS_UNSETTLED,
            "this invoice's checks could not be completed: the data they depend on kept "
            "changing, or an outside service took too long. It was not changed; try again",
        ),
    )


def _bulk_status_refusal(
    inv: Invoice,
    target: DBInvoiceStatus,
    *,
    entry_only: bool,
    close_refused: dict[uuid.UUID, dict],
    expected_versions: dict[uuid.UUID, datetime] | None,
) -> BulkStatusSkip | None:
    """Why `POST /bulk/status` itself won't move the locked ``inv``, or None.
    Writes nothing. The services and the engine refuse in the move."""
    from app.services.review import holds_recallable_approval, refuse_unless_in_review
    from app.services.workflow_engine import (
        INVOICE_ONCE_APPROVED_NOT_TO_DRAFT,
        ONCE_APPROVED_NOT_TO_DRAFT,
        ever_approved,
    )

    # A clerk's batch moves only invoices still in entry: from `new`,
    # `rejected` or `failed`, never approved before (same skip-and-report contract).
    if entry_only and (inv.status not in ENTRY_BULK_STATUS_SOURCES or not in_entry_window(inv)):
        return _coded_skip(
            inv.id,
            coded_refusal(
                INVOICE_ENTRY_WINDOW_CLOSED,
                f"AP clerks can bulk-change only new, rejected or failed invoices "
                f"that were never approved ({inv.status.value})",
                status=inv.status.value,
            ),
        )
    if inv.id in close_refused:
        return _coded_skip(inv.id, close_refused[inv.id])
    if inv.status in IMMUTABLE_STATUSES:
        return _coded_skip(
            inv.id,
            coded_refusal(
                INVOICE_STATUS_IMMUTABLE,
                f"invoice is in an immutable status ({inv.status.value})",
                status=inv.status.value,
            ),
        )
    if inv.status == DBInvoiceStatus.pending and target == DBInvoiceStatus.new:
        # `pending → new` exists for the extraction worker's AI-reading pause
        # only (decisions §253). A `pending` invoice is mid-read: sent back to
        # draft by hand, the still-running extraction would then land its own
        # transition on top of whatever was keyed meanwhile.
        return _coded_skip(inv.id, still_extracting())
    if (
        inv.status == DBInvoiceStatus.failed
        and target == DBInvoiceStatus.new
        and ever_approved(inv)
    ):
        # A failed ERP push, not a failed read: `take_over_failed_read` leaves
        # it alone (decisions §697), and the engine would refuse it too.
        return _coded_skip(
            inv.id, coded_refusal(INVOICE_ONCE_APPROVED_NOT_TO_DRAFT, ONCE_APPROVED_NOT_TO_DRAFT)
        )
    if target == DBInvoiceStatus.approved:
        # Bulk approve is a review decision like the four single doors (in-app,
        # email, Slack, Teams), so it reads their one predicate: a row not in
        # `ready_for_review` (a `new` draft, a `pending` row mid-read, a
        # `rejected` one) is skipped with `invoice_not_in_review`, never
        # approved past the review stage it never entered (decisions §418).
        try:
            refuse_unless_in_review(inv)
        except HTTPException as exc:
            return _refused_skip(inv.id, exc, "invoice is not awaiting review", target)
        if expected_versions is not None:
            seen = expected_versions.get(inv.id)
            if seen is None or not matches_loaded_version(inv, seen):
                return _coded_skip(
                    inv.id, coded_refusal(INVOICE_STALE_APPROVAL, STALE_APPROVAL_MESSAGE)
                )
    if target == DBInvoiceStatus.ready_for_review and inv.status != DBInvoiceStatus.rejected:
        if holds_recallable_approval(inv):
            # `approved` / `failed → ready_for_review` is a RECALL of the
            # approval (decisions §374): one invoice at a time, with a reason,
            # through `POST /{id}/recall-approval` and its claim / ERP gate
            # (`review.recall_refusal`). A bare transition here would skip all
            # of it, and the SoD stamp and chain reset with it. (The engine
            # refuses the edge to anyone else anyway — `workflow_engine.
            # RECALL_EDGES` — so a never-approved `failed` row goes on to the
            # move and is skipped with that refusal.)
            return _coded_skip(
                inv.id,
                coded_refusal(
                    INVOICE_RECALL_ONE_AT_A_TIME,
                    "an approval is recalled one invoice at a time, with a reason: "
                    "use Recall approval on the invoice",
                ),
            )
        # The `/complete` submit's own required-field check, so the bulk bar
        # can't queue an invoice with no vendor, number or amount for approval
        # that the single-invoice submit would refuse.
        missing = missing_required_fields(inv)
        if missing:
            from app.api.workflow import INVOICE_REQUIRED_FIELDS_MISSING

            return _coded_skip(
                inv.id,
                coded_refusal(
                    INVOICE_REQUIRED_FIELDS_MISSING,
                    f"Required fields missing: {', '.join(missing)}",
                    fields=missing,
                ),
            )
    return None


def _bulk_move_is_checked(inv: Invoice, target: DBInvoiceStatus) -> bool:
    """Whether moving ``inv`` to ``target`` re-derives its warnings, and so can
    need an outside answer. An approval or a rejection does not. Nor does a
    move the engine will refuse: its row must cost no outside call."""
    from app.services.workflow_engine import refuse_transition

    if target in (DBInvoiceStatus.approved, DBInvoiceStatus.rejected):
        return False
    if inv.status == DBInvoiceStatus.failed and target == DBInvoiceStatus.new:
        return True  # `take_over_failed_read`'s own edge
    try:
        refuse_transition(inv, target, action_name="invoice.bulk_status_change")
    except HTTPException:
        return False
    return True


async def _bulk_status_move(
    db: AsyncSession,
    inv: Invoice,
    target: DBInvoiceStatus,
    *,
    user: User,
    actor_roles: set[str],
    org_settings: dict | None,
    reason: str,
    receipt_recorders: frozenset[str],
    inspection_recorders: frozenset[str],
    sole_user: SoleUserLookup,
    ahead: OutsideAnswers,
) -> BulkStatusPartial | None:
    """Move one locked row :func:`_bulk_status_refusal` let through, by the
    service that owns the move. Raises that service's refusal."""
    if target == DBInvoiceStatus.approved:
        # Bulk-approving must NOT bypass the approval controls. Routing a
        # transition straight to `approved` skipped segregation-of-duties, the
        # max-amount cap, and the CFO gate — so an AP manager could bulk-approve
        # their own uploads or push a CFO-gated invoice through. Each invoice
        # runs through the same path the single-invoice endpoint uses.
        from app.services.review import approve_invoice

        await approve_invoice(
            db,
            inv,
            actor_id=user.id,
            actor_name=user.full_name,
            actor_roles=actor_roles,
            org_settings=org_settings,
            receipt_recorders=receipt_recorders,
            inspection_recorders=inspection_recorders,
            sole_user=sole_user,
        )
        if inv.status == DBInvoiceStatus.ready_for_review:
            # The door recorded this level's sign-off and the chain still
            # needs another: signed, not approved (`BulkStatusPartial`).
            return await _partial_approval(db, inv)
        return None
    if target == DBInvoiceStatus.rejected:
        # The same story on the other branch: a bare transition wrote no
        # `review_rejected` exception, never bumped `rejection_count`, and — the
        # part that actually corrupts a later approval — never CLEARED
        # `WorkflowInstance.state_data["approval_levels"]`, so a reworked
        # invoice resumed its approval chain at the level it was rejected at and
        # counted a pre-correction approval as still valid. This is the single
        # chokepoint that clears it.
        from app.services.review import reject_invoice

        await reject_invoice(db, inv, actor_id=user.id, actor_name=user.full_name, reason=reason)
        return None
    if inv.status == DBInvoiceStatus.failed and target == DBInvoiceStatus.new:
        # A failed read taken over by hand (decisions §697): its owner also
        # reopens the workflow instance the failure closed.
        from app.services.workflow_engine import take_over_failed_read

        await take_over_failed_read(db, inv, actor_id=user.id, via="bulk_status")
    elif target == DBInvoiceStatus.ready_for_review and inv.status == DBInvoiceStatus.rejected:
        # `rejected → ready_for_review` is a RESUBMIT: its owner opens the new
        # review WorkflowStep the approval queue works from. A bare transition
        # put the invoice back in the queue with no open step to act on.
        from app.services.review import resubmit_invoice

        await resubmit_invoice(db, inv, actor_id=user.id)
    else:
        await transition_invoice(
            db, inv, target, actor_id=user.id, action_name="invoice.bulk_status_change"
        )
    await refresh_warnings(db, inv, org_settings=org_settings, ahead=ahead)
    return None


async def _partial_approval(db: AsyncSession, inv: Invoice) -> BulkStatusPartial:
    """The partial-approval row for ``inv``, which an approval left in review:
    the chain level now awaiting a decision (1-based) of how many."""
    from app.services.approval_chain import get_chain_progress
    from app.services.workflow_engine import get_workflow_instance

    instance = await get_workflow_instance(db, inv.id)
    chain = get_chain_progress(instance) if instance is not None else {}
    levels = len(chain.get("levels") or [])
    current = int(chain.get("current_level", 0) or 0)
    return BulkStatusPartial(
        id=str(inv.id),
        invoice_number=inv.invoice_number,
        next_level=min(current, max(levels - 1, 0)) + 1,
        levels=max(levels, 1),
    )


@router.post("/bulk/export", responses=refusal_responses({404: "None of the invoices exist."}))
async def bulk_export(
    body: BulkExportRequest,
    db: AsyncSession = Depends(get_tenant_db),
    user: User = Depends(get_current_user),
    entity_id: uuid.UUID | None = Depends(get_entity_id),
):
    """Export a hand-picked set of invoices as CSV, JSON or XML.

    Scoped to the caller's entity selector, as the list, `bulk/delete`,
    `bulk/status` and every single-invoice read are: an id in another entity is
    dropped exactly as a nonexistent id is, so the export is no oracle for a
    sibling subsidiary's ids, and an all-out-of-scope selection is the same 404
    as an all-missing one (decisions §509)."""
    result = await db.execute(
        apply_entity_scope(select(Invoice), Invoice, entity_id).where(Invoice.id.in_(body.ids))
    )
    invoices = result.scalars().all()

    if not invoices:
        raise HTTPException(status_code=404, detail="No invoices found")

    rows = [_invoice_to_export_dict(inv) for inv in invoices]

    if body.format == "xml":
        root = ET.Element("Invoices")
        for row in rows:
            inv_el = ET.SubElement(root, "Invoice")
            for key, value in row.items():
                child = ET.SubElement(inv_el, key)
                child.text = value if value is not None else ""
        content = ET.tostring(root, encoding="unicode", xml_declaration=True)
        return Response(
            content=content,
            media_type="application/xml",
            headers={"Content-Disposition": 'attachment; filename="invoices-export.xml"'},
        )

    elif body.format == "csv":
        output = io.StringIO()
        writer = csv.DictWriter(output, fieldnames=rows[0].keys())
        writer.writeheader()
        # Neutralize CSV formula injection (CWE-1236) — attacker-controlled
        # fields (vendor name) flow into a CSV a CFO opens in Excel.
        writer.writerows({k: csv_safe_cell(v) for k, v in r.items()} for r in rows)
        return Response(
            content=output.getvalue(),
            media_type="text/csv",
            headers={"Content-Disposition": 'attachment; filename="invoices-export.csv"'},
        )

    else:
        return rows


@router.post(
    "/bulk-recode-gl",
    responses=refusal_responses(
        {400: "`vendor_id` is not a valid id, or `from_date` is after `to_date`."}
    ),
)
async def bulk_recode_gl_endpoint(
    body: BulkRecodeGLRequest,
    db: AsyncSession = Depends(get_tenant_db),
    org: Organization = Depends(get_tenant),
    user: User = Depends(require_roles(ROLE_ADMIN)),
    org_id: uuid.UUID = Depends(get_org_id),
    ctrl_db: AsyncSession = Depends(get_control_db),
):
    """Re-apply GL codes to a date / vendor scoped slice of invoices.

    Strategy: vendor priors first (free), then AI re-extraction for
    invoices with no usable prior (billed, opt-in via
    `include_ai_fallback`). Defaults to dry-run; the response includes
    the changes that would land plus per-source counts.

    Eligibility: invoices in immutable statuses (sending_to_erp through
    paid) are skipped — re-coding a posted invoice would create
    reconciliation drift with the ERP.

    A pass that writes saves each invoice by itself, judged again under its
    lock, and nothing is held during an AI read (decisions §1002). So it
    answers 200 with true counts even when some invoices were left out, and
    what it saved stays saved if the request is cut short.
    """
    try:
        vendor_uuids = [uuid.UUID(v) for v in body.vendor_ids]
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=f"Invalid vendor_id: {exc}") from exc

    if body.from_date and body.to_date and body.from_date > body.to_date:
        raise HTTPException(status_code=400, detail="from_date must be <= to_date")

    filt = RecodeFilter(
        from_date=body.from_date,
        to_date=body.to_date,
        vendor_ids=vendor_uuids,
    )

    report = await bulk_recode_gl(
        db,
        organization_id=org_id,
        filt=filt,
        include_ai_fallback=body.include_ai_fallback,
        dry_run=body.dry_run,
        actor_id=user.id,
        org_settings=org.settings,
        ctrl_db=ctrl_db,
    )

    return report.as_dict()

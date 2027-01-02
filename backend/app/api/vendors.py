"""Vendor CRUD endpoints with verification workflow + portal-user management."""

import csv
import dataclasses
import io
import logging
import uuid
from collections import Counter
from datetime import UTC, datetime

from fastapi import APIRouter, Depends, File, HTTPException, Query, UploadFile, status
from fastapi.responses import Response
from sqlalchemy import delete as sa_delete
from sqlalchemy import false, func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import (
    ROLE_ADMIN,
    ROLE_AP_CLERK,
    ROLE_AP_MANAGER,
    ROLE_CFO,
    ensure_live_erp_entitled,
    get_org_id,
    holds_any_permission,
    require_permission,
    require_role_or_permission,
    require_roles,
)
from app.api.erp_listing_sync import read_listing_committing_pages
from app.api.held_by import held_by_entity_scope, held_by_ids
from app.api.openapi_refusals import refusal_responses
from app.api.pagination import (
    MAX_SELECT_ALL_IDS,
    MatchingIdsResponse,
    PaginationParams,
    paginated,
    pagination_params,
)
from app.api.permissions import (
    PERM_VENDOR_BANK_CHANGE_APPROVE,
    PERM_VENDOR_BLOCK,
    PERM_VENDOR_MANAGE,
    PERM_VENDOR_SANCTIONS_ADJUDICATE,
)
from app.api.refusals import (
    ActionRefusal,
    coded_refusal,
    erp_pull_failure,
    role_not_permitted,
)
from app.api.set_password_links import (
    expiry_sentence,
    link_unavailable,
    mint_portal_link,
    require_link_base,
    send_set_password_email,
)
from app.api.sorting import SortParams, resolve_order_by, sort_params
from app.database import get_control_db
from app.models.contract import Contract
from app.models.credit_memo import CreditMemo
from app.models.discount import DiscountOffer
from app.models.invoice import Invoice, InvoiceStatus
from app.models.invoice_embedding import InvoiceEmbedding
from app.models.invoice_status import PRE_APPROVAL_STATUSES, SETTLED_STATUSES
from app.models.organization import Organization
from app.models.procurement import PurchaseOrder
from app.models.sanctions_adjudication import SanctionsAdjudication
from app.models.sanctions_check import SanctionsCheck
from app.models.user import User
from app.models.vendor import Vendor
from app.models.vendor_change_request import VendorChangeRequest
from app.models.vendor_priors import VendorExtractionPrior
from app.models.vendor_user import VendorUser
from app.models.virtual_card import VirtualCard
from app.schemas.portal import (
    PortalInviteRequest,
    PortalInviteResponse,
    PortalUserResponse,
)
from app.schemas.sanctions import (
    SanctionsAdjudicateRequest,
    SanctionsAdjudicationResponse,
    SanctionsAdjudicationRevokeRequest,
    SanctionsCheckResponse,
    ScreeningReviewItem,
    VendorBlockRequest,
)
from app.schemas.vendor import (
    ScreeningReviewQueueResponse,
    VendorBankChangeRequest,
    VendorBulkExportRequest,
    VendorBulkScreenRequest,
    VendorBulkScreenResponse,
    VendorBulkScreenSkip,
    VendorBulkStatusRequest,
    VendorBulkStatusResponse,
    VendorBulkStatusSkip,
    VendorCardRevocationResponse,
    VendorChangeRequestResponse,
    VendorChangeReviewRequest,
    VendorCreate,
    VendorErpCandidate,
    VendorErpLinkItem,
    VendorErpLinkRequest,
    VendorErpLinkResponse,
    VendorErpLinksResponse,
    VendorErpSearchRequest,
    VendorErpSearchResponse,
    VendorErpUnlinkRequest,
    VendorErpUnlinkResponse,
    VendorResponse,
    VendorStatusCounts,
    VendorUpdate,
    validate_account_pair,
    validate_bank_routing_fields,
)
from app.services import password_reset, sanctions_adjudication
from app.services.audit_access import build_field_diff, log_access
from app.services.audit_dispatch import dispatch_audit
from app.services.credential_crypto import CredentialCryptoError
from app.services.csv_import import MAX_CSV_IMPORT_SIZE, import_vendors_csv
from app.services.email_adapters import EmailMessage
from app.services.email_text import (
    address_for_email,
    name_for_email,
    org_name_for_email,
    vendor_name_for_email,
    workspace_label_for_email,
)
from app.services.erp_data_deletion import refuse_if_disconnected
from app.services.erp_field_origin import record_write
from app.services.erp_link_realm import connection_realm
from app.services.merged_vendor_screen import (
    lock_vendor_for_edit,
    manual_screen_refusal,
    undecided_merged_screen_refusal,
)
from app.services.privacy_erasure import vendor_user_is_erased
from app.services.provider_credentials import (
    CREDENTIALS_UNAVAILABLE_DETAIL,
    provider_config,
)
from app.services.report_export import csv_safe_cell
from app.services.sanctions_categories import (
    categories_from_raw_response,
    has_adverse_media,
)
from app.services.screened_vendor import (
    may_have_screened,
    on_or_screened,
    return_moved_checks,
    screened_labels,
)
from app.services.session_management import revoke_user_sessions
from app.services.vendor_bank_change import flag_invoice_for_bank_change
from app.services.vendor_card_revocation import revoke_vendor_cards
from app.services.vendor_change_controls import change_request_approve_refusal
from app.services.vendor_email_change import pending_email_change
from app.services.vendor_erp_manual_link import (
    ErpManualLinkError,
    link_vendor_to_erp_record,
    search_candidates,
    search_refusal,
)
from app.services.vendor_erp_unlink import (
    ErpUnlinkError,
    unlink_vendor_erp_link,
    vendor_erp_links,
)
from app.services.vendor_notifications import (
    notify_old_vendor_email_of_change_request,
    notify_vendor_of_change_request_outcome,
    vendor_notice_locale,
)
from app.services.vendor_rescreen import ChangedVendorScreens
from app.services.vendor_screening import (
    ScreenNotRecordedError,
    screen_best_effort,
    screen_vendor_record,
)
from app.services.vendor_sync import sync_vendors_from_erp
from app.services.vendor_tax_id import rekey_tax_id, resolve_masked_tax_id
from app.services.workflow_engine import VALID_TRANSITIONS
from app.tenant import (
    apply_entity_scope,
    ensure_in_entity_scope,
    get_entity_id,
    get_tenant,
    get_tenant_db,
    get_write_entity_id,
)

# What a banking secret IS, and how it is reduced, lives in
# `app/utils/bank_masking.py` — the DSAR export needs the same answer, and a
# service importing a router to get it would be the wrong dependency
# direction. These aliases keep this module's long-standing private names
# (and every existing call site + test) pointing at that one definition.
# `_BANK_SECRET_KEYS` has no caller left here since the summary moved, but
# it is re-exported because tests and docs name it at this path.
from app.utils.bank_masking import BANK_SECRET_KEYS as _BANK_SECRET_KEYS  # noqa: F401
from app.utils.bank_masking import bank_details_audit_summary as _bank_details_audit_summary
from app.utils.bank_masking import last4 as _last4
from app.utils.body_limits import read_upload_or_413
from app.utils.emails import email_domain, email_matches, looks_like_email, normalize_email
from app.utils.search import ilike_contains
from app.utils.tenant_urls import tenant_base_url

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/vendors", tags=["vendors"])

#: The vendor READS a vendor-permission holder needs to reach the rows it acts
#: on — the list, its select-all ids, its chip counts and the detail the Block /
#: Edit controls open from. The system roles keep exactly the set they had
#: (admin, ap_manager, cfo); a custom role holding only `vendor.manage` or
#: `vendor.block` is admitted too, where the role-only gate answered 403 on the
#: list its own permission acts on. `cfo` holds no vendor permission, so this
#: cannot be a plain `require_permission` the way the payment-run list is.
_VENDOR_READ = require_role_or_permission(
    roles=(ROLE_ADMIN, ROLE_AP_MANAGER, ROLE_CFO),
    permissions=(PERM_VENDOR_MANAGE, PERM_VENDOR_BLOCK),
)


def _merge_bank_details(existing: dict | None, incoming: dict | None) -> dict | None:
    """Merge an incoming `bank_details` partial into the stored JSONB.

    The column has historically held arbitrary processor metadata, so a
    PATCH that only sets `counterparty_id` must not clobber sibling
    keys. Empty string and ``None`` are treated as "clear this key" so
    the UI can remove a counterparty without inventing a magic value.
    A fully-cleared dict is collapsed back to ``None``.
    """
    merged = dict(existing or {})
    for k, v in (incoming or {}).items():
        if v is None or v == "":
            merged.pop(k, None)
        else:
            merged[k] = v
    return merged or None


_IDENTITY_FIELDS = frozenset({"name", "tax_id", "bank_details", "beneficial_owner_data"})

# Scalar vendor fields whose before/after we record verbatim in the
# `vendor.updated` audit diff. `bank_details` and `tax_id` are handled
# separately because their raw values are PII / banking data and must be
# masked (last-4 only) — see `_bank_details_audit_summary` / the tax_id path.
# `email` is not here: `PATCH` never applies it (it stages, `_stage_ap_email_change`),
# and its trail records domains only, as the change-request rows do.
_AUDITABLE_SCALAR_FIELDS = (
    "name",
    "code",
    "phone",
    "address",
    "payment_terms",
    "accepts_virtual_cards",
    "status",
)


# Each full bank number and the display last-4 a vendor read derives from it.
_FULL_NUMBER_LAST4_KEYS: tuple[tuple[str, str], ...] = (
    ("account_number", "account_last4"),
    ("routing_number", "routing_last4"),
    ("wire_routing_number", "wire_routing_last4"),
)


async def _stage_ap_bank_change(
    db: AsyncSession,
    *,
    vendor: Vendor,
    incoming: dict,
    user: User,
    org_id: uuid.UUID,
) -> VendorChangeRequest:
    """Stage an AP-initiated bank-details change as a pending VendorChangeRequest
    instead of applying it — the BEC / bank-redirect dual-control gate.

    An AP user with `vendor.manage` can PROPOSE new bank details, but the change
    only takes effect when a SECOND user holding `vendor.bank_change.approve`
    approves it (and the approve path refuses the proposer — see
    `approve_change_request`). This closes the one-API-call bank redirect that an
    immediate PATCH allowed. Deduped on `(vendor, bank_details, pending)`, mirrors
    the supplier-portal `_stage_change`. The proposed value carries banking data
    and is never logged — the audit breadcrumb is `{change_type, request_id, last4}`.

    The dedupe holds only under the vendor's row lock, taken here: without it
    two concurrent proposals (or this and a supplier's portal request, which
    takes the same lock in `api/portal._stage_change`) both read "nothing
    pending" and both insert.
    """
    # `key_share`, the strength the edit already holds it at: a plain `FOR UPDATE`
    # would wait for any invoice being added for this vendor.
    await db.execute(
        select(Vendor.id).where(Vendor.id == vendor.id).with_for_update(key_share=True)
    )
    dup = (
        await db.execute(
            select(VendorChangeRequest).where(
                VendorChangeRequest.vendor_id == vendor.id,
                VendorChangeRequest.change_type == "bank_details",
                VendorChangeRequest.status == "pending",
            )
        )
    ).scalar_one_or_none()
    if dup:
        raise HTTPException(
            status_code=409,
            detail="A bank-details change is already pending approval for this vendor.",
        )

    incoming = dict(incoming or {})
    # A display last-4 cannot stand in for a full number on file: the vendor
    # read shows the full number's digits, but the approver's masked queue
    # falls back to `account_last4`, so an edited last-4 would show the
    # approver an account the money is not going to (decisions §701). Ignore
    # it unless the same change touches the full number.
    stored = vendor.bank_details or {}
    for full_key, last4_key in _FULL_NUMBER_LAST4_KEYS:
        if last4_key in incoming and full_key not in incoming and stored.get(full_key):
            incoming.pop(last4_key)
    # Structural check on whatever routing coordinates the payload actually
    # carries (ABA / wire ABA / UK sort code) — an international payee has none
    # of them and is untouched. Deliberately NOT a Pydantic field validator:
    # FastAPI renders a `ValidationError` as a 422 whose body echoes the
    # rejected `input`, and the input here is the whole `bank_details` dict,
    # account number included — so validating there turned "your routing number
    # has a typo" into a response carrying banking data. Raising from the
    # chokepoint instead lets the 4xx name only the FIELD, and covers all three
    # AP entry points (create, PATCH, POST /bank-change) in one place.
    try:
        validate_bank_routing_fields(incoming)
        validate_account_pair(incoming)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    last4 = _last4(incoming.get("account_number") or incoming.get("account_last4"))
    # PII-safe preview of what WOULD change if approved (last-4s only; raw
    # secrets masked by _bank_details_audit_summary). The change isn't applied
    # to the row here — this is for the audit breadcrumb only.
    proposed_preview = _merge_bank_details(vendor.bank_details, incoming)
    change_summary = _bank_details_audit_summary(vendor.bank_details, proposed_preview)
    req = VendorChangeRequest(
        vendor_id=vendor.id,
        organization_id=org_id,
        requested_by_user_id=user.id,
        change_type="bank_details",
        status="pending",
        proposed_value={"bank_details": incoming},
    )
    db.add(req)
    await db.flush()
    details = {
        "actor_type": "ap_user",
        "change_type": "bank_details",
        "request_id": str(req.id),
        "last4": last4,
    }
    if change_summary:
        details["proposed_change"] = change_summary
    await dispatch_audit(
        db,
        correlation_id=uuid.uuid4(),
        organization_id=org_id,
        actor_id=user.id,
        action="vendor.bank_details_change_requested",
        entity_type="vendor",
        entity_id=vendor.id,
        # PII guard: never log the proposed raw value — only masked last-4s + id.
        details=details,
    )
    return req


def _proposed_ap_email(raw: str | None) -> str | None:
    """An AP-submitted vendor email in stored form, or ``None`` for a cleared
    field. Refused with a message naming the field only, never the value."""
    if raw is None or not raw.strip():
        return None
    value = normalize_email(raw)
    if not looks_like_email(value):
        raise HTTPException(status_code=422, detail="email is not a valid email address")
    return value


async def _pending_email_change(
    db: AsyncSession, vendor_id: uuid.UUID
) -> VendorChangeRequest | None:
    """The vendor's pending ``email`` change request, whoever staged it."""
    return await pending_email_change(db, vendor_id)


async def _stage_ap_email_change(
    db: AsyncSession,
    *,
    vendor: Vendor,
    raw_email: str | None,
    user: User,
    org: Organization,
) -> VendorChangeRequest | None:
    """Stage an employee's change of a vendor's contact email for a second
    person's approval, exactly as a supplier's own change is (decisions §639).

    ``Vendor.email`` is where the one-time virtual-card reveal link goes, so
    re-pointing it redirects a payment credential: one `vendor.manage` holder
    could otherwise send the next card to a mailbox they own, alone. The
    request is the §639 ``email`` kind, applied only by
    ``approve_change_request`` under ``vendor.bank_change.approve``, whose
    ``requested_by_user_id`` check refuses the requester.

    Returns the pending request the vendor now has (new, or the identical one
    already waiting), or ``None`` when the submitted address is the current one
    (an edit form resends every field). A different address while one is
    pending is a 409, as on the portal. The trail carries domains only; the
    current address is told a change was asked for, without the new one, so
    its owner can object before anyone approves it.
    """
    proposed = _proposed_ap_email(raw_email)
    current = normalize_email(vendor.email) if vendor.email else None
    if proposed == current:
        return None
    pending = await _pending_email_change(db, vendor.id)
    if pending is not None:
        if (pending.proposed_value or {}).get("email") == proposed:
            return pending
        raise HTTPException(
            status_code=409,
            detail="An email change is already pending approval for this vendor.",
        )

    req = VendorChangeRequest(
        vendor_id=vendor.id,
        organization_id=org.id,
        requested_by_user_id=user.id,
        change_type="email",
        status="pending",
        # `from_email` pins the address this request replaces: approval
        # refuses once `vendor.email` has moved on (decisions §639).
        proposed_value={"email": proposed, "from_email": current},
    )
    db.add(req)
    await db.flush()
    await dispatch_audit(
        db,
        correlation_id=uuid.uuid4(),
        organization_id=org.id,
        actor_id=user.id,
        action="vendor.email_change_requested",
        entity_type="vendor",
        entity_id=vendor.id,
        # PII guard: where the mail would go, never the mailbox.
        details={
            "actor_type": "ap_user",
            "change_type": "email",
            "request_id": str(req.id),
            "old_domain": email_domain(vendor.email),
            "new_domain": email_domain(proposed),
        },
    )
    notify_old_vendor_email_of_change_request(
        db,
        old_email=vendor.email,
        org_name=org_name_for_email(org),
        org_settings=org.settings,
        base_url=tenant_base_url(org.slug, org.settings),
        locale=await vendor_notice_locale(db, vendor.id, vendor.email),
        requested_by_staff=True,
    )
    return req


async def _screen_best_effort(
    db: AsyncSession,
    *,
    vendor: Vendor,
    org: Organization,
    org_id: uuid.UUID,
    check_type: str,
    actor_id: uuid.UUID | None,
) -> None:
    """Thin `org`-taking wrapper over `vendor_screening.screen_best_effort`.

    The body moved to the service so the enrichment apply path — which also
    writes `Vendor.name` — can reuse it instead of skipping the re-screen (a
    private copy in this router is how that gap arose). This wrapper stays
    because every call site here already holds the `Organization`.
    """
    await screen_best_effort(
        db,
        vendor=vendor,
        org_settings=org.settings,
        org_id=org_id,
        check_type=check_type,
        actor_id=actor_id,
    )


# Where money has already left: nothing for the flag to stop.
_MONEY_MOVED_STATUSES = frozenset(SETTLED_STATUSES)


def _bank_change_flag_statuses() -> frozenset[InvoiceStatus]:
    """Every status on a forward path from `approved` to `paid`, DERIVED from
    `VALID_TRANSITIONS` (decisions §286).

    These are the invoices that can still reach a payment run OR an ERP push
    without a second approval. The hand-listed tuple this replaced mirrored
    `payment_gates.PAYABLE_INVOICE_STATUSES`, which is the payment-run question, and
    so missed `failed` and `sending_to_erp`: an approved invoice whose push hit
    503s sat at `failed` with no flag, and `/retry-erp` then posted the bill,
    payable from the ERP to the new bank details. It missed `sent_to_erp` too,
    which walks on to `posted_in_erp` and into our own payment queue unflagged.
    """
    reached: set[InvoiceStatus] = set()
    frontier = [InvoiceStatus.approved]
    while frontier:
        current = frontier.pop()
        # Pre-approval statuses reach money only through a fresh approval, so the
        # flag leaves them alone (`models/invoice_status.PRE_APPROVAL_STATUSES`).
        if current in reached or current in PRE_APPROVAL_STATUSES:
            continue
        reached.add(current)
        if current not in _MONEY_MOVED_STATUSES:
            frontier.extend(VALID_TRANSITIONS.get(current, set()))
    return frozenset(reached - _MONEY_MOVED_STATUSES)


_BANK_CHANGE_FLAG_STATUSES = _bank_change_flag_statuses()


async def _flag_payable_invoices_for_bank_change(
    db: AsyncSession, *, vendor: Vendor, actor_id: uuid.UUID
) -> None:
    """Raise a de-duped ``fraud_flag`` exception on every approved, unpaid
    invoice for a vendor whose bank details just changed
    (``_BANK_CHANGE_FLAG_STATUSES``), forcing a human second look before the
    next payment run pays into the new account or the ERP push posts a bill
    that can be paid there (decisions §286). Description is PII-free.

    ``actor_id`` is the approver, stamped as the exception's
    ``raised_by_user_id``. This is the ONE raise site in the codebase where the
    signed-in actor is genuinely the person the flag asks someone else to check:
    approving a bank-detail change is what re-points the money, and the flag
    exists to get a second pair of eyes on that act. Without the stamp the same
    actor could clear every flag they just raised and execute the run — which is
    precisely what `docs/authentication.md` recorded as the open end of the BEC
    chain ("not a second control against the same actor"). The payable's own
    implicated-actor set cannot reach this case: the approver is not the
    uploader of the invoices the change re-points.
    """
    invoices = (
        (
            await db.execute(
                select(Invoice).where(
                    Invoice.vendor_id == vendor.id,
                    Invoice.status.in_(_BANK_CHANGE_FLAG_STATUSES),
                    # `failed` is also where a failed EXTRACTION lands, before
                    # any approval; only an approved invoice's failed push
                    # counts. Same reading as `invoice_entry.was_ever_approved`.
                    or_(
                        Invoice.status != InvoiceStatus.failed,
                        Invoice.approval_date.is_not(None),
                        func.coalesce(Invoice.approved_by, "") != "",
                    ),
                )
            )
        )
        .scalars()
        .all()
    )
    for inv in invoices:
        await flag_invoice_for_bank_change(db, invoice=inv, actor_id=actor_id)


# `sort=` allowlist for `GET /vendors` — see `api/sorting.py`. `.id` is
# always appended as the final tie-break regardless of which column is
# picked (mirrors the pre-existing `name, id` default order below).
VENDOR_SORTABLE_COLUMNS: dict[str, object] = {
    "name": Vendor.name,
    "code": Vendor.code,
    "status": Vendor.status,
    "created_at": Vendor.created_at,
}


def _vendor_list_filters(
    query,
    *,
    search: str | None,
    status_filter: str | None,
    source: str | None,
    only_ids: set[uuid.UUID] | None = None,
):
    """Apply the vendor-list search / status / source filters to ``query``.

    ``only_ids`` narrows to a resolved set of vendors (``held_by``,
    ``api/held_by``, decisions §835); an empty set matches nothing.

    Shared by ``GET /api/vendors``, ``GET /api/vendors/ids`` and
    ``GET /api/vendors/counts`` so the
    "select all N matching" bulk-selection affordance resolves EXACTLY the
    set the table is showing — a second, independently-maintained filter
    builder is how the two would silently drift apart (the same reasoning
    as ``api/expenses.py::_expense_list_filters``).
    """
    if search:
        query = query.where(
            ilike_contains(Vendor.name, search)
            | ilike_contains(Vendor.code, search)
            | ilike_contains(Vendor.email, search)
        )
    if status_filter:
        statuses = [s.strip() for s in status_filter.split(",")]
        query = query.where(Vendor.status.in_(statuses))
    if source:
        query = query.where(Vendor.source == source)
    if only_ids is not None:
        query = query.where(Vendor.id.in_(only_ids))
    return query


async def _vendor_held_by_ids(
    held_by: uuid.UUID | None, user: User, org: Organization
) -> set[uuid.UUID] | None:
    """``?held_by=<user id>``: the vendors whose sanctions review or payment
    block holds that person's delete or erasure (``api/held_by``, decisions
    §835). ``user.manage`` only."""
    from app.api.held_by import held_by_ids
    from app.services.segregation_holds import KIND_OPEN_VENDOR_REVIEWS

    return await held_by_ids(held_by, KIND_OPEN_VENDOR_REVIEWS, user, org)


@router.get("")
async def list_vendors(
    pagination: PaginationParams = Depends(pagination_params),
    search: str | None = None,
    status_filter: str | None = Query(None, alias="status"),
    source: str | None = None,
    vendor_id: uuid.UUID | None = Query(None, alias="id"),
    held_by: uuid.UUID | None = None,
    sort: SortParams = Depends(sort_params),
    db: AsyncSession = Depends(get_tenant_db),
    user: User = Depends(_VENDOR_READ),
    org: Organization = Depends(get_tenant),
    entity_id: uuid.UUID | None = Depends(get_entity_id),
):
    from app.api.held_by import held_by_entity_scope

    # `held_by` lists every vendor the refusal counted, whichever entity the
    # switcher shows (decisions §819, §835).
    entity_id = held_by_entity_scope(held_by, entity_id)
    query = _vendor_list_filters(
        apply_entity_scope(select(Vendor), Vendor, entity_id),
        search=search,
        status_filter=status_filter,
        source=source,
        only_ids=await _vendor_held_by_ids(held_by, user, org),
    )
    # `?id=` narrows the SAME filtered, entity-scoped set to one row: the
    # /vendors page re-reads a row this way after a single-row Verify / Reject,
    # so the server says both what the row now is (its list shape, with the
    # `status_actions` verdict and invoice tally) and whether it still matches
    # the reviewer's filters — an empty page means it left them (decisions
    # §506). Not part of `_vendor_list_filters`: `/ids` and `/counts` describe
    # the whole filtered set and have no use for it.
    if vendor_id is not None:
        query = query.where(Vendor.id == vendor_id)

    count_query = select(func.count()).select_from(query.subquery())
    total = (await db.execute(count_query)).scalar() or 0

    # `.id` tie-breaker: `Vendor.name` alone isn't unique (two vendors can
    # share a name, e.g. a bulk import), so without it Postgres is free to
    # order same-name rows differently between the offset=0 and offset=N
    # queries — a row can be duplicated onto two pages or skipped entirely.
    # `sort=`/`order=` (validated against `VENDOR_SORTABLE_COLUMNS`) override
    # the default when supplied — see `api/sorting.py`.
    order_by = resolve_order_by(
        sort,
        VENDOR_SORTABLE_COLUMNS,
        id_column=Vendor.id,
        default=[Vendor.name.asc(), Vendor.id.asc()],
    )
    query = query.order_by(*order_by).offset(pagination.offset).limit(pagination.limit)
    result = await db.execute(query)
    vendors = result.scalars().all()

    # Invoice tallies for the whole page in ONE grouped query, not a
    # `COUNT(*)` per vendor. The per-row version was index-only and cheap on
    # the database — which is exactly why it never surfaced as a slow query:
    # the cost is one network round trip per row, so a `page_size=100` read
    # paid ~100 RTTs that no index can remove. Only asking once can.
    #
    # Scoped by `vendor_id` alone, deliberately: the per-row query this
    # replaces applied NO entity filter, and adding one here would silently
    # change the number every multi-entity tenant already sees. A vendor with
    # no invoices produces no group row, so `.get(..., 0)` is what keeps it on
    # the page reporting 0 rather than dropping out.
    vendor_ids = [v.id for v in vendors]
    invoice_counts: dict[uuid.UUID, int] = {}
    if vendor_ids:
        invoice_counts = {
            vendor_id: int(n)
            for vendor_id, n in (
                await db.execute(
                    select(Invoice.vendor_id, func.count())
                    .where(Invoice.vendor_id.in_(vendor_ids))
                    .group_by(Invoice.vendor_id)
                )
            ).all()
        }

    items = [
        {
            **VendorResponse.from_db(v, invoice_counts.get(v.id, 0)).model_dump(mode="json"),
            # The caller's verdict on the row's Verify / Reject, from the gate
            # those endpoints raise from (`vendor_status_actions`).
            "status_actions": vendor_status_actions(v, user),
        }
        for v in vendors
    ]

    return paginated(items, total, pagination)


# Registered BEFORE the parametric `/{vendor_id}` route so the literal `/ids`
# path isn't swallowed by `vendor_id` (which would 422 on the non-UUID
# segment). FastAPI matches routes in declaration order — the same ordering
# constraint `/counts` below sits under.
@router.get("/ids", response_model=MatchingIdsResponse)
async def list_vendor_ids(
    search: str | None = None,
    status_filter: str | None = Query(None, alias="status"),
    source: str | None = None,
    held_by: uuid.UUID | None = None,
    db: AsyncSession = Depends(get_tenant_db),
    user: User = Depends(_VENDOR_READ),
    org: Organization = Depends(get_tenant),
    entity_id: uuid.UUID | None = Depends(get_entity_id),
):
    """Every vendor id matching the caller's list filters — the resolver
    behind "select all N matching" on the vendors list page. Same filters
    (and the same shared `_vendor_list_filters`) as `GET /vendors`, so the
    two describe the same set."""
    from app.api.held_by import held_by_entity_scope

    entity_id = held_by_entity_scope(held_by, entity_id)
    query = _vendor_list_filters(
        apply_entity_scope(select(Vendor.id), Vendor, entity_id),
        search=search,
        status_filter=status_filter,
        source=source,
        only_ids=await _vendor_held_by_ids(held_by, user, org),
    )
    total = int(
        (await db.execute(select(func.count()).select_from(query.subquery()))).scalar() or 0
    )
    query = query.order_by(Vendor.name.asc(), Vendor.id.asc()).limit(MAX_SELECT_ALL_IDS)
    ids = [str(row) for row in (await db.execute(query)).scalars().all()]
    return MatchingIdsResponse(ids=ids, total=total, truncated=total > len(ids))


# The statuses a vendor may be verified (→ `active`) or rejected (→ `rejected`)
# from. ONE table, read by `POST /{vendor_id}/verify` / `/reject`, the bulk
# status endpoint and the list rows' `status_actions` verdict, so none of the
# four can offer or perform a move another refuses (issue #575 — the list page
# hid Reject on an active vendor that both endpoints accept).
_VENDOR_STATUS_STARTING: dict[str, frozenset[str]] = {
    "active": frozenset({"unverified"}),
    "rejected": frozenset({"unverified", "active"}),
}
VENDOR_STATUS_NOT_ALLOWED = "vendor_status_not_allowed"
_VENDOR_STATUS_REFUSAL_MESSAGES = {
    "active": "Vendor is not in unverified status",
    "rejected": "Vendor cannot be rejected from this status",
}


def vendor_status_refusal(vendor, target: str) -> ActionRefusal | None:
    """Why moving ``vendor`` to ``target`` (``active`` = verify, ``rejected``)
    would be refused, or ``None``.

    A vendor merged into another (``merged_into_vendor_id`` set) is refused
    whatever its status says: its invoices and history live on the survivor,
    and a status left ``unverified`` by an edit that raced the merge must not
    make it verifiable (payable) again."""
    if getattr(vendor, "merged_into_vendor_id", None) is not None:
        return ActionRefusal(
            VENDOR_STATUS_NOT_ALLOWED,
            "This vendor was merged into another and cannot change status",
            status.HTTP_409_CONFLICT,
        )
    if vendor.status in _VENDOR_STATUS_STARTING[target]:
        return None
    return ActionRefusal(
        VENDOR_STATUS_NOT_ALLOWED,
        _VENDOR_STATUS_REFUSAL_MESSAGES[target],
        status.HTTP_409_CONFLICT,
    )


# The status moves `PATCH /vendors/{id}` may make: deactivate a vendor
# (`inactive`, the un-payable direction), and reopen a deactivated one for
# verification (`unverified`). Nothing else. Verifying (→ `active`) is
# `POST /{id}/verify`'s alone, so it runs `_VENDOR_STATUS_STARTING` and stamps
# `verified_by` / `verified_at`; rejecting is `/reject`'s. Before this a PATCH
# took any string, so `rejected` or a merged-away `inactive` vendor could be
# set straight back to `active` — payable, with nobody recorded as verifying
# it. A merged vendor (`merged_into_vendor_id` set) is never reopened: its
# invoices and history now live on the survivor.
_PATCH_STATUS_STARTING: dict[str, frozenset[str]] = {
    "inactive": frozenset({"active", "unverified"}),
    "unverified": frozenset({"inactive"}),
}
_PATCH_STATUS_REFUSAL_MESSAGES = {
    "active": "Verify a vendor with POST /api/vendors/{id}/verify, not an edit",
    "rejected": "Reject a vendor with POST /api/vendors/{id}/reject, not an edit",
}


def patch_status_refusal(vendor, target: str | None) -> ActionRefusal | None:
    """Why ``PATCH /vendors/{id}`` may not set ``vendor``'s status to
    ``target``, or ``None``. Echoing the current status back is no move."""
    if target == vendor.status:
        return None
    if target is None:
        return ActionRefusal(VENDOR_STATUS_NOT_ALLOWED, "A vendor's status cannot be cleared", 422)
    if target in _PATCH_STATUS_REFUSAL_MESSAGES:
        return ActionRefusal(
            VENDOR_STATUS_NOT_ALLOWED,
            _PATCH_STATUS_REFUSAL_MESSAGES[target],
            status.HTTP_409_CONFLICT,
        )
    if target == "unverified" and getattr(vendor, "merged_into_vendor_id", None) is not None:
        return ActionRefusal(
            VENDOR_STATUS_NOT_ALLOWED,
            "This vendor was merged into another and cannot be reopened",
            status.HTTP_409_CONFLICT,
        )
    if vendor.status not in _PATCH_STATUS_STARTING.get(target, frozenset()):
        return ActionRefusal(
            VENDOR_STATUS_NOT_ALLOWED,
            f"A vendor cannot move from '{vendor.status}' to '{target}' by an edit",
            status.HTTP_409_CONFLICT,
        )
    return None


def vendor_status_actions(vendor, user: User) -> dict:
    """The caller's verdict on Verify and Reject for one vendor row — the
    endpoints' permission (``vendor.manage``), then :func:`vendor_status_refusal`."""
    from app.api.refusals import role_not_permitted

    if not holds_any_permission(user, {PERM_VENDOR_MANAGE}):
        return {"verify": role_not_permitted(), "reject": role_not_permitted()}
    out = {}
    for action, target in (("verify", "active"), ("reject", "rejected")):
        refusal = vendor_status_refusal(vendor, target)
        out[action] = refusal.verdict() if refusal is not None else None
    return out


def _scoped_vendors(entity_id: uuid.UUID | None):
    """`select(Vendor)` narrowed to the caller's entity selector with the by-id
    routes' rule (`include_shared`: an unstamped vendor is reachable from every
    entity), for the bulk endpoints that take vendor ids. A bulk call reaches
    exactly the rows the single-row routes do, never a sibling entity's."""
    return apply_entity_scope(select(Vendor), Vendor, entity_id, include_shared=True)


@router.post("/bulk/status", response_model=VendorBulkStatusResponse)
async def bulk_vendor_status(
    body: VendorBulkStatusRequest,
    db: AsyncSession = Depends(get_tenant_db),
    org: Organization = Depends(get_tenant),
    user: User = Depends(require_permission(PERM_VENDOR_MANAGE)),
    org_id: uuid.UUID = Depends(get_org_id),
    entity_id: uuid.UUID | None = Depends(get_entity_id),
):
    """Bulk verify / reject over a hand-picked set of vendors.

    Same partial-success contract as the sibling bulk endpoints
    (`api/invoices.py::bulk_status_change`, `api/expenses.py::bulk_gl_code`):
    each id is resolved independently and a vendor whose current status isn't
    a legal starting point for the target — or whose id doesn't resolve at
    all — is skipped-and-reported, never a reason to roll back the whole
    batch. Mirrors `verify_vendor` / `reject_vendor` exactly (same status
    writes, same audit actions) so a bulk call can't do anything the
    single-row endpoints wouldn't.
    """
    starting = _VENDOR_STATUS_STARTING[body.status]
    updated = 0
    skipped: list[VendorBulkStatusSkip] = []
    card_revocations: list[VendorCardRevocationResponse] = []

    parsed: dict[str, uuid.UUID] = {}
    for raw in body.ids:
        try:
            parsed[raw] = uuid.UUID(raw)
        except ValueError:
            continue
    # Every vendor is locked up front, in one statement ordered by id, the
    # order `vendor_merge.merge_vendors` locks in. Locking per id in request
    # order, held to the final commit, let two bulk calls with reversed lists
    # (or a bulk call racing a merge) deadlock. Locked like the single-row
    # routes, so the status gate reads the committed row (a concurrent verify,
    # reject, edit or merge). Out of the entity selector reads as "not found",
    # as the single-row route's 404 does (decisions §509).
    lock_ids = sorted(set(parsed.values()), key=lambda u: u.bytes)
    locked: dict[uuid.UUID, Vendor] = {}
    if lock_ids:
        rows = (
            (
                await db.execute(
                    _scoped_vendors(entity_id)
                    .where(Vendor.id.in_(lock_ids))
                    .order_by(Vendor.id)
                    .with_for_update()
                    .execution_options(populate_existing=True)
                )
            )
            .scalars()
            .all()
        )
        locked = {v.id: v for v in rows}

    for raw in body.ids:
        vid = parsed.get(raw)
        if vid is None:
            skipped.append(VendorBulkStatusSkip(id=raw, reason="invalid id format"))
            continue

        vendor = locked.get(vid)
        if vendor is None:
            skipped.append(VendorBulkStatusSkip(id=raw, reason="not found"))
            continue
        if vendor_status_refusal(vendor, body.status) is not None:
            reason = (
                "vendor was merged into another"
                if vendor.merged_into_vendor_id is not None
                else f"vendor is in '{vendor.status}' status, not {sorted(starting)}"
            )
            skipped.append(VendorBulkStatusSkip(id=raw, reason=reason))
            continue

        prev_status = vendor.status
        vendor.status = body.status
        if body.status == "active":
            vendor.verified_by = user.full_name
            vendor.verified_at = datetime.now(UTC)
        await db.flush()

        await dispatch_audit(
            db,
            correlation_id=uuid.uuid4(),
            organization_id=org_id,
            actor_id=user.id,
            action="vendor.verified" if body.status == "active" else "vendor.rejected",
            entity_type="vendor",
            entity_id=vendor.id,
            details={"status": {"old": prev_status, "new": body.status}},
        )
        # Same card leg as the single-row `/reject` — a bulk call can't do
        # less than the endpoint it mirrors. A no-op for an `active` target.
        revocation = await revoke_vendor_cards(
            db,
            vendor=vendor,
            organization_id=org_id,
            org_settings=org.settings,
            actor_id=user.id,
            trigger="vendor.rejected",
        )
        if revocation is not None and revocation.cards:
            card_revocations.append(VendorCardRevocationResponse.from_result(revocation))
        updated += 1

    await db.commit()
    return VendorBulkStatusResponse(
        updated=updated, skipped=skipped, card_revocations=card_revocations
    )


@router.post("/bulk/screen", response_model=VendorBulkScreenResponse)
async def bulk_screen_vendors(
    body: VendorBulkScreenRequest,
    db: AsyncSession = Depends(get_tenant_db),
    org: Organization = Depends(get_tenant),
    user: User = Depends(require_roles(ROLE_ADMIN, ROLE_AP_MANAGER)),
    org_id: uuid.UUID = Depends(get_org_id),
    entity_id: uuid.UUID | None = Depends(get_entity_id),
):
    """Manually re-screen many vendors against the configured sanctions
    provider in one call.

    Same partial-success contract as `bulk_vendor_status` above: each vendor
    is screened independently, so a stale id or a provider failure on ONE
    vendor is skipped-and-reported rather than aborting the whole batch — a
    provider hiccup on vendor 50 of 200 shouldn't lose the other 199 re-screens
    that already succeeded. Mirrors the single-row `POST /{vendor_id}/screen`
    (same `screen_vendor_record` call, same foreground failure handling)."""
    screened = 0
    skipped: list[VendorBulkScreenSkip] = []
    card_revocations: list[VendorCardRevocationResponse] = []
    for raw in body.ids:
        try:
            vid = uuid.UUID(raw)
        except ValueError:
            skipped.append(VendorBulkScreenSkip(id=raw, reason="invalid id format"))
            continue

        # Out of the entity selector reads as "not found", as the single-row
        # route's 404 does (decisions §509).
        vendor = (
            await db.execute(_scoped_vendors(entity_id).where(Vendor.id == vid))
        ).scalar_one_or_none()
        if vendor is None:
            skipped.append(VendorBulkScreenSkip(id=raw, reason="not found"))
            continue
        if await manual_screen_refusal(db, vendor) is not None:
            skipped.append(VendorBulkScreenSkip(id=raw, reason="vendor was merged into another"))
            continue

        try:
            outcome = await screen_vendor_record(
                db,
                vendor=vendor,
                organization_id=org_id,
                org_settings=org.settings,
                check_type="manual",
                actor_id=user.id,
            )
        except ScreenNotRecordedError:
            # The provider answered, perhaps with a hit: not a skipped row. The
            # results before it are committed.
            raise
        except Exception as exc:  # noqa: BLE001
            # Log the exception type only, never the message/traceback — a
            # sanctions adapter's error string could embed a vendor
            # identifier (invariant #7, PII out of logs).
            logger.warning(
                "Bulk sanctions screen failed for vendor=%s: %s",
                vid,
                exc.__class__.__name__,
            )
            await db.rollback()
            skipped.append(
                VendorBulkScreenSkip(id=raw, reason="sanctions provider screening failed")
            )
            continue
        if outcome.card_revocation is not None and outcome.card_revocation.cards:
            card_revocations.append(
                VendorCardRevocationResponse.from_result(outcome.card_revocation)
            )
        # Each result on its own: a recorded hit is kept whatever happens to the
        # rest, and no vendor stays locked while the next one's provider call
        # runs (a hit locks the vendor it was merged into as well).
        await db.commit()
        if outcome.inputs_changed:
            # The result was about its old name or tax id.
            skipped.append(
                VendorBulkScreenSkip(id=raw, reason="vendor changed while it was screened")
            )
            continue
        screened += 1

    return VendorBulkScreenResponse(
        screened=screened, skipped=skipped, card_revocations=card_revocations
    )


@router.post("/bulk/export", responses=refusal_responses({404: "None of the vendors exist."}))
async def bulk_export_vendors(
    body: VendorBulkExportRequest,
    db: AsyncSession = Depends(get_tenant_db),
    user: User = Depends(require_roles(ROLE_ADMIN, ROLE_AP_MANAGER, ROLE_CFO)),
    entity_id: uuid.UUID | None = Depends(get_entity_id),
):
    """Export a hand-picked set of vendors as CSV.

    Deliberately narrow columns — name / code / email / phone / status /
    source / created_at — never `bank_details` or the raw `tax_id`: a bulk
    CSV a manager opens in Excel is exactly the kind of artifact the PII/
    banking-data-out-of-logs-and-exports invariant exists to keep off a
    laptop. Mirrors `api/invoices.py::bulk_export`'s CSV branch, including the
    CSV-formula-injection guard (CWE-1236) on every cell.

    Scoped to the caller's entity selector with the by-id routes' rule (an
    unstamped vendor stays reachable from every entity): an id in another
    entity is dropped exactly as a nonexistent id is, and an all-out-of-scope
    selection is the same 404 as an all-missing one (decisions §509).
    """
    result = await db.execute(_scoped_vendors(entity_id).where(Vendor.id.in_(body.ids)))
    vendors = result.scalars().all()
    if not vendors:
        raise HTTPException(status_code=404, detail="No vendors found")

    fieldnames = ["name", "code", "email", "phone", "status", "source", "created_at"]
    output = io.StringIO()
    writer = csv.DictWriter(output, fieldnames=fieldnames)
    writer.writeheader()
    for v in vendors:
        writer.writerow(
            {
                "name": csv_safe_cell(v.name),
                "code": csv_safe_cell(v.code or ""),
                "email": csv_safe_cell(v.email or ""),
                "phone": csv_safe_cell(v.phone or ""),
                "status": csv_safe_cell(v.status),
                "source": csv_safe_cell(v.source),
                "created_at": v.created_at.isoformat() if v.created_at else "",
            }
        )
    return Response(
        content=output.getvalue(),
        media_type="text/csv",
        headers={"Content-Disposition": 'attachment; filename="vendors-export.csv"'},
    )


@router.get("/counts", response_model=VendorStatusCounts)
async def vendor_status_counts(
    search: str | None = None,
    source: str | None = None,
    held_by: uuid.UUID | None = None,
    db: AsyncSession = Depends(get_tenant_db),
    user: User = Depends(_VENDOR_READ),
    org: Organization = Depends(get_tenant),
    entity_id: uuid.UUID | None = Depends(get_entity_id),
):
    """Status tallies for the vendor filter chips, plus the payment-block tally.

    `held_by` narrows every tally to the vendors holding that person's removal
    (`api/held_by`, decisions §835), so the `/vendors/screening` cards describe
    the same set as its narrowed queue.

    Computed over the WHOLE entity-scoped (and optionally searched) vendor set,
    not the loaded page — so the chip counts, and in particular the red
    "Unverified" attention badge, can't undercount when the list paginates past
    one page. Mirrors GET /api/invoices/counts. Registered before the
    `/{vendor_id}` route so the literal path isn't swallowed by the UUID param.

    Takes the population filters through the SAME `_vendor_list_filters`
    builder as `GET /api/vendors` and `/ids`. It used to restate the three
    `ilike_contains` clauses inline and took no `source` at all, though the
    list accepts one — the columns happened to coincide, so nothing was wrong
    on screen, but a duplicate predicate maintained in two places is exactly
    the drift the shared builder exists to prevent (and `source` would have
    been a live undercount the moment the vendors page gained that control).

    `payments_blocked` is a SECOND tally over the same population, not a slice
    of `by_status`: `POST /{vendor_id}/block` sets `Vendor.payments_blocked`
    and deliberately never touches `screening_status`, so a vendor AP blocked
    while screening-clear belongs to no screening bucket at all. The
    `/vendors/screening` "Payments blocked" KPI used to count it off the
    screening review queue — `screening_status IN ('match','review')` — which
    structurally cannot see such a vendor. A tally has to be computed from a
    query that asks the tally's OWN question (`docs/decisions.md` §48); it
    rides the same aggregate as the status buckets so the two can never be
    filtered differently.
    """
    from app.api.held_by import held_by_entity_scope

    entity_id = held_by_entity_scope(held_by, entity_id)
    only_ids = await _vendor_held_by_ids(held_by, user, org)
    query = _vendor_list_filters(
        apply_entity_scope(
            select(
                Vendor.status,
                # Second grouping dimension so `by_screening_status` is computed
                # from the SAME rows as `by_status` rather than a sibling query
                # that could be filtered differently. Cross-product of two
                # low-cardinality enums — a handful of rows either way.
                Vendor.screening_status,
                func.count(),
                # `count(*) FILTER (WHERE payments_blocked)` — one pass over the
                # same filtered population, so the blocked tally cannot describe
                # a different set from the status buckets beside it.
                func.count().filter(Vendor.payments_blocked.is_(True)),
            ).select_from(Vendor),
            Vendor,
            entity_id,
        ),
        search=search,
        # `status` is the dimension being tallied — applying it would zero every
        # other chip (`invoices.py::invoice_counts` states the same rule). The
        # same reasoning covers `screening_status`, which this endpoint takes no
        # filter for at all.
        status_filter=None,
        source=source,
        only_ids=only_ids,
    ).group_by(Vendor.status, Vendor.screening_status)
    rows = (await db.execute(query)).all()
    by_status: dict[str, int] = {}
    by_screening_status: dict[str, int] = {}
    total = 0
    blocked = 0
    for vendor_status, screening_status, n, n_blocked in rows:
        n = int(n)
        total += n
        blocked += int(n_blocked)
        by_status[str(vendor_status)] = by_status.get(str(vendor_status), 0) + n
        key = str(screening_status or "unscreened")
        by_screening_status[key] = by_screening_status.get(key, 0) + n
    return VendorStatusCounts(
        total=total,
        by_status=by_status,
        payments_blocked=blocked,
        by_screening_status=by_screening_status,
    )


async def _vendor_names(db: AsyncSession, vendor_ids: list[uuid.UUID]) -> dict[uuid.UUID, str]:
    """Vendor names by id, asked once for the whole page rather than per row.

    An empty id list issues no query at all. Callers `.get()` the mapping, so a
    vendor since deleted reads as `None` rather than raising.
    """
    if not vendor_ids:
        return {}
    rows = (await db.execute(select(Vendor.id, Vendor.name).where(Vendor.id.in_(vendor_ids)))).all()
    return {vendor_id: name for vendor_id, name in rows}


async def _change_request_vendor_names(
    db: AsyncSession, requests: list[VendorChangeRequest]
) -> dict[uuid.UUID, str]:
    """Names of every vendor ``requests`` act on or were raised for, in one query."""
    ids = {r.vendor_id for r in requests}
    ids |= {r.raised_for_vendor_id for r in requests if r.raised_for_vendor_id is not None}
    return await _vendor_names(db, list(ids))


def _raised_for_detail(req: VendorChangeRequest) -> dict[str, str | None]:
    """The audit entry naming the vendor a decided request was raised for: not
    ``entity_id`` once a merge has moved it (decisions §889). None = unknown."""
    raised_for = req.raised_for_vendor_id
    return {"raised_for_vendor_id": str(raised_for) if raised_for else None}


async def _change_request_list_filters(
    held_by: uuid.UUID | None, user: User, org: Organization
) -> list:
    """The narrowing predicates the change-request queue and its tally share.

    Status is not one of them: it is the dimension the tally groups by
    (decisions §48). ``held_by`` narrows to the pending changes holding that
    person's removal (``api/held_by``, decisions §827); an empty set matches
    nothing.
    """
    from app.api.held_by import held_by_ids
    from app.services.segregation_holds import KIND_OPEN_VENDOR_CHANGES

    only_ids = await held_by_ids(held_by, KIND_OPEN_VENDOR_CHANGES, user, org)
    if only_ids is None:
        return []
    return [VendorChangeRequest.id.in_(only_ids) if only_ids else false()]


# Registered BEFORE the parametric `/{vendor_id}` route so the literal
# `/change-requests` path isn't swallowed by `vendor_id` (which would 422 on
# the non-UUID segment). FastAPI matches routes in declaration order. The
# `/counts` sub-path is declared before the bare list for the same reason.
@router.get("/change-requests/counts")
async def change_request_counts(
    held_by: uuid.UUID | None = None,
    db: AsyncSession = Depends(get_tenant_db),
    org: Organization = Depends(get_tenant),
    # EXACTLY the queue list's gate (decisions §48). It admitted ROLE_CFO while
    # `list_change_requests` does not, so a CFO could read how many bank
    # redirects were staged for review without being able to see — or act on —
    # any of them. That is the wrong direction of the §48 mismatch: not a chip
    # that cannot explain its rows, but the size of a fraud-review queue
    # readable by a role deliberately kept out of it. The nav entry and the
    # page already exclude CFO, so nothing on screen depended on the wider gate.
    user: User = Depends(require_roles(ROLE_ADMIN, ROLE_AP_MANAGER)),
):
    """Status tallies for the vendor change-request (dual-control) queue.

    Computed over the WHOLE set, not the loaded page — the same reason
    `GET /api/vendors/counts` exists: a nav badge driven off a page of results
    silently undercounts once the queue paginates. `pending` is the number a
    reviewer holding `vendor.bank_change.approve` is being asked to act on;
    a staged bank redirect that nobody notices is the failure mode the whole
    dual-control gate exists to prevent.

    PII-free — counts only, never a proposed value. ``held_by`` counts the
    same narrowed set the list shows (decisions §827).
    """
    query = select(VendorChangeRequest.status, func.count()).select_from(VendorChangeRequest)
    query = query.where(*await _change_request_list_filters(held_by, user, org))
    rows = (await db.execute(query.group_by(VendorChangeRequest.status))).all()
    by_status = {str(status): int(n) for status, n in rows}
    return {
        "total": sum(by_status.values()),
        "pending": by_status.get("pending", 0),
        "by_status": by_status,
    }


@router.get("/change-requests")
async def list_change_requests(
    pagination: PaginationParams = Depends(pagination_params),
    status_filter: str | None = Query("pending", alias="status"),
    held_by: uuid.UUID | None = None,
    db: AsyncSession = Depends(get_tenant_db),
    org: Organization = Depends(get_tenant),
    # Deliberately NOT `require_permission(PERM_VENDOR_BANK_CHANGE_APPROVE)`:
    # this is the READ side of the queue, not the approve action itself, and
    # the established precedent across the app (payments.py's `/queue`,
    # `/runs`, etc.) is that supporting reads stay on `require_roles` while
    # only the specific splittable action moves to `require_permission` — see
    # docs/authentication.md § Granular permissions ("Frontend" + the
    # migrated-endpoints list). The page's own top-of-file comment documents
    # this same "two different gates, honestly reflected" split for READ vs.
    # APPROVE, and its frontend guard (`auth.isManager`) is role-based to match.
    user: User = Depends(require_roles(ROLE_ADMIN, ROLE_AP_MANAGER)),
):
    """Change-request queue across all vendors. Defaults to the pending
    queue; pass `?status=approved|rejected|all` to widen. List view masks
    the proposed value (last-4 only) — the full value is on the detail.
    ``held_by`` narrows to the pending changes holding that person's removal
    (``api/held_by``, decisions §827); an empty set matches nothing."""
    query = select(VendorChangeRequest).where(
        *await _change_request_list_filters(held_by, user, org)
    )
    if status_filter and status_filter != "all":
        query = query.where(VendorChangeRequest.status == status_filter)

    total = (await db.execute(select(func.count()).select_from(query.subquery()))).scalar() or 0
    query = (
        query.order_by(VendorChangeRequest.created_at.desc(), VendorChangeRequest.id.desc())
        .offset(pagination.offset)
        .limit(pagination.limit)
    )
    rows = (await db.execute(query)).scalars().all()

    # One batched name lookup for the page, not one per staged request.
    names = await _change_request_vendor_names(db, rows)
    may_approve = holds_any_permission(user, {PERM_VENDOR_BANK_CHANGE_APPROVE})
    items = [
        {
            **VendorChangeRequestResponse.from_db(r, names=names, reveal=False).model_dump(
                mode="json"
            ),
            # What `POST /change-requests/{id}/approve` would answer the CALLER:
            # its permission, then `change_request_approve_refusal` — the gate
            # the endpoint raises from (issue #575).
            "approve_refusal": _change_request_approve_verdict(r, user, may_approve),
        }
        for r in rows
    ]
    return paginated(items, total, pagination)


def _change_request_approve_verdict(req, user: User, may_approve: bool) -> dict | None:
    from app.api.refusals import role_not_permitted

    if not may_approve:
        return role_not_permitted()
    refusal = change_request_approve_refusal(req, user.id)
    return refusal.verdict() if refusal is not None else None


# ---------- Supplier-portal logins, every vendor ----------
#
# Declared before the parametric `/{vendor_id}` routes, as `/change-requests`
# and `/screening/review-queue` are, so "portal-users" is never read as an id.


@router.get("/portal-users")
async def list_all_portal_users(
    pagination: PaginationParams = Depends(pagination_params),
    held_by: uuid.UUID | None = None,
    active: bool | None = None,
    db: AsyncSession = Depends(get_tenant_db),
    org: Organization = Depends(get_tenant),
    # The per-vendor list's gate (`GET /{vendor_id}/portal-users`): this is the
    # same rows across every vendor, not a wider read.
    user: User = Depends(require_roles(ROLE_ADMIN, ROLE_AP_MANAGER, ROLE_CFO)),
    entity_id: uuid.UUID | None = Depends(get_entity_id),
):
    """Every supplier-portal login in the workspace, newest first, each with
    its vendor's name. ``active`` narrows to working (``true``) or deactivated
    (``false``) logins. ``held_by`` narrows to the working logins that person
    provisioned, the ones holding their delete or erasure (``api/held_by``,
    decisions §847): ``user.manage`` only, every entity, and an empty set
    matches nothing."""
    from app.services.segregation_holds import KIND_OPEN_PORTAL_LOGINS

    only_ids = await held_by_ids(held_by, KIND_OPEN_PORTAL_LOGINS, user, org)
    entity_id = held_by_entity_scope(held_by, entity_id)
    query = apply_entity_scope(
        select(VendorUser, Vendor.name).join(Vendor, Vendor.id == VendorUser.vendor_id),
        Vendor,
        entity_id,
        include_shared=True,
    )
    if only_ids is not None:
        query = query.where(VendorUser.id.in_(only_ids))
    if active is not None:
        query = query.where(VendorUser.is_active.is_(active))

    total = (await db.execute(select(func.count()).select_from(query.subquery()))).scalar() or 0
    rows = (
        await db.execute(
            query.order_by(VendorUser.created_at.desc(), VendorUser.id.desc())
            .offset(pagination.offset)
            .limit(pagination.limit)
        )
    ).all()
    items = [
        {**_vendor_user_response(vu).model_dump(mode="json"), "vendor_name": name}
        for vu, name in rows
    ]
    return paginated(items, total, pagination)


# ---------- Sanctions / risk screening ----------
#
# The literal `/screening/review-queue` route is declared BEFORE the parametric
# `/{vendor_id}` routes so "screening" isn't captured as a `vendor_id`. (The
# `{vendor_id}` converter is `uuid.UUID`, so "screening" would 422 rather than
# mismatch anyway — but declaration order makes the intent explicit and safe.)


@router.get("/screening/review-queue", response_model=ScreeningReviewQueueResponse)
async def screening_review_queue(
    pagination: PaginationParams = Depends(pagination_params),
    search: str | None = None,
    held_by: uuid.UUID | None = None,
    db: AsyncSession = Depends(get_tenant_db),
    user: User = Depends(require_roles(ROLE_ADMIN, ROLE_AP_MANAGER, ROLE_AP_CLERK, ROLE_CFO)),
    org: Organization = Depends(get_tenant),
    entity_id: uuid.UUID | None = Depends(get_entity_id),
):
    """Vendors needing screening attention — `match` or `review` status —
    newest screen first. Each row carries the matched-list NAME + provider
    from its most recent `sanctions_checks` row (never raw match details).

    `held_by` narrows to the flagged vendors whose review or payment block
    holds that person's removal (`api/held_by`, decisions §835): `user.manage`
    only, every entity, and an empty set matches nothing. Every such vendor is
    in this queue: the pass that counts them reads the same two statuses
    (`sanctions_adjudication.ADJUDICABLE_SCREENING_STATUSES`).

    Paginated on the canonical `page` / `page_size` envelope. It returned a
    bare unbounded list, which cost one extra `sanctions_checks` query PER
    flagged vendor with no ceiling, and made the page's own headline counts a
    filter over whatever happened to be loaded. Those counts now come from
    `GET /api/vendors/counts` (`by_screening_status`), which asks the whole-set
    question directly.

    `.id` is appended as the final tie-break: `last_screened_at` is not unique
    (a bulk re-screen stamps a whole batch within the same transaction, and it
    is NULL for a never-screened vendor), so without it Postgres may order
    equal-keyed rows differently between the `offset=0` and `offset=N` queries
    and a vendor can be duplicated onto two pages or skipped entirely. Same
    rule as `GET /vendors`.
    """
    from app.api.held_by import held_by_entity_scope

    entity_id = held_by_entity_scope(held_by, entity_id)
    only_ids = await _vendor_held_by_ids(held_by, user, org)
    query = apply_entity_scope(
        select(Vendor).where(Vendor.screening_status.in_(("match", "review"))),
        Vendor,
        entity_id,
    )
    if only_ids is not None:
        query = query.where(Vendor.id.in_(only_ids))
    if search:
        # Server-side, because the page paginates now: a client-side filter over
        # the LOADED rows silently hides every match on a later page and tells
        # the reviewer nothing was found (`frontend/CLAUDE.md` § Search).
        # Matched-list uses EXISTS over the vendor's screening trail rather than
        # only its latest row — a superset, and the honest one: "which vendors
        # have ever hit OFAC" is the question a reviewer typing a list name is
        # asking. Raw provider match details are never searched (they are the
        # PII this surface exists to keep out).
        query = query.where(
            ilike_contains(Vendor.name, search)
            | select(SanctionsCheck.id)
            .where(
                may_have_screened(Vendor.id),
                ilike_contains(SanctionsCheck.matched_list, search),
            )
            .exists()
        )
    total = int(
        (await db.execute(select(func.count()).select_from(query.subquery()))).scalar() or 0
    )
    query = (
        query.order_by(Vendor.last_screened_at.desc().nulls_last(), Vendor.id.asc())
        .offset(pagination.offset)
        .limit(pagination.limit)
    )
    vendors = (await db.execute(query)).scalars().all()

    # Per page, not per row: the stored screen each row shows (the newest
    # non-`pre_payment` `sanctions_checks` row, `DISTINCT ON (vendor_id)` with
    # an `id DESC` tie-break, exactly the row an adjudication stamps), every
    # active adjudication, and the latest applied bank change, in one query
    # each (`sanctions_adjudication.load_contexts`).
    contexts = await sanctions_adjudication.load_contexts(db, vendors)

    may_adjudicate = holds_any_permission(user, {PERM_VENDOR_SANCTIONS_ADJUDICATE})
    items: list[ScreeningReviewItem] = []
    for v in vendors:
        ctx = contexts[v.id]
        latest = ctx.latest
        categories = categories_from_raw_response(latest.raw_response) if latest else ()
        (
            adjudication,
            active_adjudications,
            adjudicate_verdict,
            revoke_verdict,
        ) = await _adjudication_verdicts(db, v, user, may_adjudicate, ctx)
        items.append(
            ScreeningReviewItem(
                vendor_id=str(v.id),
                vendor_name=v.name,
                screening_status=v.screening_status,
                last_screened_at=v.last_screened_at.isoformat() if v.last_screened_at else None,
                payments_blocked=bool(v.payments_blocked),
                risk_level=getattr(v, "risk_level", "unknown") or "unknown",
                risk_score=(
                    str(v.risk_score) if getattr(v, "risk_score", None) is not None else None
                ),
                latest_matched_list=latest.matched_list if latest else None,
                latest_provider=latest.provider if latest else None,
                latest_check_id=str(latest.id) if latest else None,
                latest_categories=list(categories),
                adverse_media=has_adverse_media(categories),
                adjudication=adjudication,
                active_adjudications=active_adjudications,
                adjudicate_refusal=adjudicate_verdict,
                revoke_adjudication_refusal=revoke_verdict,
            )
        )
    return ScreeningReviewQueueResponse(
        items=items, total=total, page=pagination.page, page_size=pagination.page_size
    )


@router.get(
    "/{vendor_id}",
    response_model=VendorResponse,
    responses=refusal_responses({404: "No such vendor."}),
)
async def get_vendor(
    vendor_id: uuid.UUID,
    db: AsyncSession = Depends(get_tenant_db),
    user: User = Depends(_VENDOR_READ),
    entity_id: uuid.UUID | None = Depends(get_entity_id),
):
    await ensure_in_entity_scope(
        db, Vendor, vendor_id, entity_id, detail="Vendor not found", include_shared=True
    )
    result = await db.execute(select(Vendor).where(Vendor.id == vendor_id))
    vendor = result.scalar_one_or_none()
    if not vendor:
        raise HTTPException(status_code=404, detail="Vendor not found")

    # SOX access-control auditing: record who VIEWED a vendor's regulated
    # fields. Log the field-NAMES surfaced, never the values (PII-out-of-logs).
    viewed_fields = [
        name
        for name, present in (("tax_id", vendor.tax_id), ("bank_details", vendor.bank_details))
        if present
    ]
    await log_access(
        db,
        user=user,
        organization_id=vendor.organization_id,
        entity_type="vendor",
        entity_id=vendor.id,
        fields=viewed_fields or None,
    )
    pending_email = await _pending_email_change(db, vendor.id)
    await db.commit()

    resp = VendorResponse.from_db(vendor)
    resp.set_pending_email_change(pending_email)
    return resp


@router.post("", response_model=VendorResponse, status_code=status.HTTP_201_CREATED)
async def create_vendor(
    body: VendorCreate,
    db: AsyncSession = Depends(get_tenant_db),
    org: Organization = Depends(get_tenant),
    # vendor.manage defaults to admin/ap_manager (unchanged) — splittable so an
    # org can grant master-data management without payment authority.
    user: User = Depends(require_permission(PERM_VENDOR_MANAGE)),
    org_id: uuid.UUID = Depends(get_org_id),
    entity_id: uuid.UUID = Depends(get_write_entity_id),
):
    # Bank details on a brand-new vendor are dual-controlled exactly like an
    # update — creating a payable vendor with attacker-controlled bank details
    # was the single-person-action BEC bypass this closes (fake-new-payee is
    # the more common real-world pattern than a bank-redirect on an existing
    # vendor, which was already gated). Strip it off the initial insert; the
    # vendor row lands with NO bank details until a SECOND user approves the
    # staged VendorChangeRequest via the same flow as an existing-vendor
    # bank-details PATCH.
    payload = body.model_dump()
    incoming_bank_details = payload.pop("bank_details", None)
    # A new vendor has no TIN on file, so a masked `tax_id` can echo nothing:
    # it is the coded 422, never stored and never silently dropped (§655).
    resolve_masked_tax_id(None, payload.get("tax_id"))

    vendor = Vendor(
        **payload,
        organization_id=org_id,
        entity_id=entity_id,
        status="active",
        source="manual",
        verified_by=user.full_name,
        verified_at=datetime.now(UTC),
        # Segregation: the onboarder may not adjudicate this vendor's sanctions
        # screen (decisions §477).
        onboarded_by_user_id=user.id,
    )
    db.add(vendor)
    await db.flush()
    await db.refresh(vendor)

    # Append-only audit row for the create (invariant #3 — vendor mutations
    # write an audit trail). PII guard: record whether tax_id / bank_details
    # were SUBMITTED, never their raw values — `has_bank_details` reflects the
    # request, not the row (which has none yet pending approval).
    await dispatch_audit(
        db,
        correlation_id=uuid.uuid4(),
        organization_id=org_id,
        actor_id=user.id,
        action="vendor.created",
        entity_type="vendor",
        entity_id=vendor.id,
        details={
            "name": vendor.name,
            "code": vendor.code,
            "has_tax_id": bool(vendor.tax_id),
            "has_bank_details": bool(incoming_bank_details),
        },
    )

    if incoming_bank_details:
        await _stage_ap_bank_change(
            db, vendor=vendor, incoming=incoming_bank_details, user=user, org_id=org_id
        )

    # Initial sanctions / PEP screen. Best-effort: a provider failure must
    # never roll back or 500 the vendor write, so the screen runs inside a
    # SAVEPOINT and its failure is swallowed (the vendor row survives).
    await _screen_best_effort(
        db, vendor=vendor, org=org, org_id=org_id, check_type="initial", actor_id=user.id
    )

    # Build the response AFTER screening so it reflects screening_status /
    # payments_blocked set by the screen.
    return VendorResponse.from_db(vendor)


@router.patch(
    "/{vendor_id}",
    response_model=VendorResponse,
    responses=refusal_responses(
        {
            404: "No such vendor.",
            409: "The status move is not allowed, or a change is already pending approval.",
        }
    ),
)
async def update_vendor(
    vendor_id: uuid.UUID,
    body: VendorUpdate,
    db: AsyncSession = Depends(get_tenant_db),
    org: Organization = Depends(get_tenant),
    user: User = Depends(require_permission(PERM_VENDOR_MANAGE)),
    org_id: uuid.UUID = Depends(get_org_id),
    entity_id: uuid.UUID | None = Depends(get_entity_id),
):
    await ensure_in_entity_scope(
        db, Vendor, vendor_id, entity_id, detail="Vendor not found", include_shared=True
    )
    # Locked, as `/verify` and `/reject` lock: the status gate below must read
    # the committed row, or a merge committing between this read and the write
    # (`services/vendor_merge` locks the same rows) would leave a merged vendor
    # reopened as `unverified`.
    # With the vendors it was merged into: the re-screen below may have to hold
    # them, and taking them after this row could deadlock (decisions §988).
    vendor = await lock_vendor_for_edit(db, vendor_id)
    if not vendor:
        raise HTTPException(status_code=404, detail="Vendor not found")

    payload = body.model_dump(exclude_unset=True)

    # The exact mask of the TIN on file is the form echoing what it was given —
    # no write; any other `***` value is the coded 422 `tax_id_masked`, refused
    # before anything else in the edit lands (decisions §655).
    if "tax_id" in payload:
        is_echo, _ = resolve_masked_tax_id(vendor.tax_id, payload["tax_id"])
        if is_echo:
            payload.pop("tax_id")

    # A status move is refused here, before anything else in the edit lands
    # (`patch_status_refusal`); an echo of the current status is dropped, so
    # it neither moves nor re-triggers the card leg below.
    if "status" in payload:
        refusal = patch_status_refusal(vendor, payload["status"])
        if refusal is not None:
            raise refusal.http()
        if payload["status"] == vendor.status:
            payload.pop("status")

    # Snapshot the pre-mutation state for the SOX change diff (taken BEFORE we
    # mutate the row). `bank_details` / `tax_id` are masked into the diff, so we
    # only need the raw before-values transiently in-process here.
    before_scalars = {f: getattr(vendor, f) for f in _AUDITABLE_SCALAR_FIELDS}
    before_tax_last4 = _last4(vendor.tax_id)

    # The contact email is dual-controlled like bank details: it receives the
    # card-reveal link. Staged first, so a refusal (bad shape, a different
    # change already pending) lands before anything else in the edit does.
    pending_email = None
    if "email" in payload:
        pending_email = await _stage_ap_email_change(
            db, vendor=vendor, raw_email=payload.pop("email"), user=user, org=org
        )

    # Bank-details edits are DUAL-CONTROL: stage a pending change request rather
    # than applying inline (the BEC / bank-redirect gate — see _stage_ap_bank_change).
    # A second approver must sign off via /change-requests/{id}/approve. The
    # canonical path is POST /{vendor_id}/bank-change; staging here too means a
    # stray PATCH carrying bank_details can neither silently apply nor silently
    # drop it. Other (non-bank) fields in the same PATCH still apply normally.
    if "bank_details" in payload:
        incoming = payload.pop("bank_details")
        await _stage_ap_bank_change(db, vendor=vendor, incoming=incoming, user=user, org_id=org_id)

    # Re-screen only when an identity-relevant field actually changed — a
    # name / tax_id / beneficial-owner edit can flip a vendor onto (or off of) a
    # sanctions list. Cosmetic edits (phone, terms) don't, and a bank change is
    # only STAGED here (not applied), so it doesn't re-screen the live vendor.
    identity_changed = bool((_IDENTITY_FIELDS - {"bank_details"}) & payload.keys())

    # Through the shared writer, so a changed TIN voids the old IRS-match stamp
    # instead of leaving the 1099 dashboard reporting it verified.
    if "tax_id" in payload:
        rekey_tax_id(vendor, payload["tax_id"])
    for field, value in payload.items():
        if field != "tax_id":
            setattr(vendor, field, value)

    await db.flush()
    await db.refresh(vendor)

    # Append-only audit row with a field-level before/after diff (invariant #3).
    # PII guard: scalar fields go verbatim, but tax_id and bank_details record
    # masked last-4s only — the raw account number / tax id never enter the
    # audit trail. This is the row that catches an insider/BEC bank-redirect.
    after_scalars = {f: getattr(vendor, f) for f in _AUDITABLE_SCALAR_FIELDS}
    changes = build_field_diff(before_scalars, after_scalars, list(_AUDITABLE_SCALAR_FIELDS))
    if "tax_id" in payload:
        after_tax_last4 = _last4(vendor.tax_id)
        if after_tax_last4 != before_tax_last4:
            changes["tax_id"] = {"old_last4": before_tax_last4, "new_last4": after_tax_last4}

    await dispatch_audit(
        db,
        correlation_id=uuid.uuid4(),
        organization_id=org_id,
        actor_id=user.id,
        action="vendor.updated",
        entity_type="vendor",
        entity_id=vendor.id,
        details={"changes": changes},
    )

    # A status write that leaves the vendor un-payable must also reach the
    # cards already minted for it — the run / `/cards/generate` gates only stop
    # the next one (`services/vendor_card_revocation`).
    card_revocation = None
    if "status" in payload:
        card_revocation = await revoke_vendor_cards(
            db,
            vendor=vendor,
            organization_id=org_id,
            org_settings=org.settings,
            actor_id=user.id,
            trigger="vendor.status_changed",
        )

    if identity_changed:
        await _screen_best_effort(
            db, vendor=vendor, org=org, org_id=org_id, check_type="initial", actor_id=user.id
        )

    resp = VendorResponse.from_db(vendor)
    resp.card_revocation = VendorCardRevocationResponse.from_optional(card_revocation)
    if pending_email is None:
        pending_email = await _pending_email_change(db, vendor.id)
    resp.set_pending_email_change(pending_email)
    return resp


@router.post(
    "/{vendor_id}/bank-change",
    response_model=VendorChangeRequestResponse,
    status_code=status.HTTP_202_ACCEPTED,
    responses=refusal_responses(
        {404: "No such vendor.", 409: "A bank-details change is already pending approval."}
    ),
)
async def request_bank_change(
    vendor_id: uuid.UUID,
    body: VendorBankChangeRequest,
    db: AsyncSession = Depends(get_tenant_db),
    org: Organization = Depends(get_tenant),
    user: User = Depends(require_permission(PERM_VENDOR_MANAGE)),
    org_id: uuid.UUID = Depends(get_org_id),
    entity_id: uuid.UUID | None = Depends(get_entity_id),
):
    """Propose a vendor bank-details change (AP-initiated, dual-control).

    The canonical AP path for changing where a vendor is paid. It does NOT apply
    the change — it stages a pending VendorChangeRequest that a second user with
    `vendor.bank_change.approve` must approve (and who can't be the proposer).
    Returns the staged request (202). See docs/authentication.md § SoD.
    """
    await ensure_in_entity_scope(
        db, Vendor, vendor_id, entity_id, detail="Vendor not found", include_shared=True
    )
    vendor = (await db.execute(select(Vendor).where(Vendor.id == vendor_id))).scalar_one_or_none()
    if not vendor:
        raise HTTPException(status_code=404, detail="Vendor not found")

    req = await _stage_ap_bank_change(
        db, vendor=vendor, incoming=body.bank_details, user=user, org_id=org_id
    )
    await db.commit()
    await db.refresh(req)
    # Masked: the proposer just typed the numbers and gets back only last-4s.
    # The full value is the approver's, on the review path (decisions §701).
    names = await _change_request_vendor_names(db, [req])
    return VendorChangeRequestResponse.from_db(req, names=names, reveal=False)


@router.delete(
    "/{vendor_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    responses=refusal_responses(
        {404: "No such vendor.", 409: "The vendor has retained history and cannot be deleted."}
    ),
)
async def delete_vendor(
    vendor_id: uuid.UUID,
    db: AsyncSession = Depends(get_tenant_db),
    # Deleting the master record is the same duty as creating/editing it
    # (`PERM_VENDOR_MANAGE`); the role set was already exactly admin/ap_manager.
    user: User = Depends(require_permission(PERM_VENDOR_MANAGE)),
    org_id: uuid.UUID = Depends(get_org_id),
    entity_id: uuid.UUID | None = Depends(get_entity_id),
):
    await ensure_in_entity_scope(
        db, Vendor, vendor_id, entity_id, detail="Vendor not found", include_shared=True
    )
    result = await db.execute(select(Vendor).where(Vendor.id == vendor_id))
    vendor = result.scalar_one_or_none()
    if not vendor:
        raise HTTPException(status_code=404, detail="Vendor not found")

    # Capture the PII-free identifiers before the row is gone — the audit row
    # below records name/code only, never tax_id / bank_details.
    vendor_name, vendor_code = vendor.name, vendor.code

    # A vendor is only hard-deletable when it carries no retained business or
    # compliance history. Destroying a transacted vendor must NOT be allowed:
    # it would erase records SOX retention requires and orphan downstream rows.
    # Such vendors are DEACTIVATED (PATCH status = "inactive"), not deleted, so
    # their history (and SOX audit trail) survives.
    #
    # We enforce this with an EXPLICIT pre-check rather than by relying on the
    # database FK, because the two failure modes are inconsistent and one is
    # silent:
    #   * Tables WITHOUT a `Vendor.<rel>` ORM relationship (sanctions_checks,
    #     priors, embeddings, credit_memos, contracts, POs, virtual_cards,
    #     discounts) raise a raw IntegrityError on delete — the 500 the worker
    #     hit, since every API-created vendor has a create-time screening row.
    #   * Tables WITH a relationship — `Vendor.invoices` (no cascade) — are
    #     worse: SQLAlchemy SILENTLY issues `UPDATE invoices SET vendor_id=NULL`
    #     and the delete "succeeds", orphaning the invoice. An FK/savepoint
    #     guard would never even see it.
    # Counting the retained business tables up front catches both deterministically.
    blocking: list[str] = []
    for model, label in (
        (Invoice, "invoices"),
        (CreditMemo, "credit memos"),
        (Contract, "contracts"),
        (PurchaseOrder, "purchase orders"),
        (VirtualCard, "virtual cards"),
        (DiscountOffer, "discount offers"),
    ):
        count = (
            await db.execute(
                select(func.count()).select_from(model).where(model.vendor_id == vendor_id)
            )
        ).scalar() or 0
        if count:
            blocking.append(f"{count} {label}")
    if blocking:
        raise HTTPException(
            status_code=409,
            detail=(
                f"Vendor has retained history ({', '.join(blocking)}) and cannot be "
                "deleted. Deactivate it instead (set status to 'inactive')."
            ),
        )

    # No business history — clean up the vendor-OWNED derived rows that carry no
    # independent retention value for a never-transacted vendor (its screening
    # trail, extraction priors, embeddings; change-requests + portal users
    # already cascade), then delete the vendor.
    await db.execute(
        sa_delete(SanctionsAdjudication).where(SanctionsAdjudication.vendor_id == vendor_id)
    )
    # Not a merged vendor's checks: those go back to the vendor they screened.
    await return_moved_checks(db, vendor_id)
    await db.execute(sa_delete(SanctionsCheck).where(SanctionsCheck.vendor_id == vendor_id))
    await db.execute(
        sa_delete(VendorExtractionPrior).where(VendorExtractionPrior.vendor_id == vendor_id)
    )
    await db.execute(sa_delete(InvoiceEmbedding).where(InvoiceEmbedding.vendor_id == vendor_id))
    await db.delete(vendor)
    await db.flush()

    # Delete succeeded — write the append-only audit row (invariant #3).
    # `audit_log.entity_id` is a bare UUID (no FK), so the row outlives the
    # vendor it references.
    await dispatch_audit(
        db,
        correlation_id=uuid.uuid4(),
        organization_id=org_id,
        actor_id=user.id,
        action="vendor.deleted",
        entity_type="vendor",
        entity_id=vendor_id,
        details={"name": vendor_name, "code": vendor_code},
    )
    await db.commit()


@router.post(
    "/{vendor_id}/screen",
    response_model=VendorResponse,
    responses=refusal_responses(
        {
            404: "No such vendor.",
            409: "`vendor_screen_merged`: the vendor was merged into another, which "
            "`params` names; screen that one.",
        }
    ),
)
async def screen_vendor(
    vendor_id: uuid.UUID,
    db: AsyncSession = Depends(get_tenant_db),
    org: Organization = Depends(get_tenant),
    # A manual re-screen is part of the vendor-verification workflow (role set
    # was already exactly admin/ap_manager, matching `PERM_VENDOR_MANAGE`'s
    # default) — the standing sanctions-review-queue READ above
    # (`GET /screening/review-queue`) stays on `require_roles` since it's read
    # by all four roles, broader than `vendor.manage`.
    user: User = Depends(require_permission(PERM_VENDOR_MANAGE)),
    org_id: uuid.UUID = Depends(get_org_id),
    entity_id: uuid.UUID | None = Depends(get_entity_id),
):
    """Manually re-screen one vendor against the configured sanctions provider.

    Unlike the create/update screen, a manual re-screen is foreground: a
    provider failure surfaces as a 502 so the operator knows the screen did
    not run (rather than silently appearing 'clear').

    A vendor merged into another is refused (409 `vendor_screen_merged`): its
    invoices are the other vendor's, so that is the one to screen. A merge that
    commits while the provider is being called does not lose the result: a hit
    then blocks the vendor it was merged into (decisions §988)."""
    await ensure_in_entity_scope(
        db, Vendor, vendor_id, entity_id, detail="Vendor not found", include_shared=True
    )
    result = await db.execute(select(Vendor).where(Vendor.id == vendor_id))
    vendor = result.scalar_one_or_none()
    if not vendor:
        raise HTTPException(status_code=404, detail="Vendor not found")
    refusal = await manual_screen_refusal(db, vendor)
    if refusal is not None:
        raise refusal.http()

    try:
        outcome = await screen_vendor_record(
            db,
            vendor=vendor,
            organization_id=org_id,
            org_settings=org.settings,
            check_type="manual",
            actor_id=user.id,
        )
    except ScreenNotRecordedError:
        raise
    except Exception as exc:  # noqa: BLE001
        # Log the exception type, never the message/traceback. A sanctions
        # adapter's error string could embed a vendor identifier; interpolating
        # `exc` (or exc_info=True) would push that into the log sink (invariant #7).
        logger.warning(
            "Manual sanctions screen failed for vendor=%s: %s",
            vendor.id,
            exc.__class__.__name__,
        )
        raise HTTPException(status_code=502, detail="Sanctions provider screening failed") from exc

    await db.commit()
    await db.refresh(vendor)
    resp = VendorResponse.from_db(vendor)
    resp.card_revocation = VendorCardRevocationResponse.from_optional(outcome.card_revocation)
    return resp


@router.get(
    "/{vendor_id}/screening-history",
    response_model=list[SanctionsCheckResponse],
    responses=refusal_responses({404: "No such vendor."}),
)
async def vendor_screening_history(
    vendor_id: uuid.UUID,
    db: AsyncSession = Depends(get_tenant_db),
    user: User = Depends(require_roles(ROLE_ADMIN, ROLE_AP_MANAGER, ROLE_AP_CLERK, ROLE_CFO)),
    org_id: uuid.UUID = Depends(get_org_id),
    entity_id: uuid.UUID | None = Depends(get_entity_id),
):
    """The append-only screening trail for one vendor, newest first (cap 100).
    Checks a merge moved are included on both vendors, each saying whose
    screening it is (`screened`, decisions §946)."""
    await ensure_in_entity_scope(
        db, Vendor, vendor_id, entity_id, detail="Vendor not found", include_shared=True
    )
    await _get_vendor_or_404(db, vendor_id)

    rows = (
        (
            await db.execute(
                select(SanctionsCheck)
                .where(on_or_screened(vendor_id))
                .order_by(SanctionsCheck.checked_at.desc())
                .limit(100)
            )
        )
        .scalars()
        .all()
    )

    labels = await screened_labels(db, vendor_id, rows)

    # SOX access auditing: record who VIEWED the screening trail (field-name
    # only, never the underlying match details).
    await log_access(
        db,
        user=user,
        organization_id=org_id,
        entity_type="vendor",
        entity_id=vendor_id,
        fields=["sanctions_checks"],
    )
    await db.commit()

    return [SanctionsCheckResponse.from_db(c, labels[c.id]) for c in rows]


@router.post(
    "/{vendor_id}/block",
    response_model=VendorResponse,
    responses=refusal_responses({404: "No such vendor."}),
)
async def block_vendor_payments(
    vendor_id: uuid.UUID,
    body: VendorBlockRequest | None = None,
    db: AsyncSession = Depends(get_tenant_db),
    org: Organization = Depends(get_tenant),
    user: User = Depends(require_permission(PERM_VENDOR_BLOCK)),
    org_id: uuid.UUID = Depends(get_org_id),
    entity_id: uuid.UUID | None = Depends(get_entity_id),
):
    """Manually block all payments to a vendor. The block is sticky —
    `check_payment_compliance` refuses every payment until an unblock."""
    await ensure_in_entity_scope(
        db, Vendor, vendor_id, entity_id, detail="Vendor not found", include_shared=True
    )
    vendor = await _get_vendor_or_404(db, vendor_id)
    reason = (body.reason if body else None) or "manually blocked by AP"

    vendor.payments_blocked = True
    vendor.payments_blocked_reason = reason
    vendor.payments_blocked_at = datetime.now(UTC)
    await db.flush()

    await dispatch_audit(
        db,
        correlation_id=uuid.uuid4(),
        organization_id=org_id,
        actor_id=user.id,
        action="vendor.payment_blocked",
        entity_type="vendor",
        entity_id=vendor.id,
        details={"reason": reason},
    )
    # The block refuses every future payment; a card already minted is a
    # payment the block cannot otherwise reach.
    card_revocation = await revoke_vendor_cards(
        db,
        vendor=vendor,
        organization_id=org_id,
        org_settings=org.settings,
        actor_id=user.id,
        trigger="vendor.payment_blocked",
    )
    await db.commit()
    await db.refresh(vendor)
    resp = VendorResponse.from_db(vendor)
    resp.card_revocation = VendorCardRevocationResponse.from_optional(card_revocation)
    return resp


@router.post(
    "/{vendor_id}/unblock",
    response_model=VendorResponse,
    responses=refusal_responses(
        {
            404: "No such vendor.",
            409: "`vendor_unblock_merged_screen`: a vendor merged into this one, which "
            "`params` names, has a sanctions hit nobody has decided.",
        }
    ),
)
async def unblock_vendor_payments(
    vendor_id: uuid.UUID,
    body: VendorBlockRequest | None = None,
    db: AsyncSession = Depends(get_tenant_db),
    user: User = Depends(require_permission(PERM_VENDOR_BLOCK)),
    org_id: uuid.UUID = Depends(get_org_id),
    entity_id: uuid.UUID | None = Depends(get_entity_id),
):
    """Lift a payment block. Clears the block flag, reason, and timestamp.

    Refused while a vendor merged into this one has an undecided sanctions hit
    (decisions §988): this block is all that holds its invoices."""
    # Locked: a hit being recorded on a merged vendor sets this block under the
    # same lock, so it is either read below or lands after this commits.
    vendor = await _lock_vendor(db, vendor_id, entity_id)
    # Two people clear a sanctions match: whoever adjudicated it may not also
    # lift the block it set (decisions §477; admin holds both permissions).
    refusal = await sanctions_adjudication.unblock_refusal(db, vendor, user.id)
    if refusal is None:
        refusal = await undecided_merged_screen_refusal(db, vendor)
    if refusal is not None:
        raise refusal.http()
    reason = (body.reason if body else None) or "manually unblocked by AP"

    vendor.payments_blocked = False
    vendor.payments_blocked_reason = None
    vendor.payments_blocked_at = None
    await db.flush()

    await dispatch_audit(
        db,
        correlation_id=uuid.uuid4(),
        organization_id=org_id,
        actor_id=user.id,
        action="vendor.payment_unblocked",
        entity_type="vendor",
        entity_id=vendor.id,
        details={"reason": reason},
    )
    await db.commit()
    await db.refresh(vendor)
    return VendorResponse.from_db(vendor)


async def _adjudication_verdicts(
    db: AsyncSession,
    vendor: Vendor,
    user: User,
    may_adjudicate: bool,
    ctx: sanctions_adjudication.AdjudicationContext,
) -> tuple[
    SanctionsAdjudicationResponse | None,
    list[SanctionsAdjudicationResponse],
    dict | None,
    dict | None,
]:
    """The review queue's adjudication state (the one covering the stored
    screen, and every active one) and its two action verdicts, from the gates
    the adjudicate / revoke endpoints raise (issue #575), over the page-wide
    context `screening_review_queue` loads once."""
    adjudication = SanctionsAdjudicationResponse.from_db(ctx.pointer) if ctx.pointer else None
    all_active = [SanctionsAdjudicationResponse.from_db(a) for a in ctx.active]
    if not may_adjudicate:
        return adjudication, all_active, role_not_permitted(), role_not_permitted()
    adjudicate = await sanctions_adjudication.adjudicate_refusal(db, vendor, user.id, ctx=ctx)
    revoke = await sanctions_adjudication.revoke_refusal(db, vendor, ctx=ctx)
    return (
        adjudication,
        all_active,
        adjudicate.verdict() if adjudicate else None,
        revoke.verdict() if revoke else None,
    )


async def _lock_vendor(
    db: AsyncSession, vendor_id: uuid.UUID, entity_id: uuid.UUID | None
) -> Vendor:
    await ensure_in_entity_scope(
        db, Vendor, vendor_id, entity_id, detail="Vendor not found", include_shared=True
    )
    # For the unblock and the adjudication routes. Locked, so two reviewers cannot
    # both pass the gate and stamp twice (the partial unique index would refuse
    # the second as a 500 otherwise).
    # With the vendors it was merged into: a revoke may hold them (§988).
    vendor = await lock_vendor_for_edit(db, vendor_id)
    if vendor is None:
        raise HTTPException(status_code=404, detail="Vendor not found")
    return vendor


@router.post(
    "/{vendor_id}/screening/adjudicate",
    response_model=SanctionsAdjudicationResponse,
    status_code=status.HTTP_201_CREATED,
    responses=refusal_responses(
        {
            404: "No such vendor.",
            409: "The stored screen cannot be adjudicated, or is not the one that was reviewed.",
        }
    ),
)
async def adjudicate_sanctions_false_positive(
    vendor_id: uuid.UUID,
    body: SanctionsAdjudicateRequest,
    db: AsyncSession = Depends(get_tenant_db),
    user: User = Depends(require_permission(PERM_VENDOR_SANCTIONS_ADJUDICATE)),
    org_id: uuid.UUID = Depends(get_org_id),
    entity_id: uuid.UUID | None = Depends(get_entity_id),
):
    """Record the vendor's stored `match` / `review` screen as a false positive
    (decisions §477). Later screens returning the SAME result read as clear at
    dispatch, `/compliance/release`, the run gate and the ERP push; a new or
    different hit holds again. Does not lift a sticky payment block: that is
    `POST /{id}/unblock` (`vendor.block`). 403 for the vendor's onboarder or the
    people behind its current bank details; 409
    `sanctions_adjudication_stale_screen` when `sanctions_check_id` (the screen
    the reviewer saw) is no longer the vendor's latest stored screen."""
    vendor = await _lock_vendor(db, vendor_id, entity_id)
    refusal = await sanctions_adjudication.adjudicate_refusal(
        db, vendor, user.id, sanctions_check_id=body.sanctions_check_id
    )
    if refusal is not None:
        raise refusal.http()
    adj = await sanctions_adjudication.adjudicate(
        db, vendor=vendor, actor_id=user.id, organization_id=org_id, reason=body.reason
    )
    await db.commit()
    await db.refresh(adj)
    return SanctionsAdjudicationResponse.from_db(adj)


@router.post(
    "/{vendor_id}/screening/adjudication/revoke",
    response_model=list[SanctionsAdjudicationResponse],
    responses=refusal_responses(
        {404: "No such vendor.", 409: "There is no adjudication in force to revoke."}
    ),
)
async def revoke_sanctions_adjudication(
    vendor_id: uuid.UUID,
    body: SanctionsAdjudicationRevokeRequest,
    db: AsyncSession = Depends(get_tenant_db),
    org: Organization = Depends(get_tenant),
    user: User = Depends(require_permission(PERM_VENDOR_SANCTIONS_ADJUDICATE)),
    org_id: uuid.UUID = Depends(get_org_id),
    entity_id: uuid.UUID | None = Depends(get_entity_id),
):
    """End EVERY active false-positive adjudication of the vendor; the gates
    hold on the stored screen again at once. A revoked `match` re-sets the
    sticky block and closes the vendor's live cards in the same transaction,
    as the uncovered screen would have."""
    vendor = await _lock_vendor(db, vendor_id, entity_id)
    refusal = await sanctions_adjudication.revoke_refusal(db, vendor)
    if refusal is not None:
        raise refusal.http()
    rows = await sanctions_adjudication.revoke(
        db,
        vendor=vendor,
        actor_id=user.id,
        organization_id=org_id,
        org_settings=org.settings,
        reason=body.reason,
    )
    await db.commit()
    for adj in rows:
        await db.refresh(adj)
    return [SanctionsAdjudicationResponse.from_db(adj) for adj in rows]


@router.post(
    "/{vendor_id}/verify",
    response_model=VendorResponse,
    responses=refusal_responses(
        {404: "No such vendor.", 409: "The vendor's status does not allow this decision."}
    ),
)
async def verify_vendor(
    vendor_id: uuid.UUID,
    db: AsyncSession = Depends(get_tenant_db),
    user: User = Depends(require_permission(PERM_VENDOR_MANAGE)),
    org_id: uuid.UUID = Depends(get_org_id),
    entity_id: uuid.UUID | None = Depends(get_entity_id),
):
    """Verify an unverified vendor — makes them eligible for payment."""
    await ensure_in_entity_scope(
        db, Vendor, vendor_id, entity_id, detail="Vendor not found", include_shared=True
    )
    # Locked, so two concurrent clicks cannot both pass the status gate and
    # each write a status-change audit row; the second re-reads the first's
    # commit and is refused by `vendor_status_refusal`.
    result = await db.execute(
        select(Vendor)
        .where(Vendor.id == vendor_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    vendor = result.scalar_one_or_none()
    if not vendor:
        raise HTTPException(status_code=404, detail="Vendor not found")
    refusal = vendor_status_refusal(vendor, "active")
    if refusal is not None:
        raise refusal.http()

    vendor.status = "active"
    vendor.verified_by = user.full_name
    vendor.verified_at = datetime.now(UTC)
    await db.flush()

    # Append-only audit row — verification makes the vendor payment-eligible,
    # a regulated state change (invariant #3).
    await dispatch_audit(
        db,
        correlation_id=uuid.uuid4(),
        organization_id=org_id,
        actor_id=user.id,
        action="vendor.verified",
        entity_type="vendor",
        entity_id=vendor.id,
        details={"status": {"old": "unverified", "new": "active"}},
    )
    await db.commit()
    return VendorResponse.from_db(vendor)


@router.post(
    "/{vendor_id}/reject",
    response_model=VendorResponse,
    responses=refusal_responses(
        {404: "No such vendor.", 409: "The vendor's status does not allow this decision."}
    ),
)
async def reject_vendor(
    vendor_id: uuid.UUID,
    db: AsyncSession = Depends(get_tenant_db),
    org: Organization = Depends(get_tenant),
    user: User = Depends(require_permission(PERM_VENDOR_MANAGE)),
    org_id: uuid.UUID = Depends(get_org_id),
    entity_id: uuid.UUID | None = Depends(get_entity_id),
):
    """Reject an unverified vendor — marks as invalid/duplicate."""
    await ensure_in_entity_scope(
        db, Vendor, vendor_id, entity_id, detail="Vendor not found", include_shared=True
    )
    # Locked, so two concurrent clicks cannot both pass the status gate and
    # each write a status-change audit row; the second re-reads the first's
    # commit and is refused by `vendor_status_refusal`.
    result = await db.execute(
        select(Vendor)
        .where(Vendor.id == vendor_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    vendor = result.scalar_one_or_none()
    if not vendor:
        raise HTTPException(status_code=404, detail="Vendor not found")
    refusal = vendor_status_refusal(vendor, "rejected")
    if refusal is not None:
        raise refusal.http()

    prev_status = vendor.status
    vendor.status = "rejected"
    await db.flush()

    # Append-only audit row — rejection is a regulated state change (#3).
    await dispatch_audit(
        db,
        correlation_id=uuid.uuid4(),
        organization_id=org_id,
        actor_id=user.id,
        action="vendor.rejected",
        entity_type="vendor",
        entity_id=vendor.id,
        details={"status": {"old": prev_status, "new": "rejected"}},
    )
    card_revocation = await revoke_vendor_cards(
        db,
        vendor=vendor,
        organization_id=org_id,
        org_settings=org.settings,
        actor_id=user.id,
        trigger="vendor.rejected",
    )
    await db.commit()
    resp = VendorResponse.from_db(vendor)
    resp.card_revocation = VendorCardRevocationResponse.from_optional(card_revocation)
    return resp


@router.post(
    "/{vendor_id}/cancel-cards",
    response_model=VendorCardRevocationResponse,
    responses=refusal_responses(
        {
            404: "No such vendor.",
            409: "The vendor is active and not payment-blocked, so its cards are not revoked.",
        }
    ),
)
async def cancel_vendor_cards(
    vendor_id: uuid.UUID,
    db: AsyncSession = Depends(get_tenant_db),
    org: Organization = Depends(get_tenant),
    # Either duty that can make a vendor un-payable may finish its card leg.
    user: User = Depends(require_permission(PERM_VENDOR_MANAGE, PERM_VENDOR_BLOCK)),
    org_id: uuid.UUID = Depends(get_org_id),
    entity_id: uuid.UUID | None = Depends(get_entity_id),
):
    """Retry the card leg of a vendor deactivation / block / sanctions match.

    Re-runs `vendor_card_revocation.revoke_vendor_cards`: every live, unbooked
    card still open on the vendor is cancelled provider-first with an audit row
    per card. Idempotent — a card already closed is not touched again. A card
    behind a live payment is still reported as `requires_payment_void`; this
    endpoint never closes booked money (that is `POST /api/payments/{id}/void`).

    409 when the vendor is still payable: a card on an active, unblocked vendor
    is legitimately live, and cancelling it is `POST /api/cards/{id}/cancel`.
    """
    await ensure_in_entity_scope(
        db, Vendor, vendor_id, entity_id, detail="Vendor not found", include_shared=True
    )
    vendor = await _get_vendor_or_404(db, vendor_id)
    revocation = await revoke_vendor_cards(
        db,
        vendor=vendor,
        organization_id=org_id,
        org_settings=org.settings,
        actor_id=user.id,
        trigger="vendor.cancel_cards_retry",
    )
    if revocation is None:
        raise HTTPException(
            status_code=409,
            detail="Vendor is active and not payment-blocked; its cards are not revoked.",
        )
    await db.commit()
    return VendorCardRevocationResponse.from_result(revocation)


def _erp_link_items(links) -> list[VendorErpLinkItem]:
    return [
        VendorErpLinkItem(realm=x.realm, erp_vendor_id=x.erp_vendor_id, placement=x.placement)
        for x in links
    ]


@router.get(
    "/{vendor_id}/erp-links",
    response_model=VendorErpLinksResponse,
    responses=refusal_responses({404: "No such vendor."}),
)
async def list_vendor_erp_links(
    vendor_id: uuid.UUID,
    db: AsyncSession = Depends(get_tenant_db),
    user: User = Depends(_VENDOR_READ),
    entity_id: uuid.UUID | None = Depends(get_entity_id),
    org: Organization = Depends(get_tenant),
):
    """The vendor's ERP links, one per company: the row link (the company it was
    last synced in) and each link kept for another company (decisions §356).
    The same readers as the vendor detail. `search_refusal`: the verdict on
    searching the connected ERP for a record and linking this vendor to it by
    hand (§415) — `null` when both doors would accept, else their coded
    refusal (`vendor_erp_search_unavailable`, `vendor_erp_link_exists`)."""
    await ensure_in_entity_scope(
        db, Vendor, vendor_id, entity_id, detail="Vendor not found", include_shared=True
    )
    vendor = await _get_vendor_or_404(db, vendor_id)
    links = await vendor_erp_links(db, vendor)
    return VendorErpLinksResponse(
        vendor_id=str(vendor.id),
        links=_erp_link_items(links),
        search_refusal=await _erp_search_refusal(db, org, vendor),
    )


async def _erp_search_refusal(db: AsyncSession, org: Organization, vendor: Vendor) -> dict | None:
    """`search_refusal` (`vendor_erp_manual_link.search_refusal`) read from the
    stored settings alone (no credential store opened on a read): the adapter
    class the settings select, and the company the stored connection names. A
    connection that needs reconnecting answers `vendor_erp_search_unavailable`;
    the search would only be refused."""
    from app.services.erp_adapters.dispatcher import adapter_class, resolve_adapter_key

    erp = (org.settings or {}).get("erp")
    adapter_cls = realm = None
    if isinstance(erp, dict) and erp:
        oauth = erp.get("oauth")
        if not (isinstance(oauth, dict) and oauth.get("needs_reconnect")):
            adapter_cls = adapter_class(resolve_adapter_key(erp))
            realm = connection_realm(erp)
    refusal = await search_refusal(db, vendor, adapter_cls=adapter_cls, realm=realm)
    return refusal.detail if refusal is not None else None


async def _erp_adapter_for_link(org: Organization, control_db: AsyncSession):
    """``(adapter, realm)`` for a hand-made link: the resolved config, the
    live-ERP plan gate, and the adapter it selects (the vendor sync's own
    steps). 503 when the sealed credentials cannot be opened; 409
    `vendor_erp_search_unavailable` when no ERP, or one that cannot search."""
    from app.services.erp_adapters import UnknownErpAdapterError, get_erp_adapter

    try:
        erp_config = await provider_config(org, "erp", db=control_db)
    except CredentialCryptoError:
        raise HTTPException(status_code=503, detail=CREDENTIALS_UNAVAILABLE_DETAIL) from None
    if not erp_config:
        exc = ErpManualLinkError.unavailable()
        raise HTTPException(status_code=exc.status_code, detail=exc.detail)
    await ensure_live_erp_entitled(control_db, org.id, erp_config)
    try:
        adapter = get_erp_adapter(erp_config)
    except UnknownErpAdapterError:
        exc = ErpManualLinkError.unavailable()
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from None
    return adapter, connection_realm(erp_config)


@router.post(
    "/{vendor_id}/erp-links/search",
    response_model=VendorErpSearchResponse,
    responses=refusal_responses(
        {
            404: "No such vendor.",
            409: "The ERP cannot be searched now, or the vendor is already linked.",
        }
    ),
)
async def search_vendor_erp_records(
    vendor_id: uuid.UUID,
    body: VendorErpSearchRequest,
    db: AsyncSession = Depends(get_tenant_db),
    org: Organization = Depends(get_tenant),
    user: User = Depends(require_permission(PERM_VENDOR_MANAGE)),  # noqa: ARG001 - gate
    entity_id: uuid.UUID | None = Depends(get_entity_id),
    control_db: AsyncSession = Depends(get_control_db),
):
    """Search the connected ERP's whole contact list for this vendor's record
    (decisions §415, `services/vendor_erp_manual_link`): by `query` (the
    vendor's name when blank) and by the vendor's tax number, read from its
    row. For a supplier no vendor sync can see — a Xero customer with no bill
    or PO from us yet. Reads only; links nothing.

    `vendor.manage`, like the link it leads to. 409
    `vendor_erp_search_unavailable` when the ERP cannot be searched or no
    company is connected; 502 on a failed ERP read (`erp_pull_failure`). A
    candidate says whether its tax number matches, never the number."""
    await ensure_in_entity_scope(
        db, Vendor, vendor_id, entity_id, detail="Vendor not found", include_shared=True
    )
    vendor = await _get_vendor_or_404(db, vendor_id)
    adapter, realm = await _erp_adapter_for_link(org, control_db)
    try:
        candidates, truncated = await search_candidates(
            db, adapter, vendor, realm=realm, query=body.query
        )
    except ErpManualLinkError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc
    except Exception as exc:
        logger.warning(
            "ERP vendor search failed for vendor %s: %s", vendor_id, exc.__class__.__name__
        )
        raise erp_pull_failure(exc) from exc
    return VendorErpSearchResponse(
        realm=str(realm),
        candidates=[
            VendorErpCandidate(
                erp_vendor_id=c.erp_vendor_id,
                name=c.name,
                email=c.email,
                active=c.active,
                tax_id_matches=c.tax_id_matches,
                linked_elsewhere=c.linked_elsewhere,
            )
            for c in candidates
        ],
        truncated=truncated,
    )


@router.post(
    "/{vendor_id}/erp-links/link",
    response_model=VendorErpLinkResponse,
    responses=refusal_responses(
        {
            404: "No such vendor, or no such supplier record in the ERP.",
            409: "The ERP cannot be read, or the vendor or record cannot be linked.",
        }
    ),
)
async def link_vendor_erp_record(
    vendor_id: uuid.UUID,
    body: VendorErpLinkRequest,
    db: AsyncSession = Depends(get_tenant_db),
    org: Organization = Depends(get_tenant),
    user: User = Depends(require_permission(PERM_VENDOR_MANAGE)),
    org_id: uuid.UUID = Depends(get_org_id),
    entity_id: uuid.UUID | None = Depends(get_entity_id),
    control_db: AsyncSession = Depends(get_control_db),
):
    """Link the vendor to an ERP supplier record by hand, in the connected
    company (decisions §415). The record is re-read from the ERP by its id
    first: 404 `erp_vendor_not_found`, 409 `erp_vendor_inactive`. 409
    `vendor_erp_link_exists` when the vendor already holds a link in this
    company (unlink it first, §375); 409 `erp_vendor_already_linked` when
    another vendor holds the record here; 409 `vendor_erp_search_unavailable`.
    A row link from another company is kept for it (§356). Writes
    `vendor.erp_linked` naming the realm, the record, its ERP name,
    whether its tax number matched, and the row link it replaced
    (`replaced`, kept or not: a no-realm link is kept nowhere, §496).
    Only the link changes: the vendor's own
    fields stay as keyed until a sync that lists the record updates them.
    The response carries the vendor's new `search_refusal`
    (`vendor_erp_link_exists` now), so the panel stops offering Link."""
    await ensure_in_entity_scope(
        db, Vendor, vendor_id, entity_id, detail="Vendor not found", include_shared=True
    )
    await _get_vendor_or_404(db, vendor_id)
    adapter, realm = await _erp_adapter_for_link(org, control_db)
    try:
        result = await link_vendor_to_erp_record(
            db, adapter, vendor_id=vendor_id, realm=realm, erp_vendor_id=body.erp_vendor_id
        )
    except ErpManualLinkError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc
    except Exception as exc:
        logger.warning(
            "ERP vendor read failed for vendor %s: %s", vendor_id, exc.__class__.__name__
        )
        raise erp_pull_failure(exc) from exc
    await dispatch_audit(
        db,
        correlation_id=uuid.uuid4(),
        organization_id=org_id,
        actor_id=user.id,
        action="vendor.erp_linked",
        entity_type="vendor",
        entity_id=vendor_id,
        details={
            "realm": result.realm,
            "erp_vendor_id": result.erp_vendor_id,
            "erp_name": result.erp_name,
            "tax_id_matches": result.tax_id_matches,
            **({"kept": result.kept} if result.kept else {}),
            **({"replaced": result.replaced} if result.replaced else {}),
        },
    )
    await db.commit()
    vendor = await _get_vendor_or_404(db, vendor_id)
    await db.refresh(vendor)
    links = await vendor_erp_links(db, vendor)
    return VendorErpLinkResponse(
        realm=result.realm,
        erp_vendor_id=result.erp_vendor_id,
        vendor=VendorResponse.from_db(vendor),
        links=_erp_link_items(links),
        search_refusal=await _erp_search_refusal(db, org, vendor),
    )


@router.post(
    "/{vendor_id}/erp-links/unlink",
    response_model=VendorErpUnlinkResponse,
    responses=refusal_responses(
        {
            404: "No such vendor, or it has no link in that ERP company.",
            409: "An invoice of the vendor is in flight to that ERP company.",
        }
    ),
)
async def unlink_vendor_erp(
    vendor_id: uuid.UUID,
    body: VendorErpUnlinkRequest,
    db: AsyncSession = Depends(get_tenant_db),
    org: Organization = Depends(get_tenant),
    user: User = Depends(require_permission(PERM_VENDOR_MANAGE)),
    org_id: uuid.UUID = Depends(get_org_id),
    entity_id: uuid.UUID | None = Depends(get_entity_id),
):
    """Clear the vendor's link to a supplier record in one ERP company
    (decisions §375, `services/vendor_erp_unlink`): the row link and the kept
    link for that company. The way through a merge refused
    `vendor_merge_erp_link_conflict` — unlink the stale record, then merge.

    `vendor.manage`, like every other edit to the vendor master. 404
    `vendor_erp_link_not_found` when the vendor holds no link there; 409
    `vendor_erp_unlink_in_flight` (`params.invoices`) while one of its invoices
    is in flight to that company. Writes `vendor.erp_unlinked` naming the realm
    and every id cleared. The vendor's next push to that company is refused
    `vendor_not_linked`, and a later sync may re-link it only by the normal
    unique-name rule. The response carries the vendor's new `search_refusal`
    (§415), since clearing the connected company's link may open the search.
    """
    await ensure_in_entity_scope(
        db, Vendor, vendor_id, entity_id, detail="Vendor not found", include_shared=True
    )
    await _get_vendor_or_404(db, vendor_id)
    try:
        result = await unlink_vendor_erp_link(db, vendor_id=vendor_id, realm=body.realm)
    except ErpUnlinkError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc
    await dispatch_audit(
        db,
        correlation_id=uuid.uuid4(),
        organization_id=org_id,
        actor_id=user.id,
        action="vendor.erp_unlinked",
        entity_type="vendor",
        entity_id=vendor_id,
        details={"realm": result.realm, "cleared": result.cleared},
    )
    await db.commit()
    vendor = await _get_vendor_or_404(db, vendor_id)
    await db.refresh(vendor)
    links = await vendor_erp_links(db, vendor)
    return VendorErpUnlinkResponse(
        realm=result.realm,
        cleared=result.cleared,
        vendor=VendorResponse.from_db(vendor),
        links=_erp_link_items(links),
        search_refusal=await _erp_search_refusal(db, org, vendor),
    )


@router.post(
    "/sync-erp",
    responses=refusal_responses(
        {
            400: "No ERP is configured, or its type is not supported.",
            409: "The ERP has lost its connection.",
        }
    ),
)
async def sync_vendors_from_erp_endpoint(
    db: AsyncSession = Depends(get_tenant_db),
    org: Organization = Depends(get_tenant),
    # Bulk vendor create/update — the same duty as the single-vendor create/edit
    # routes above (role set was already exactly admin/ap_manager).
    user: User = Depends(require_permission(PERM_VENDOR_MANAGE)),
    org_id: uuid.UUID = Depends(get_org_id),
    entity_id: uuid.UUID = Depends(get_write_entity_id),
    control_db: AsyncSession = Depends(get_control_db),
):
    """Pull vendors from the connected ERP and sync to local database.

    A vendor whose name or tax id the ERP changed is screened after the sync's
    commit, with no vendor locked (decisions §1012). `rescreens_pending` counts
    those still not screened (the provider was down): they stay due, and the
    next sync or the re-screen sweep asks again. 503 when the provider answered
    and an answer could not be stored; the sync itself is kept."""
    try:
        erp_config = await provider_config(org, "erp", db=control_db)
    except CredentialCryptoError:
        # The sealed credentials could not be opened: OUR failure, and a sync
        # never runs without them (a fall-back to `mock` would import fixtures).
        raise HTTPException(status_code=503, detail=CREDENTIALS_UNAVAILABLE_DETAIL) from None
    if not erp_config:
        raise HTTPException(
            status_code=400,
            detail="No ERP configured. Set up ERP integration in Organization Settings.",
        )
    # A sync reaches the live ERP — plan-gated, Merge.dev on Scale only; `mock`
    # stays open (§258, §281).
    await ensure_live_erp_entitled(control_db, org.id, erp_config)

    # Use ERP adapter to fetch vendors
    from app.services.erp_adapters import UnknownErpAdapterError, get_erp_adapter

    try:
        adapter = get_erp_adapter(erp_config)
    except UnknownErpAdapterError as exc:
        # A config problem, not a gateway failure — 400, not 502. Before the
        # dispatcher failed closed this resolved to `mock` and imported its
        # fixture vendors as if they were the ERP's, creating real payee rows.
        raise HTTPException(
            status_code=400,
            detail=f"'{exc.adapter_key}' is not a supported ERP adapter.",
        ) from exc

    realm = connection_realm(erp_config)
    # Names the customer in the notice a vendor's current address gets when
    # the ERP's email for it is staged for approval (decisions §643).
    # Already filtered, with the workspace's address beside it: the notice goes
    # to an address outside the workspace (decisions §809).
    org_display_name = workspace_label_for_email(
        org_name_for_email(org), tenant_base_url(org.slug, org.settings)
    )

    # Email changes a page staged and committed (decisions §643). The closing
    # whole-listing run finds each of them already pending and does not count
    # it again, so without this the report would say none are awaiting a
    # second approver. Held entries are not summed: the closing run holds the
    # same vendors again and reports them itself.
    staged_on_pages = 0

    screens = ChangedVendorScreens(
        db, organization_id=org_id, org_settings=org.settings, actor_id=user.id
    )

    async def apply_partial_page(rows: list) -> None:
        # A page of a listing not yet read to its end (decisions §610): only
        # the vendors already linked by id are updated. Nothing absence-based
        # runs here. Committed here, not by the walk, so the vendors it changed
        # are screened with none of them locked.
        nonlocal staged_on_pages
        rescreen_due: set[uuid.UUID] = set()
        page = await sync_vendors_from_erp(
            db,
            org_id,
            [dataclasses.asdict(v) for v in rows],
            entity_id=entity_id,
            actor_id=user.id,
            org_settings=org.settings,
            realm=realm,
            page_only=True,
            org_name=org_display_name,
            rescreen_due=rescreen_due,
        )
        await refuse_if_disconnected(db, control_db, org_id, realm)
        await db.commit()
        staged_on_pages += page["email_changes_staged"]
        await screens.run(rescreen_due)

    erp_vendors = await read_listing_committing_pages(
        db,
        adapter.list_vendor_page,
        provider=adapter.erp_type,
        collection="vendors",
        org_id=org_id,
        apply_page=apply_partial_page,
    )

    vendor_dicts = [dataclasses.asdict(v) for v in erp_vendors]
    rescreen_due: set[uuid.UUID] = set()

    result = await sync_vendors_from_erp(
        db,
        org_id,
        vendor_dicts,
        entity_id=entity_id,
        actor_id=user.id,
        org_settings=org.settings,
        # Which ERP company these ids belong to (§284): a vendor linked under
        # another one is re-judged, never matched by a colliding id.
        realm=realm,
        org_name=org_display_name,
        rescreen_due=rescreen_due,
    )
    await refuse_if_disconnected(db, control_db, org_id, realm)
    await db.commit()
    result["email_changes_staged"] += staged_on_pages

    await screens.run(rescreen_due, include_left_over=True)
    if screens.lost:
        # Perhaps a hit. The vendors are synced and still due.
        raise ScreenNotRecordedError(
            f"The vendors were synced, but {screens.lost} sanctions screening result(s) "
            "could not be saved. Sync again to screen those vendors."
        )
    result["rescreens_pending"] = await screens.still_due()

    message = (
        f"Synced {result['created']} new, "
        f"{result['updated']} updated, "
        f"{result['unchanged']} unchanged"
    )
    reasons = Counter(c["reason"] for c in result["conflicts"])
    if reasons["ambiguous_name"]:
        message += (
            f"; {reasons['ambiguous_name']} not linked (the name matches more than one vendor)"
        )
    if reasons["duplicate_link"]:
        message += (
            f"; {reasons['duplicate_link']} not updated (more than one vendor is linked to it:"
            " merge them or unlink the stale one)"
        )
    if reasons["unverified_link"]:
        message += (
            f"; {reasons['unverified_link']} skipped (a vendor holds that id from before"
            " ERP companies were recorded: sync under a connected ERP company first)"
        )
    if result["unlinked"]:
        message += f"; {len(result['unlinked'])} unlinked (linked under another ERP company)"
    if result["restored"]:
        message += (
            f"; {result['restored']} relinked (linked when this ERP company was connected before)"
        )
    if result["email_changes_staged"]:
        message += (
            f"; {result['email_changes_staged']} email change(s) awaiting approval"
            " (an existing vendor's email is changed only by a second approver)"
        )
    if result["email_changes_held"]:
        message += (
            f"; {len(result['email_changes_held'])} email change(s) not staged"
            " (another change is already pending, or the ERP value is not an email)"
        )
    if result["rescreens_pending"]:
        message += (
            f"; {result['rescreens_pending']} renamed vendor(s) not screened for sanctions yet"
            " (the next sync tries again)"
        )
    return {"success": True, "message": message, **result}


@router.post(
    "/import-csv",
    status_code=status.HTTP_200_OK,
    responses=refusal_responses({400: "The file is not UTF-8 encoded."}),
)
async def import_vendors_from_csv(
    file: UploadFile = File(...),
    db: AsyncSession = Depends(get_tenant_db),
    # Bulk vendor create — same duty as `POST /vendors` (role set was already
    # exactly admin/ap_manager, matching `PERM_VENDOR_MANAGE`'s default).
    user: User = Depends(require_permission(PERM_VENDOR_MANAGE)),
    org_id: uuid.UUID = Depends(get_org_id),
    entity_id: uuid.UUID = Depends(get_write_entity_id),
):
    """Bulk-create vendors from a CSV export.

    Columns (case-insensitive, order-free): ``name`` (required), ``code``,
    ``email``, ``phone``, ``address``, ``tax_id``, ``payment_terms``,
    ``accepts_virtual_cards``. Duplicate detection uses ``code`` first, then
    case-insensitive ``name``. See ``backend/docs/csv-import.md``.
    """
    raw = await read_upload_or_413(file, MAX_CSV_IMPORT_SIZE, what="CSV")
    try:
        csv_text = raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        raise HTTPException(status_code=400, detail="CSV must be UTF-8 encoded") from None

    result = await import_vendors_csv(db, org_id, csv_text, entity_id=entity_id, actor_id=user.id)
    await db.commit()
    return result.to_dict()


# ---------- Supplier-portal user management ----------

#: Coded refusals of the portal-login routes; the SPA states each one
#: (`frontend/src/lib/api/codedRefusals.ts`).
PORTAL_USER_ADDRESS_DEACTIVATED = "portal_user_address_deactivated"
PORTAL_USER_ADDRESS_DEACTIVATED_MESSAGE = (
    "This address is a deactivated portal login of this vendor. Reactivate it under Portal users."
)
PORTAL_USER_DEACTIVATED = "portal_user_deactivated"
PORTAL_USER_DEACTIVATED_MESSAGE = "This portal login is deactivated. Reactivate it first."
PORTAL_USER_ERASED = "portal_user_erased"
PORTAL_USER_ERASED_MESSAGE = (
    "This portal login was erased under a privacy request and cannot be reactivated."
)
PORTAL_USER_REACTIVATE_UNAVAILABLE = "portal_user_reactivate_unavailable"
PORTAL_USER_REACTIVATE_UNAVAILABLE_MESSAGE = (
    "The login could not be reactivated right now. Nothing was changed; try again."
)


def _vendor_user_response(vu: VendorUser) -> PortalUserResponse:
    return PortalUserResponse(
        id=str(vu.id),
        vendor_id=str(vu.vendor_id),
        email=vu.email,
        full_name=vu.full_name,
        is_active=vu.is_active,
        must_change_password=vu.must_change_password,
        password_set=vu.hashed_password is not None,
        erased=vendor_user_is_erased(vu),
        last_login_at=vu.last_login_at,
        created_at=vu.created_at,
    )


async def _get_vendor_or_404(db: AsyncSession, vendor_id: uuid.UUID) -> Vendor:
    result = await db.execute(select(Vendor).where(Vendor.id == vendor_id))
    vendor = result.scalar_one_or_none()
    if not vendor:
        raise HTTPException(status_code=404, detail="Vendor not found")
    return vendor


@router.get(
    "/{vendor_id}/portal-users",
    response_model=list[PortalUserResponse],
    responses=refusal_responses({404: "No such vendor."}),
)
async def list_vendor_portal_users(
    vendor_id: uuid.UUID,
    db: AsyncSession = Depends(get_tenant_db),
    user: User = Depends(require_roles(ROLE_ADMIN, ROLE_AP_MANAGER, ROLE_CFO)),
    entity_id: uuid.UUID | None = Depends(get_entity_id),
):
    await ensure_in_entity_scope(
        db, Vendor, vendor_id, entity_id, detail="Vendor not found", include_shared=True
    )
    await _get_vendor_or_404(db, vendor_id)
    rows = (
        (
            await db.execute(
                select(VendorUser)
                .where(VendorUser.vendor_id == vendor_id)
                .order_by(VendorUser.created_at.desc())
            )
        )
        .scalars()
        .all()
    )
    return [_vendor_user_response(vu) for vu in rows]


def _supplier_portal_names(org, full_name: str, vendor_name: str):
    """(customer label, greeting, vendor name) for a supplier-portal mail,
    each through the shared filter. The customer's name carries its
    workspace address, since a supplier is outside that workspace
    (decisions §809)."""
    label = workspace_label_for_email(
        name_for_email(org.name, fallback="your customer"),
        tenant_base_url(org.slug, org.settings),
    )
    return (
        label,
        name_for_email(full_name, fallback="there"),
        vendor_name_for_email(vendor_name, fallback="your company"),
    )


def portal_invitation_email(
    *,
    to: str,
    full_name: str,
    org,
    vendor_name: str,
    link: str,
    portal_url: str | None,
) -> EmailMessage:
    """The supplier-portal invitation. The body says what the portal will ask
    for (the W-9, tax ID and bank details), so a supplier is not surprised by
    it after signing in (sandbox finding F12, decisions §701)."""
    org_label, greeting, vendor_label = _supplier_portal_names(org, full_name, vendor_name)
    return EmailMessage(
        to=to,
        subject=f"You've been invited to the {org_label} supplier portal",
        body_text=(
            f"Hi {greeting},\n\n"
            f"{org_label} has set up a supplier-portal account for "
            f"{vendor_label}. Use it to submit invoices and track "
            "payment status. Once you sign in, you will be asked to "
            "upload your W-9 (or W-8 if you are outside the US) and to "
            "send them your tax ID and bank details for approval. "
            "Choose your password with this link:\n\n"
            f"  {link}\n\n"
            + expiry_sentence()
            + " If it has expired, ask them to send a new one.\n\n"
            + (f"  URL:      {portal_url}\n" if portal_url else "")
            + f"  Email:    {address_for_email(to)}\n"
        ),
        links=(link, portal_url) if portal_url else (link,),
        preheader="Use the link in this email to set your supplier-portal password.",
    )


def portal_reset_notice_email(
    *,
    to: str,
    full_name: str,
    org,
    vendor_name: str,
    link: str,
    portal_url: str | None,
) -> EmailMessage:
    """The notice a supplier gets when the customer resets their portal
    password."""
    org_label, greeting, vendor_label = _supplier_portal_names(org, full_name, vendor_name)
    return EmailMessage(
        to=to,
        subject=f"Your {org_label} supplier-portal password was reset",
        body_text=(
            f"Hi {greeting},\n\n"
            f"{org_label} has reset the supplier-portal password for "
            f"{vendor_label}. Choose a new password with this link:\n\n"
            f"  {link}\n\n"
            + expiry_sentence()
            + " If it has expired, ask them to send a new one.\n\n"
            + (f"  URL:      {portal_url}\n" if portal_url else "")
            + f"  Email:    {address_for_email(to)}\n"
        ),
        links=(link, portal_url) if portal_url else (link,),
        preheader="Use the link in this email to set a new supplier-portal password.",
    )


@router.post(
    "/{vendor_id}/portal-users",
    response_model=PortalInviteResponse,
    status_code=status.HTTP_201_CREATED,
    responses=refusal_responses(
        {
            404: "No such vendor.",
            409: "The address already has a portal user, active or deactivated.",
        }
    ),
)
async def invite_vendor_portal_user(
    vendor_id: uuid.UUID,
    body: PortalInviteRequest,
    org: Organization = Depends(get_tenant),
    db: AsyncSession = Depends(get_tenant_db),
    user: User = Depends(require_roles(ROLE_ADMIN, ROLE_AP_MANAGER)),
    org_id: uuid.UUID = Depends(get_org_id),
    entity_id: uuid.UUID | None = Depends(get_entity_id),
):
    """Create a supplier-portal user for a vendor and email them a
    set-password link. Idempotent-ish: second invite for the same email is
    rejected (409) so we don't silently overwrite a working credential.

    No credential is generated or returned: the account starts with NO
    password, and a single-use, expiring set-password link bound to this
    tenant goes to the invited address (`api/set_password_links`,
    `docs/decisions.md` §283). The email is the link's only channel, so
    delivery is required: a send failure rolls the whole request back (502)
    rather than leaving a portal account nobody can sign in to. Recovery for a
    lost or expired link is `POST .../reset-password`, which mails a new one.

    The AP actor is recorded on `VendorUser.provisioned_by_user_id`, which
    `approve_change_request` reads to refuse a bank-change approval by the same
    person — see that route and `backend/docs/supplier-portal.md`. AP still
    chooses the address the link goes to, so the stamp stays.
    """
    await ensure_in_entity_scope(
        db, Vendor, vendor_id, entity_id, detail="Vendor not found", include_shared=True
    )
    vendor = await _get_vendor_or_404(db, vendor_id)

    # Stored normalized and checked case-insensitively: the address is the
    # portal login, so a case variant is the same supplier (`utils/emails`).
    email = normalize_email(body.email)
    existing = (
        await db.execute(
            select(VendorUser.vendor_id, VendorUser.is_active)
            .where(email_matches(VendorUser.email, email))
            .limit(1)
        )
    ).first()
    if existing:
        # A deactivated login keeps its address, so the way back is to
        # reactivate it. Said only for THIS vendor's own login, which the
        # caller can already list; an address held under another vendor gets
        # the same sentence as before.
        if existing.vendor_id == vendor.id and not existing.is_active:
            raise HTTPException(
                status_code=409,
                detail=coded_refusal(
                    PORTAL_USER_ADDRESS_DEACTIVATED, PORTAL_USER_ADDRESS_DEACTIVATED_MESSAGE
                ),
            )
        raise HTTPException(status_code=409, detail="A portal user with this email already exists.")

    # Nowhere to point the set-password link → refuse before creating anything.
    require_link_base(org.slug, org.settings)

    vu = VendorUser(
        vendor_id=vendor.id,
        organization_id=vendor.organization_id,
        email=email,
        full_name=body.full_name,
        # No password until the supplier sets one through the emailed link;
        # portal login refuses the account until then.
        hashed_password=None,
        is_active=True,
        must_change_password=False,
        # Segregation of duties, not bookkeeping: this AP actor chose the
        # address the set-password link goes to, so they may control this
        # supplier identity and are not an independent second party to
        # anything it submits.
        provisioned_by_user_id=user.id,
    )
    # A concurrent invite of the same address (any case) that passed the check
    # above trips `uq_vendor_users_email_lower` (§475): the same 409, not a 500.
    try:
        async with db.begin_nested():
            db.add(vu)
            await db.flush()
    except IntegrityError:
        taken = (
            await db.execute(
                select(VendorUser.id).where(email_matches(VendorUser.email, email)).limit(1)
            )
        ).scalar_one_or_none()
        if taken is None:
            raise
        raise HTTPException(
            status_code=409, detail="A portal user with this email already exists."
        ) from None
    await db.refresh(vu)

    # Provisioning a supplier credential is an access-control change, and it is
    # one that had no record: a portal account could be created, used to submit
    # invoices and stage bank-detail changes, then removed — and the trail
    # would show only the removal. Keyed on the VENDOR (the durable entity),
    # matching `vendor_user.deactivated` / `.reactivated`, so every turn of the
    # credential's life sits on the same trail.
    # PII-free by construction: the AP actor, the vendor and the new
    # `VendorUser` id — never the supplier's login address, and never the
    # set-password link (which is emailed, but must not be written into an
    # append-only, WORM-shipped store).
    await dispatch_audit(
        db,
        correlation_id=uuid.uuid4(),
        organization_id=org_id,
        actor_id=user.id,
        action="vendor_user.invited",
        entity_type="vendor",
        entity_id=vendor.id,
        details={"vendor_user_id": str(vu.id)},
    )

    # The email is the ONLY channel the set-password link travels on, so it is
    # a required step. Minted and sent before the commit: a failure raises and
    # the transaction unwinds, so we never leave a portal account whose link
    # was never delivered. The portal URL comes from the one `tenant_base_url`
    # resolver, so a white-label tenant's supplier lands on the tenant's own
    # vanity host.
    template_base = tenant_base_url(org.slug, org.settings)
    portal_url = f"{template_base}/portal" if template_base else None
    link = await mint_portal_link(org.slug, org.settings, vu.id, set_password=True)
    # The body says what the portal will ask for (the W-9, tax ID and bank
    # details), so a supplier is not surprised by it after signing in
    # (sandbox finding F12, decisions §701).
    await send_set_password_email(
        portal_invitation_email(
            to=vu.email,
            full_name=body.full_name,
            org=org,
            vendor_name=vendor.name,
            link=link,
            portal_url=portal_url,
        ),
        # PII guard: ids only — never the supplier's login address.
        log_ref=f"vendor={vendor.id}",
    )

    await db.commit()
    return PortalInviteResponse(user=_vendor_user_response(vu), portal_url=portal_url)


async def _lock_portal_user_or_404(
    db: AsyncSession, vendor_id: uuid.UUID, vendor_user_id: uuid.UUID
) -> VendorUser:
    """This vendor's portal login, row-locked, so two clicks decide in turn and
    a deactivation or reactivation is audited once."""
    vu = (
        await db.execute(
            select(VendorUser)
            .where(VendorUser.id == vendor_user_id, VendorUser.vendor_id == vendor_id)
            .with_for_update()
        )
    ).scalar_one_or_none()
    if not vu:
        raise HTTPException(status_code=404, detail="Portal user not found")
    return vu


@router.post(
    "/{vendor_id}/portal-users/{vendor_user_id}/deactivate",
    response_model=PortalUserResponse,
    responses=refusal_responses({404: "No such portal user."}),
)
async def deactivate_vendor_portal_user(
    vendor_id: uuid.UUID,
    vendor_user_id: uuid.UUID,
    org_id: uuid.UUID = Depends(get_org_id),
    db: AsyncSession = Depends(get_tenant_db),
    user: User = Depends(require_roles(ROLE_ADMIN, ROLE_AP_MANAGER)),
    entity_id: uuid.UUID | None = Depends(get_entity_id),
):
    """Take a supplier's portal access away, keeping the login's row.

    This is how AP removes a portal login: a person who left the supplier, an
    invite sent to the wrong address, a mailbox the supplier says was
    compromised. The row is kept, never deleted (`docs/decisions.md` §715):
    chat messages, portal-submitted change requests and Privacy Policy
    acknowledgements store this id with no foreign key, so a deleted row would
    leave them naming nobody.

    Access ends at once. Every portal request, sign-in, emailed link and
    supplier notice already reads `is_active`; the login's sessions and
    outstanding set-password links are ended as well, so nothing minted before
    comes back with a reactivation. Idempotent: a login that is already
    deactivated answers the same row and writes nothing.
    """
    await ensure_in_entity_scope(
        db, Vendor, vendor_id, entity_id, detail="Vendor not found", include_shared=True
    )
    vu = await _lock_portal_user_or_404(db, vendor_id, vendor_user_id)
    if vu.is_active:
        vu.is_active = False
        # Keyed on the VENDOR, like the invite's row, so both ends of the
        # credential's life sit on one trail. PII-free: ids only, never the
        # supplier's login address.
        await dispatch_audit(
            db,
            correlation_id=uuid.uuid4(),
            organization_id=org_id,
            actor_id=user.id,
            action="vendor_user.deactivated",
            entity_type="vendor",
            entity_id=vendor_id,
            details={"vendor_user_id": str(vu.id)},
        )
        await db.commit()
        await db.refresh(vu)

    # After the commit, and on a repeat call too, so a retry finishes a cleanup
    # that failed. Neither is what refuses the supplier: `is_active` is, on
    # every request and at every link. A Redis failure must not 500 a
    # deactivation that has happened; the reactivation repeats both as a
    # required step, so nothing minted before it can come back.
    try:
        await revoke_user_sessions(vu.id)
        await password_reset.revoke_outstanding_portal(vu.id)
    except Exception:  # noqa: BLE001
        logger.exception("Portal cleanup after deactivation failed (vendor_user=%s)", vu.id)

    return _vendor_user_response(vu)


@router.post(
    "/{vendor_id}/portal-users/{vendor_user_id}/reactivate",
    response_model=PortalUserResponse,
    responses=refusal_responses({404: "No such portal user.", 409: "The portal user was erased."}),
)
async def reactivate_vendor_portal_user(
    vendor_id: uuid.UUID,
    vendor_user_id: uuid.UUID,
    org_id: uuid.UUID = Depends(get_org_id),
    db: AsyncSession = Depends(get_tenant_db),
    user: User = Depends(require_roles(ROLE_ADMIN, ROLE_AP_MANAGER)),
    entity_id: uuid.UUID | None = Depends(get_entity_id),
):
    """Give a deactivated portal login its access back: the same row, so its
    history stays attached to one identity.

    Refused for a login a privacy erasure redacted: its address and password
    are gone, and erasure is not undone from here. The supplier signs in again
    with the password they had; no session or emailed link from before the
    deactivation works (both are ended here, before the login is reopened). A
    login whose mailbox was compromised wants **Reset password** next, which
    clears that password. Idempotent: an active login answers the same row and
    writes nothing.
    """
    await ensure_in_entity_scope(
        db, Vendor, vendor_id, entity_id, detail="Vendor not found", include_shared=True
    )
    vu = await _lock_portal_user_or_404(db, vendor_id, vendor_user_id)
    if vendor_user_is_erased(vu):
        raise HTTPException(
            status_code=409,
            detail=coded_refusal(PORTAL_USER_ERASED, PORTAL_USER_ERASED_MESSAGE),
        )
    if vu.is_active:
        return _vendor_user_response(vu)

    # Required, and before the login reopens: the deactivation's own cleanup is
    # best-effort, so this is what guarantees a session or link minted before
    # it stays dead. Nothing has changed if it fails.
    try:
        await revoke_user_sessions(vu.id)
        await password_reset.revoke_outstanding_portal(vu.id)
    except Exception as exc:  # noqa: BLE001
        logger.exception("Portal reactivation refused: cleanup failed (vendor_user=%s)", vu.id)
        raise HTTPException(
            status_code=503,
            detail=coded_refusal(
                PORTAL_USER_REACTIVATE_UNAVAILABLE, PORTAL_USER_REACTIVATE_UNAVAILABLE_MESSAGE
            ),
        ) from exc

    vu.is_active = True
    await dispatch_audit(
        db,
        correlation_id=uuid.uuid4(),
        organization_id=org_id,
        actor_id=user.id,
        action="vendor_user.reactivated",
        entity_type="vendor",
        entity_id=vendor_id,
        details={"vendor_user_id": str(vu.id)},
    )
    await db.commit()
    await db.refresh(vu)
    return _vendor_user_response(vu)


@router.post(
    "/{vendor_id}/portal-users/{vendor_user_id}/reset-password",
    response_model=PortalInviteResponse,
    responses=refusal_responses(
        {404: "No such vendor or portal user.", 409: "The portal user is deactivated."}
    ),
)
async def reset_vendor_portal_user_password(
    vendor_id: uuid.UUID,
    vendor_user_id: uuid.UUID,
    org: Organization = Depends(get_tenant),
    org_id: uuid.UUID = Depends(get_org_id),
    db: AsyncSession = Depends(get_tenant_db),
    user: User = Depends(require_roles(ROLE_ADMIN, ROLE_AP_MANAGER)),
    entity_id: uuid.UUID | None = Depends(get_entity_id),
):
    """AP-admin-triggered password reset for a locked-out supplier-portal
    user.

    Before this route existed, the only recovery for a vendor user who lost
    their password was AP deleting and re-inviting them — a new `VendorUser.id`
    that breaks anything referencing the old one (chat authorship, audit rows,
    the notification-preferences row) and forces the vendor to re-learn a new
    login. This resets the SAME row instead: same permission gate as
    invite / deactivate (admin/ap_manager). A deactivated login is refused
    (409 `portal_user_deactivated`): reactivate it first. The password is cleared — the old one
    stops working at once, with no separate "revoke" step — every portal
    session of the supplier is ended, and a single-use, expiring set-password
    link bound to this tenant is mailed to the portal user's own stored
    address (`docs/decisions.md` §283). Nothing credential-bearing is in the
    response.

    The reset re-stamps `VendorUser.provisioned_by_user_id` with the resetting
    AP actor. Reset is the other way an AP actor can steer a supplier
    credential — it is how the bank-redirect attack works against an
    already-existing portal identity — so it leaves the same record invite
    does. Delivery failure rolls the reset back, so a working password is never
    cleared for a link nobody received.
    """
    await ensure_in_entity_scope(
        db, Vendor, vendor_id, entity_id, detail="Vendor not found", include_shared=True
    )
    vendor = await _get_vendor_or_404(db, vendor_id)
    result = await db.execute(
        select(VendorUser).where(
            VendorUser.id == vendor_user_id,
            VendorUser.vendor_id == vendor_id,
        )
    )
    vu = result.scalar_one_or_none()
    if not vu:
        raise HTTPException(status_code=404, detail="Portal user not found")
    # A deactivated login cannot redeem a link (`_vendor_user_for_link`), so a
    # reset would clear nothing useful and mail a link that does not work.
    if not vu.is_active:
        raise HTTPException(
            status_code=409,
            detail=coded_refusal(PORTAL_USER_DEACTIVATED, PORTAL_USER_DEACTIVATED_MESSAGE),
        )

    require_link_base(org.slug, org.settings)

    vu.hashed_password = None
    vu.must_change_password = False
    vu.provisioned_by_user_id = user.id
    await db.flush()
    await db.refresh(vu)

    # Any earlier invite / reset link for this supplier dies with the old
    # password — a 72-hour link must not outlive the reset.
    try:
        await password_reset.revoke_outstanding_portal(vu.id)
    except Exception as exc:  # noqa: BLE001
        logger.exception("Could not supersede earlier portal links (vendor_user=%s)", vu.id)
        raise link_unavailable() from exc

    await dispatch_audit(
        db,
        correlation_id=uuid.uuid4(),
        organization_id=org_id,
        actor_id=user.id,
        action="vendor_portal_user.password_reset",
        entity_type="vendor_user",
        entity_id=vu.id,
        details={"vendor_id": str(vendor_id), "delivery": "set_password_link"},
    )

    template_base = tenant_base_url(org.slug, org.settings)
    portal_url = f"{template_base}/portal" if template_base else None
    link = await mint_portal_link(org.slug, org.settings, vu.id, set_password=False)
    await send_set_password_email(
        portal_reset_notice_email(
            to=vu.email,
            full_name=vu.full_name,
            org=org,
            vendor_name=vendor.name,
            link=link,
            portal_url=portal_url,
        ),
        # PII guard: ids only — never the supplier's login address.
        log_ref=f"vendor={vendor.id}",
    )

    await db.commit()

    # After the commit: a reset exists to cut off whoever holds the old
    # password, and a portal session minted under it would otherwise live until
    # its token expired. A Redis failure here must not 500 a reset that has
    # already happened and been mailed — logged, and the old sessions die with
    # their token's expiry.
    try:
        await revoke_user_sessions(vu.id)
    except Exception:  # noqa: BLE001
        logger.exception("Portal session revoke after reset failed (vendor_user=%s)", vu.id)

    return PortalInviteResponse(user=_vendor_user_response(vu), portal_url=portal_url)


# ---------- Vendor change-request approval (fraud-prevention gate) ----------
#
# Bank-detail, tax-ID and contact-email changes initiated by a supplier-portal
# user stage a pending `vendor_change_requests` row instead of mutating the
# vendor. AP
# approval is what applies the change — until then a redirected bank account
# has no effect on where money goes. Every approve/reject is a status change,
# so it writes an append-only audit row (invariant #3).


@router.get(
    "/{vendor_id}/change-requests",
    response_model=list[VendorChangeRequestResponse],
    responses=refusal_responses({404: "No such vendor."}),
)
async def list_vendor_change_requests(
    vendor_id: uuid.UUID,
    db: AsyncSession = Depends(get_tenant_db),
    # EXACTLY the queue's gate (`list_change_requests`, `change_request_counts`;
    # decisions §48). This route returns the UNMASKED proposed value, and it
    # used to admit ROLE_CFO — the one role the queue deliberately excludes,
    # and one that `GET /vendors/{id}` shows only last-4s to — so a CFO could
    # read every staged account number and tax ID in full. Its only caller is
    # the admin | ap_manager review page.
    user: User = Depends(require_roles(ROLE_ADMIN, ROLE_AP_MANAGER)),
    entity_id: uuid.UUID | None = Depends(get_entity_id),
):
    """Change requests for one vendor. Reveals the full proposed value so
    AP can verify the new bank / tax details before approving."""
    await ensure_in_entity_scope(
        db, Vendor, vendor_id, entity_id, detail="Vendor not found", include_shared=True
    )
    rows = (
        (
            await db.execute(
                select(VendorChangeRequest)
                .where(VendorChangeRequest.vendor_id == vendor_id)
                .order_by(VendorChangeRequest.created_at.desc())
            )
        )
        .scalars()
        .all()
    )
    names = await _change_request_vendor_names(db, rows)
    return [VendorChangeRequestResponse.from_db(r, names=names, reveal=True) for r in rows]


async def _get_scoped_change_request_for_update(
    db: AsyncSession, request_id: uuid.UUID, entity_id: uuid.UUID | None
) -> VendorChangeRequest:
    """Lock one change request whose vendor is visible under ``entity_id``.

    The request carries no entity of its own — it inherits its vendor's — so
    the scope is applied through the vendor, with the same unstamped-vendor
    allowance (``include_shared``) every other vendor by-id route here uses.
    An out-of-scope request is the same 404 as a missing one, so a reviewer
    scoped to subsidiary B can neither approve nor reject a bank-detail change
    staged against A's supplier.

    Locks the request ALONE. A caller that goes on to lock the vendor must take
    the vendor first (:func:`_lock_change_request_and_vendor`).
    """
    # By id alone, then the scope: a merge can be moving the request at this
    # moment. Joined, the wait would end on a row that no longer matches the
    # vendor it was joined to, and a moved request would read as missing.
    # `populate_existing`: the answer is the row as locked, not as first read.
    req = (
        await db.execute(
            select(VendorChangeRequest)
            .where(VendorChangeRequest.id == request_id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
    ).scalar_one_or_none()
    if req is None:
        raise HTTPException(status_code=404, detail="Change request not found")
    await ensure_in_entity_scope(
        db,
        Vendor,
        req.vendor_id,
        entity_id,
        detail="Change request not found",
        include_shared=True,
    )
    return req


async def _lock_change_request_and_vendor(
    db: AsyncSession, request_id: uuid.UUID, entity_id: uuid.UUID | None
) -> tuple[VendorChangeRequest, Vendor]:
    """Lock the vendor a request would change, THEN the request.

    The order every other path takes (staging, the ERP sync, the merge): the
    request first, and an approval holding it while a merge held the vendor
    would each wait for the other (decisions §917).

    Which vendor to lock is read before anything is held, so a merge can move
    the request in between. ``req.vendor_id`` is then not the returned vendor's
    id, and the caller must refuse: neither the reviewer nor this transaction
    looked at the vendor the request is on now.
    """
    vendor_id = (
        await db.execute(
            select(VendorChangeRequest.vendor_id).where(VendorChangeRequest.id == request_id)
        )
    ).scalar_one_or_none()
    if vendor_id is None:
        raise HTTPException(status_code=404, detail="Change request not found")
    # Before the lock: an out-of-scope caller never holds another entity's vendor.
    await ensure_in_entity_scope(
        db, Vendor, vendor_id, entity_id, detail="Change request not found", include_shared=True
    )
    # With the vendors it was merged into, which the re-screen may hold (§988).
    vendor = await lock_vendor_for_edit(db, vendor_id)
    if vendor is None:
        raise HTTPException(status_code=404, detail="Vendor not found")
    return await _get_scoped_change_request_for_update(db, request_id, entity_id), vendor


@router.post(
    "/change-requests/{request_id}/approve",
    response_model=VendorChangeRequestResponse,
    responses=refusal_responses(
        {
            400: "The request's change type is unknown.",
            404: "No such change request, or its vendor is gone.",
            409: "The request is already resolved, or what it would change has moved since.",
        }
    ),
)
async def approve_change_request(
    request_id: uuid.UUID,
    body: VendorChangeReviewRequest | None = None,
    db: AsyncSession = Depends(get_tenant_db),
    org: Organization = Depends(get_tenant),
    # The BEC / bank-redirect fraud gate. SoD-splittable from payment.execute so
    # the person who can redirect where money goes can't also send it. Defaults
    # to admin/ap_manager (unchanged).
    user: User = Depends(require_permission(PERM_VENDOR_BANK_CHANGE_APPROVE)),
    entity_id: uuid.UUID | None = Depends(get_entity_id),
):
    """Apply the staged change to the vendor and mark the request approved.

    The vendor and then the request are locked `FOR UPDATE`, so two concurrent
    approvals can't both apply the change, and an email approval compares the
    vendor's address with nobody editing it. Re-approving an already-resolved
    request is a 409 — the lock + status check makes the apply exactly-once.
    """
    req, vendor = await _lock_change_request_and_vendor(db, request_id, entity_id)
    # Pending, and not proposed by this approver on either axis — the ONE
    # definition the review queue's `approve_refusal` is read from.
    refusal = change_request_approve_refusal(req, user.id)
    if refusal is not None:
        raise refusal.http()
    # A merge moved the request after the reviewer's page loaded, or while this
    # waited for the vendor: approving would change a vendor they were never
    # shown (decisions §889, §917). Both rows are locked, so no merge can move it
    # between this check and the apply.
    if req.vendor_id != vendor.id or (
        body and body.vendor_id is not None and body.vendor_id != req.vendor_id
    ):
        raise ActionRefusal(
            CHANGE_REQUEST_VENDOR_MERGED,
            "This request has moved to another vendor, because the vendor it was on was "
            "merged. Check which vendor it would change now, then decide again.",
            status.HTTP_409_CONFLICT,
            coded=True,
        ).http()

    return await _apply_approved_change(db, org, user, req, vendor, body)


# An `email` request whose staged-against address is no longer the vendor's
# (decisions §639). Raised at apply, not by `change_request_approve_refusal`,
# because it reads the vendor row the refusal function does not load.
CHANGE_REQUEST_EMAIL_CHANGED = "vendor_change_email_changed"
# The request sits on another vendor than the one the reviewer was shown.
CHANGE_REQUEST_VENDOR_MERGED = "vendor_change_vendor_merged"


async def _apply_approved_change(db, org, user, req, vendor, body):
    """Apply an approval that has passed :func:`change_request_approve_refusal`."""

    last4: str | None = None
    # Email changes are recorded by DOMAIN, before and after — the mailbox is
    # personal data and stays out of the trail.
    email_domains: dict[str, str | None] = {}
    if req.change_type == "bank_details":
        incoming = (req.proposed_value or {}).get("bank_details") or {}
        # Re-validate the routing coordinates at the point they are APPLIED.
        # This is the single chokepoint every staged bank change passes through
        # — AP-initiated (`POST /{id}/bank-change`, already validated by
        # `VendorBankChangeRequest`) and supplier-portal-submitted alike — so a
        # malformed ABA that reached staging through a route with a looser
        # schema fails loudly here instead of being written onto the vendor and
        # surfacing days later as a returned payment. The message names the
        # field only, never the number.
        try:
            validate_bank_routing_fields(incoming)
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        account = str(incoming.get("account_number") or "")
        last4 = account[-4:] if len(account) >= 4 else None
        vendor.bank_details = _merge_bank_details(vendor.bank_details, incoming)
    elif req.change_type == "tax_id":
        new_tax = str((req.proposed_value or {}).get("tax_id") or "")
        # Backstop for a request staged before the portal refused masks: a
        # mask is never written as the TIN. The exact mask of the TIN on file
        # changes nothing; any other is the coded 422 `tax_id_masked`, raised
        # before anything on the vendor or the request moves (decisions §655).
        is_echo, _ = resolve_masked_tax_id(vendor.tax_id, new_tax)
        if not is_echo:
            last4 = new_tax[-4:] if len(new_tax) >= 4 else None
            # A re-keyed tax ID invalidates any prior TIN verification.
            rekey_tax_id(vendor, new_tax)
    elif req.change_type == "email":
        # The supplier-portal contact email: where the one-time card reveal
        # link and supplier notices go (`api/portal.update_my_company` stages
        # it). Validated at staging; a value the erasure path cleared never
        # reaches here, because erasure closes a pending request as rejected.
        proposed = req.proposed_value or {}
        if "email" not in proposed:
            raise HTTPException(status_code=422, detail="Change request has no proposed email")
        # Re-validated where it is APPLIED, as a bank change's routing number
        # is: this is the one chokepoint, whatever staged the row.
        if proposed["email"] is not None and not looks_like_email(proposed["email"]):
            raise HTTPException(status_code=422, detail="email is not a valid email address")
        # The request replaces the address it was staged against. If that has
        # changed since (an AP edit while it waited), approving would silently
        # overwrite an address someone else has since confirmed, and the
        # audit's old_domain would hide the order. Refuse; reject and re-stage.
        current = normalize_email(vendor.email) if vendor.email else None
        if "from_email" in proposed and proposed["from_email"] != current:
            raise ActionRefusal(
                CHANGE_REQUEST_EMAIL_CHANGED,
                "The vendor's email has changed since this request was made. Reject it "
                "and ask whoever requested it to request the change again.",
                status.HTTP_409_CONFLICT,
                coded=True,
            ).http()
        email_domains = {
            "old_domain": email_domain(vendor.email),
            "new_domain": email_domain(proposed["email"]),
        }
        if proposed.get("source") == "erp_sync":
            # Written on a person's approval, and still the ERP's address.
            record_write(
                vendor,
                proposed.get("realm") or vendor.erp_link_realm,
                {"email": proposed["email"]},
            )
        vendor.email = proposed["email"]
    else:
        raise HTTPException(status_code=400, detail="Unknown change type")

    req.status = "approved"
    # Which vendor this changed, for good: a later merge moves the request
    # (decisions §917).
    req.applied_to_vendor_id = vendor.id
    req.reviewed_by_user_id = user.id
    req.reviewed_at = datetime.now(UTC)
    if body and body.review_note:
        req.review_note = body.review_note
    if body and body.supplier_message and body.supplier_message.strip():
        req.supplier_message = body.supplier_message.strip()
    await db.flush()

    await dispatch_audit(
        db,
        correlation_id=uuid.uuid4(),
        organization_id=org.id,
        actor_id=user.id,
        action=f"vendor.{req.change_type}_change_approved",
        entity_type="vendor",
        entity_id=vendor.id,
        # PII guard: never log the value — only a last-4 + the request id.
        details={
            "request_id": str(req.id),
            "change_type": req.change_type,
            "last4": last4,
            **_raised_for_detail(req),
            **email_domains,
        },
    )

    # BEC gate: a bank-detail change silently re-points where money goes. After
    # applying it, (a) re-screen the vendor against sanctions/KYC with the new
    # coordinates, and (b) raise a fraud_flag exception on every approved,
    # unpaid invoice for this vendor — so the next payment run, and the next ERP
    # push, get a human second look before money leaves. Without this the queue
    # shows nothing and a phished/insider approval lands the redirect with no
    # operational signal.
    if req.change_type == "bank_details":
        await _screen_best_effort(
            db,
            vendor=vendor,
            org=org,
            org_id=org.id,
            check_type="bank_change",
            actor_id=user.id,
        )
        await _flag_payable_invoices_for_bank_change(db, vendor=vendor, actor_id=user.id)
    elif req.change_type == "tax_id":
        # `tax_id` is in `_IDENTITY_FIELDS` and the adapters screen on it, so it
        # owes the same re-screen `update_vendor` gives an AP edit of the field.
        # Without this, the supplier-driven route was the one way to re-key a
        # vendor's identity with no sanctions check behind it.
        await _screen_best_effort(
            db,
            vendor=vendor,
            org=org,
            org_id=org.id,
            check_type="tax_id_change",
            actor_id=user.id,
        )

    # The supplier who asked is told it took effect (sent after the commit).
    await notify_vendor_of_change_request_outcome(db, org=org, req=req)
    await db.commit()
    await db.refresh(req)
    names = await _change_request_vendor_names(db, [req])
    return VendorChangeRequestResponse.from_db(req, names=names, reveal=True)


@router.post(
    "/change-requests/{request_id}/reject",
    response_model=VendorChangeRequestResponse,
    responses=refusal_responses(
        {404: "No such change request.", 409: "The request is already resolved."}
    ),
)
async def reject_change_request(
    request_id: uuid.UUID,
    body: VendorChangeReviewRequest | None = None,
    db: AsyncSession = Depends(get_tenant_db),
    org: Organization = Depends(get_tenant),
    # Deliberately NOT `require_permission(PERM_VENDOR_BANK_CHANGE_APPROVE)`,
    # even though this route's role set is identical to approve's
    # (admin/ap_manager) and it superficially looks like the "other half" of
    # the same review decision. Reject never touches the vendor row — it
    # can't redirect a payment, so it isn't the fraud-sensitive action
    # `vendor.bank_change.approve` exists to gate — and it deliberately skips
    # approve's proposer-can't-be-reviewer segregation check for the same
    # reason. Gating it on the approve permission would force a split-duty
    # org to hand out the money-authorizing permission just so someone could
    # decline an obviously-bad request. See docs/authentication.md §
    # "Approve and reject are not always the same role set", and this page's
    # own top-of-file comment (frontend/src/routes/vendors/change-requests/
    # +page.svelte), which documents this exact split.
    user: User = Depends(require_roles(ROLE_ADMIN, ROLE_AP_MANAGER)),
    entity_id: uuid.UUID | None = Depends(get_entity_id),
):
    """Mark the request rejected without ever touching the vendor row."""
    req = await _get_scoped_change_request_for_update(db, request_id, entity_id)
    if req.status != "pending":
        raise HTTPException(status_code=409, detail="Change request already resolved")

    email_domains: dict[str, str | None] = {}
    if req.change_type == "email":
        current = (
            await db.execute(select(Vendor.email).where(Vendor.id == req.vendor_id))
        ).scalar_one_or_none()
        email_domains = {
            "old_domain": email_domain(current),
            "new_domain": email_domain((req.proposed_value or {}).get("email")),
        }

    req.status = "rejected"
    req.reviewed_by_user_id = user.id
    req.reviewed_at = datetime.now(UTC)
    if body and body.review_note:
        req.review_note = body.review_note
    if body and body.supplier_message and body.supplier_message.strip():
        req.supplier_message = body.supplier_message.strip()
    await db.flush()

    await dispatch_audit(
        db,
        correlation_id=uuid.uuid4(),
        organization_id=org.id,
        actor_id=user.id,
        action=f"vendor.{req.change_type}_change_rejected",
        entity_type="vendor",
        entity_id=req.vendor_id,
        details={
            "request_id": str(req.id),
            "change_type": req.change_type,
            **_raised_for_detail(req),
            **email_domains,
        },
    )
    # Without this a rejected request was invisible to the supplier who made it:
    # the pending banner just disappeared. Sent after the commit, with the
    # supplier message (never the internal review note).
    await notify_vendor_of_change_request_outcome(db, org=org, req=req)
    await db.commit()
    await db.refresh(req)
    names = await _change_request_vendor_names(db, [req])
    return VendorChangeRequestResponse.from_db(req, names=names, reveal=True)

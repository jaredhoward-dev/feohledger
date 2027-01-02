"""Workflow action endpoints — upload, review, ERP, and read endpoints."""

import uuid
from decimal import Decimal

from fastapi import APIRouter, Depends, File, HTTPException, Response, UploadFile, status
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import (
    ROLE_ADMIN,
    ROLE_AP_MANAGER,
    ROLE_CFO,
    get_current_user,
    get_org_id,
    require_permission,
    require_roles,
)
from app.api.file_proxy import serve_owned_file
from app.api.invoice_entry import (
    INVOICE_ENTRY_ROLES,
    INVOICE_ENTRY_WINDOW_CLOSED,
    INVOICE_MANAGE_ROLES,
    edit_financials_refusal,
    entry_window_refusal,
    in_entry_window,
    is_entry_only,
    manage_file_refusal,
    missing_required_fields,
    refuse_entry_only_outside_window,
    stamp_entry_editor,
    was_ever_approved,
)
from app.api.invoice_version import ApprovedVersion, ReviewStateSeen
from app.api.openapi_refusals import refusal_responses
from app.api.permissions import PERM_INVOICE_APPROVE, PERM_PAYMENT_VOID
from app.api.refusals import coded_refusal, refuse_places_beyond
from app.database import get_control_db
from app.models.invoice import Invoice, InvoiceExtractionResult, InvoiceStatus
from app.models.organization import Organization
from app.models.user import User
from app.models.workflow import AuditLog, WorkflowInstance, WorkflowStep
from app.schemas.invoice import AssignReviewerResponse, InvoiceResponse
from app.schemas.money import json_money_string
from app.schemas.workflow import (
    ApproveRequest,
    AssignReviewerRequest,
    AuditLogEntryResponse,
    RecallApprovalRequest,
    RejectRequest,
    WorkflowInstanceResponse,
)
from app.services import paid_invoice_freeze
from app.services import review as review_svc
from app.services.approval_steps_repair import (
    audit_restored_steps,
    put_back_replaced_steps,
    replace_steps_verdicts,
    steps_were_replaced,
)
from app.services.erp_send import schedule_auto_send, start_erp_send
from app.services.extraction_dispatch import dispatch_extraction, queue_extraction
from app.services.invoice_warnings import (
    po_match_hold_refusal,
    refresh_document_duplicate,
    refresh_warnings,
    reraise_holds_cleared_by_an_approver,
)
from app.services.memberships import load_member
from app.services.outside_answers import (
    NOTHING_ASKED,
    OutsideAnswers,
    settle,
    with_outside_answers,
)
from app.services.storage import upload_invoice_file, upload_refusal_detail
from app.services.workflow_approvers import naming_approvers
from app.services.workflow_engine import (
    advance_workflow,
    create_workflow_instance,
    create_workflow_step,
    ensure_workflow_instance,
    get_invoice_for_update,
    get_step_config,
    get_workflow_instance,
    is_step_enabled,
    open_review_step,
    transition_invoice,
)
from app.tenant import (
    ensure_in_entity_scope,
    get_entity_id,
    get_tenant,
    get_tenant_db,
    get_write_entity_id,
)

router = APIRouter(prefix="/invoices", tags=["workflow"])

#: `POST /invoices/{id}/complete` refused for blank required fields; `fields`
#: names them (`vendor` / `invoice_number` / `amount`).
INVOICE_REQUIRED_FIELDS_MISSING = "invoice_required_fields_missing"

#: `POST /invoices/{id}/complete` on an invoice that is neither `new` nor
#: `approved` — the only two statuses it advances. ``params.status``.
INVOICE_NOT_COMPLETABLE = "invoice_not_completable"

_COMPLETABLE_STATUSES = frozenset({InvoiceStatus.new, InvoiceStatus.approved})


def complete_status_refusal(invoice: Invoice) -> dict | None:
    """The coded 409 for `/complete` from a status it does not advance.

    `/complete` is the modal's Submit / Send to ERP / Mark Complete, and its
    four outcomes start from `new` or `approved`. Every other status used to
    fall through to `→ done`, so `sent_to_erp`, `posted_in_erp` and `paid`
    could be closed by this door although the modal never offered it there —
    `posted_in_erp → done` skipping the payment. `POST /bulk/status → done`
    asks it too, through :func:`close_refusals` (decisions §357).
    """
    if invoice.status in _COMPLETABLE_STATUSES:
        return None
    return coded_refusal(
        INVOICE_NOT_COMPLETABLE,
        "Only a new or approved invoice can be submitted or completed.",
        status=invoice.status.value,
    )


#: Closing an invoice to `done` refused because one of our rails is already
#: paying it (decisions §357). ``params.claim`` is ``payment`` / ``virtual_card``
#: (`services/erp_export_gate.CLAIM_*`).
INVOICE_NOT_RESUBMITTABLE = "invoice_not_resubmittable"


def resubmit_refusal(user: User, invoice: Invoice) -> dict | None:
    """What `POST /{id}/resubmit` would answer ``user`` for ``invoice``: the
    route's role list, then the status (only a `rejected` invoice goes back to
    review), then the entry window — the door's own order, so
    ``GET /review-actions``' ``resubmit`` verdict cannot disagree with it.
    Status before the window: a clerk looking at an approved invoice is told
    nothing about a resubmit that was never on offer."""
    from app.api.deps import holds_any_role
    from app.api.refusals import role_not_permitted

    if not holds_any_role(user, INVOICE_ENTRY_ROLES):
        return role_not_permitted()
    if invoice.status is not InvoiceStatus.rejected:
        return coded_refusal(
            INVOICE_NOT_RESUBMITTABLE,
            "Only a rejected invoice can be resubmitted for review.",
            status=invoice.status.value,
        )
    return entry_window_refusal(user, invoice)


PAYMENT_BLOCKS_COMPLETION = "payment_blocks_completion"

_CLAIM_BLOCKS_COMPLETION_MESSAGES = {
    "payment": (
        "FeohLedger is already paying this invoice: it has a live payment. Cancel its "
        "payment run or void the payment before closing the invoice."
    ),
    "virtual_card": (
        "A virtual card has been issued to pay this invoice. Cancel the card before "
        "closing the invoice."
    ),
}


def claim_close_refusal(claim: str) -> dict:
    """The coded 409 for closing an invoice one of our rails holds."""
    return coded_refusal(
        PAYMENT_BLOCKS_COMPLETION, _CLAIM_BLOCKS_COMPLETION_MESSAGES[claim], claim=claim
    )


async def close_refusals(db: AsyncSession, invoices) -> dict[uuid.UUID, dict]:
    """Why each of ``invoices`` may not be closed to `done` now → its coded
    refusal; an invoice that may be closed is absent.

    The one rule both doors that close an invoice by hand ask:
    `POST /{id}/complete` (where its outcome is `done`) and
    `POST /bulk/status → done`. First the source status
    (:func:`complete_status_refusal`: only `new` and `approved`), then a live
    claim — a payment not voided / failed / cancelled, or a card not
    cancelled, read by `erp_export_gate.live_claims` through the rails' own
    predicates. A staged or exported run, and a minted card, all leave the
    invoice `approved`; closing it then takes it out of the payable set while
    our rail still pays it, and from `done` nothing can void the claim back
    onto the queue. Call it on rows locked for update, as both doors do: the
    run builder and the card mint lock the invoice too, so no claim lands
    between this read and the transition.
    """
    refusals: dict[uuid.UUID, dict] = {}
    candidates = []
    for invoice in invoices:
        refused = complete_status_refusal(invoice)
        if refused is not None:
            refusals[invoice.id] = refused
        else:
            candidates.append(invoice.id)
    from app.services.erp_export_gate import live_claims

    for invoice_id, claim in (await live_claims(db, candidates)).items():
        refusals[invoice_id] = claim_close_refusal(claim)
    return refusals


async def approval_applies(db: AsyncSession, org_id: uuid.UUID, invoice: Invoice) -> bool:
    """Whether `/complete` must send ``invoice`` to a person for approval: its
    frozen workflow has an approval step, or it was approved once before,
    whatever the workflow says (decisions §379).

    A once-approved invoice reaches approval again only through a human
    approval at `ready_for_review`. The engine keeps it out of `new` since §379
    (`workflow_engine._refuse_outside_the_recall`), so this reads only a row
    that got to draft with its stamp before that rule. For one, `/complete`
    submits it for review instead of closing it unapproved (`new → done`, which
    the engine refuses for it too), and the amount floor stays off (the door's
    own check, since the floor stamps the row before its transition)."""
    if was_ever_approved(invoice):
        return True
    return await is_step_enabled(db, org_id, "approval", invoice_id=invoice.id)


def _completes_to_done(invoice: Invoice, *, approval_enabled: bool, erp_enabled: bool) -> bool:
    """Whether `/complete` on this (completable) invoice closes it to `done`:
    a `new` one with no approval step, or an `approved` one with no ERP step.
    The other two outcomes submit for review or start the ERP send."""
    if invoice.status == InvoiceStatus.new:
        return not approval_enabled
    return invoice.status == InvoiceStatus.approved and not erp_enabled


def complete_entry_refusal(user: User, invoice: Invoice, *, approval_enabled: bool) -> dict | None:
    """The coded 403 for an entry-only caller past submit-for-review.

    An entry-only caller (an AP clerk) may take only one of `/complete`'s
    outcomes: submitting a `new` invoice, inside the entry window, where the
    workflow has an approval step.
    """
    if not is_entry_only(user):
        return None
    if invoice.status == InvoiceStatus.new and approval_enabled and in_entry_window(invoice):
        return None
    return coded_refusal(
        INVOICE_ENTRY_WINDOW_CLOSED,
        "AP clerks can submit a new invoice for review; completing it is an AP manager's step.",
        status=invoice.status.value,
    )


async def workflow_action_refusals(
    db: AsyncSession,
    invoice: Invoice,
    *,
    actor: User,
    org: Organization,
    control_db: AsyncSession,
) -> dict[str, dict | None]:
    """What `POST /complete`, `/send-to-erp` and `/retry-erp` would answer
    ``actor`` for ``invoice`` right now — each the coded refusal, or None.

    Built from the gates those doors raise from, in their order: the route's
    role list (``holds_any_role``, the predicate ``require_roles`` enforces),
    :func:`complete_status_refusal`, :func:`complete_entry_refusal`, then,
    where `/complete` closes the invoice, :func:`close_refusals`' live-claim
    check, and for the pushes ``erp_send.erp_send_refusal`` (plan, status,
    export gate).
    Reads only. Not covered: `/complete`'s required-fields check, which judges
    what the reader types into the form before the pre-save, and the
    ``refresh_warnings`` it runs, which can open a duplicate the POST then
    refuses on.
    """
    from app.api.deps import holds_any_role
    from app.api.refusals import role_not_permitted
    from app.services.erp_send import erp_send_refusal

    async def push(retry: bool) -> dict | None:
        # `/send-to-erp` and `/retry-erp`: `require_roles(admin, ap_manager, cfo)`.
        if not holds_any_role(actor, INVOICE_MANAGE_ROLES):
            return role_not_permitted()
        return await erp_send_refusal(
            db,
            invoice,
            org_id=org.id,
            org_settings=org.settings,
            control_db=control_db,
            retry=retry,
        )

    send_to_erp = await push(retry=False)
    retry_erp = await push(retry=True)

    complete: dict | None
    if not holds_any_role(actor, INVOICE_ENTRY_ROLES):
        complete = role_not_permitted()
    else:
        complete = complete_status_refusal(invoice)
        if complete is None:
            approval_enabled = await approval_applies(db, org.id, invoice)
            complete = complete_entry_refusal(actor, invoice, approval_enabled=approval_enabled)
            if complete is None:
                erp_enabled = await is_step_enabled(db, org.id, "erp_export", invoice_id=invoice.id)
                if invoice.status == InvoiceStatus.approved and erp_enabled:
                    # `/complete` on an approved invoice with the ERP step IS
                    # the send, through the same `start_erp_send`; the entry
                    # gate above has already refused anyone without a manage
                    # role, so the send's verdict is this one.
                    complete = send_to_erp
                elif _completes_to_done(
                    invoice, approval_enabled=approval_enabled, erp_enabled=erp_enabled
                ):
                    complete = (await close_refusals(db, [invoice])).get(invoice.id)
    return {"complete": complete, "send_to_erp": send_to_erp, "retry_erp": retry_erp}


# ---------- Stage 1: Upload ----------


@router.post(
    "/upload",
    status_code=status.HTTP_202_ACCEPTED,
    responses=refusal_responses({400: "The file was refused (type, size or content)."}),
)
async def upload_invoice(
    file: UploadFile = File(...),
    db: AsyncSession = Depends(get_tenant_db),
    org: Organization = Depends(get_tenant),
    user: User = Depends(require_roles(*INVOICE_ENTRY_ROLES)),
    org_id: uuid.UUID = Depends(get_org_id),
    entity_id: uuid.UUID = Depends(get_write_entity_id),
):
    """Upload an invoice file, create the invoice, and optionally trigger extraction."""
    try:
        # Create invoice with blank fields, under the selected (or default) entity.
        invoice = Invoice(
            invoice_number="",
            vendor_name="",
            description="",
            amount=Decimal("0"),
            # Unknown until extraction reads the document, and unknown after it
            # if the document names none: never a guessed USD (§473).
            currency=None,
            status=InvoiceStatus.new,
            organization_id=org_id,
            entity_id=entity_id,
            uploaded_by_id=user.id,
        )
        db.add(invoice)
        await db.flush()

        # Upload file to S3
        file_key, file_url, file_sha256 = await upload_invoice_file(org_id, invoice.id, file)
        invoice.file_key = file_key
        invoice.file_url = file_url
        invoice.file_sha256 = file_sha256

        # Create workflow instance
        instance = await create_workflow_instance(db, invoice)

        # Check if extraction is enabled — read the snapshot `create_workflow_instance`
        # just froze onto THIS invoice, never the live definition. Resolving the
        # definition a second time can disagree with the frozen one (breaking the
        # frozen-snapshot invariant, decisions §13) and, worse,
        # `get_or_create_workflow_definition` INSERTs a definition when it finds
        # none — inside the upload transaction. Every sibling call in this file
        # passes `invoice_id`.
        extraction_enabled = await is_step_enabled(db, org_id, "extraction", invoice_id=invoice.id)
        print(f"[upload] Invoice {invoice.id} created, extraction_enabled={extraction_enabled}")

        if extraction_enabled:
            # The file alone can already say it is a second copy of a stored
            # document (sandbox journey F05, decisions §772); the read's own
            # refresh rebuilds the full set afterwards.
            await refresh_document_duplicate(db, invoice, org_settings=org.settings)
            # Transition new → pending and trigger extraction
            await transition_invoice(
                db,
                invoice,
                InvoiceStatus.pending,
                actor_id=user.id,
                action_name="invoice.uploaded",
                details={"filename": file.filename, "content_type": file.content_type},
            )
            await create_workflow_step(db, instance, "upload")
            # An entry-only caller's upload never auto-approves: the
            # unattended confidence / amount gates would otherwise approve a
            # document they chose with no second person involved
            # (`api/invoice_entry.py`). It lands back in draft, inside their
            # entry window, so they can correct the read and submit it
            # (decisions §667).
            entry_only = is_entry_only(user)
            read_options = {"suppress_auto_approve": entry_only, "land_in_draft": entry_only}
            await queue_extraction(db, invoice, user.id, **read_options)
            await db.commit()
            await db.refresh(invoice)

            print(f"[upload] Dispatching extraction for invoice {invoice.id}")
            await dispatch_extraction(invoice.id, org_id, user.id, **read_options)
            print(f"[upload] Extraction dispatched for invoice {invoice.id}")

            # Log that extraction was dispatched
            from app.services.audit_dispatch import dispatch_audit

            await dispatch_audit(
                db,
                correlation_id=invoice.correlation_id,
                organization_id=org_id,
                actor_id=user.id,
                action="invoice.extraction_dispatched",
                entity_type="invoice",
                entity_id=invoice.id,
                details={"trigger": "auto_on_upload", "filename": file.filename},
            )

            return {
                "id": str(invoice.id),
                "correlation_id": str(invoice.correlation_id),
                "status": invoice.status.value,
                "message": "Invoice uploaded. Extraction in progress.",
            }
        else:
            # No extraction — leave as new for manual entry
            await create_workflow_step(db, instance, "upload")
            # No vendor link and no currency yet, so neither the anomaly rule
            # nor the reporting amount has anything to ask outside; handing in
            # no answers keeps it that way (decisions §977).
            await refresh_warnings(db, invoice, org_settings=org.settings, ahead=NOTHING_ASKED)
            await db.commit()
            await db.refresh(invoice)

            return {
                "id": str(invoice.id),
                "correlation_id": str(invoice.correlation_id),
                "status": invoice.status.value,
                "message": "Invoice uploaded. Ready for manual entry.",
            }

    except ValueError as exc:
        raise HTTPException(status_code=400, detail=upload_refusal_detail(exc))


@router.post(
    "/{invoice_id}/extract",
    responses=refusal_responses(
        {
            400: "The invoice has no file to read.",
            404: "No such invoice.",
            409: "The invoice's status does not allow a read, or it has already been approved.",
        }
    ),
)
async def trigger_extraction(
    invoice_id: uuid.UUID,
    db: AsyncSession = Depends(get_tenant_db),
    user: User = Depends(require_roles(*INVOICE_ENTRY_ROLES)),
    org_id: uuid.UUID = Depends(get_org_id),
    entity_id: uuid.UUID | None = Depends(get_entity_id),
):
    """Manually trigger or re-trigger extraction on an invoice.

    Works on invoices in 'new' or 'failed' status that have a file attached.
    """
    await ensure_in_entity_scope(db, Invoice, invoice_id, entity_id, detail="Invoice not found")
    invoice = await get_invoice_for_update(db, invoice_id)
    # An approved invoice whose ERP push failed is `failed` too; re-extracting
    # it would rewrite signed-off fields, so a clerk is held to the entry window.
    refuse_entry_only_outside_window(user, invoice)

    if invoice.status not in (InvoiceStatus.new, InvoiceStatus.failed):
        raise HTTPException(
            status_code=409,
            detail=(
                f"Cannot extract from '{invoice.status.value}' status. Must be 'new' or 'failed'."
            ),
        )
    # The same holds for everyone, not only clerks: an approved invoice whose
    # ERP push failed is `failed`, and re-reading its document would rewrite
    # the vendor, amount and lines an approver signed while `approved_by`
    # still names them. The remedy for a failed push is Retry ERP.
    if was_ever_approved(invoice):
        raise HTTPException(
            status_code=409,
            detail=(
                "This invoice has already been approved, so its document can't be read "
                "again. Retry the ERP push, or recall its approval to correct it."
            ),
        )

    if not invoice.file_key:
        raise HTTPException(
            status_code=400, detail="No file attached to this invoice. Upload a file first."
        )

    # Re-extraction rewrites the vendor, amount, dates and lines: a content
    # change by whoever asked for it.
    stamp_entry_editor(user, invoice)
    # Transition to pending
    await transition_invoice(
        db,
        invoice,
        InvoiceStatus.pending,
        actor_id=user.id,
        action_name="invoice.extraction_triggered",
        details={"manual": True},
    )
    from app.services.extraction_dispatch import dispatch_extraction, queue_extraction

    # Same as upload: a clerk may have just attached or swapped the document,
    # so their extraction never auto-approves, and it lands back in draft for
    # them to check and submit (decisions §667).
    entry_only = is_entry_only(user)
    read_options = {"suppress_auto_approve": entry_only, "land_in_draft": entry_only}
    await queue_extraction(db, invoice, user.id, **read_options)
    await db.commit()
    await db.refresh(invoice)
    await dispatch_extraction(invoice.id, org_id, user.id, **read_options)

    return {
        "id": str(invoice.id),
        "status": invoice.status.value,
        "message": "Extraction triggered. Fields will be populated shortly.",
    }


@router.post(
    "/{invoice_id}/reset-extraction",
    responses=refusal_responses(
        {404: "No such invoice.", 409: "The invoice is not waiting for a read."}
    ),
)
async def reset_extraction(
    invoice_id: uuid.UUID,
    db: AsyncSession = Depends(get_tenant_db),
    user: User = Depends(require_roles(*INVOICE_ENTRY_ROLES)),
    org_id: uuid.UUID = Depends(get_org_id),
    entity_id: uuid.UUID | None = Depends(get_entity_id),
):
    """Reset a stuck extraction — moves invoice from 'pending' back to 'new'."""
    await ensure_in_entity_scope(db, Invoice, invoice_id, entity_id, detail="Invoice not found")
    invoice = await get_invoice_for_update(db, invoice_id)
    refuse_entry_only_outside_window(user, invoice)

    if invoice.status != InvoiceStatus.pending:
        raise HTTPException(
            status_code=409,
            detail=f"Can only reset from 'pending' status, not '{invoice.status.value}'.",
        )

    await transition_invoice(
        db,
        invoice,
        InvoiceStatus.failed,
        actor_id=user.id,
        action_name="invoice.extraction_reset",
        details={"reason": "Manual reset — extraction stuck or failed silently"},
    )
    await db.commit()
    await db.refresh(invoice)

    return {
        "id": str(invoice.id),
        "status": invoice.status.value,
        "message": "Extraction reset. You can re-extract or edit manually.",
    }


# ---------- Stage 2: Review ----------


@router.post(
    "/{invoice_id}/assign",
    response_model=AssignReviewerResponse,
    responses=refusal_responses(
        {
            404: "No such invoice or reviewer.",
            409: "The invoice is not in review, or this person cannot approve it.",
        }
    ),
)
async def assign_reviewer(
    invoice_id: uuid.UUID,
    body: AssignReviewerRequest,
    db: AsyncSession = Depends(get_tenant_db),
    control_db: AsyncSession = Depends(get_control_db),
    org: Organization = Depends(get_tenant),
    user: User = Depends(require_roles(ROLE_ADMIN, ROLE_AP_MANAGER)),
    entity_id: uuid.UUID | None = Depends(get_entity_id),
):
    """Assign the invoice for review. An out-of-office reviewer's assignment goes
    to their delegate when ``review.assign_reviewer`` finds the delegate
    eligible today and able to clear this invoice; otherwise the named
    reviewer keeps it (decisions §511)."""
    await ensure_in_entity_scope(db, Invoice, invoice_id, entity_id, detail="Invoice not found")
    invoice = await get_invoice_for_update(db, invoice_id)
    if invoice.status != InvoiceStatus.ready_for_review:
        raise HTTPException(
            status_code=409, detail="Invoice must be in 'ready_for_review' to assign a reviewer"
        )

    try:
        reviewer_id = uuid.UUID(body.user_id)
    except (TypeError, ValueError) as exc:
        # Attacker-controlled input; a validation error, never a bare 500.
        raise HTTPException(status_code=422, detail="`user_id` must be a UUID.") from exc

    # Scope the reviewer to the CALLER'S OWN org, at the data layer.
    #
    # `users` is control-plane, so an unscoped `WHERE id = :id` reaches every
    # tenant's accounts: an admin/ap_manager of tenant A could stamp tenant B's
    # user onto `Invoice.assigned_to_id`, and `review.assign_reviewer` then
    # dispatched the `invoice_assigned` notification to them — an email carrying
    # tenant A's invoice number, vendor and amount to somebody in another
    # tenant. The invoice was also left owned by an account that can never open
    # it (`get_tenant`'s org-claim cross-check refuses them, and the email
    # approval link's `_load_reviewer` rejects a wrong-org actor), so it sat in
    # the queue owned by nobody.
    #
    # `is_active` is part of the same guard for the second reason: a
    # deactivated reviewer is the identical quiet failure — this is exactly what
    # `POST /api/auth/delegation` and `POST /api/exceptions/{id}/assign` already
    # check for, and `GET /api/invoices/assignable-reviewers` (this endpoint's
    # own picker) only ever offers active same-org users. Same opaque 404 for
    # "another tenant's user", "deactivated" and "no such user", so the response
    # can't enumerate accounts across tenants.
    #
    # "Same org" is an active MEMBERSHIP of the workspace the caller acts in
    # (#614 Phase 2, decisions §698), not the reviewer's home workspace.
    reviewer = await load_member(control_db, reviewer_id, user.workspace_id)
    if not reviewer or not reviewer.is_active:
        raise HTTPException(status_code=404, detail="Reviewer not found")

    # `review.assign_reviewer` refuses (409 `review_assignee_segregated`) a
    # reviewer the approval door refuses for who they are (issue #804).
    notified = await review_svc.assign_reviewer(
        db,
        invoice,
        actor_id=user.id,
        reviewer_id=reviewer_id,
        reviewer_name=reviewer.full_name,
        control_db=control_db,
        org_settings=org.settings,
    )
    return AssignReviewerResponse.from_assignment(invoice, notified=notified)


@router.get("/{invoice_id}/review-actions", responses=refusal_responses({404: "No such invoice."}))
async def review_actions(
    invoice_id: uuid.UUID,
    db: AsyncSession = Depends(get_tenant_db),
    org: Organization = Depends(get_tenant),
    user: User = Depends(get_current_user),
    entity_id: uuid.UUID | None = Depends(get_entity_id),
    control_db: AsyncSession = Depends(get_control_db),
):
    """Would each of the invoice modal's workflow actions accept the CALLER
    on this invoice right now? ``{"approve", "reject", "complete",
    "send_to_erp", "retry_erp", "resubmit", "manage_file", "edit_financials",
    "edit_amounts", "edit_payee", "recall_approval", "void_erp"}``
    — each ``null`` or the coded ``{code, message, params}`` refusal its
    endpoint would answer with: ``review.review_refusals`` runs `/approve` and
    `/reject`'s gates, :func:`workflow_action_refusals` runs `/complete`,
    `/send-to-erp` and `/retry-erp`'s, :func:`resubmit_refusal` `/resubmit`'s,
    ``invoice_entry.manage_file_refusal`` the `/file` routes',
    ``invoice_entry.edit_financials_refusal`` what `PATCH` (on a financial
    field) and `PUT /line-items` would answer (decisions §370, §996),
    ``paid_invoice_freeze.paid_edit_verdicts`` what those doors answer a change
    to the money or payee of an invoice with a payment row (§857, §863), and
    ``review.recall_refusal`` `/recall-approval`'s (decisions §374), and — on a
    failed push that may have left a bill only — ``erp_orphan_lookup_refusal``,
    what ``GET /erp-orphan-bill`` answers before it calls the ERP (§560), and —
    on a push last refused ``erp_bill_key_shared`` only —
    ``erp_bill_confirm_refusal``, what ``GET /erp-bill-confirmation`` and ``POST
    /confirm-erp-bill`` answer before they call the ERP (§587), and
    ``erp_bill_void.invoice_void_refusal`` what ``POST /void-erp`` answers
    before it calls the ERP (§595), and, only on an invoice in review whose own
    steps can't be read, ``replace_steps``, what ``POST
    /replace-approval-steps`` answers (§945). ``recall_needs_new_steps`` is
    ``true``, and no refusal, where an allowed recall leads to that state: an
    admin then has to replace the steps (§1006). The modal offers
    an action exactly when its verdict is ``null`` and states the refusal
    otherwise, so it never restates a rule.

    Any signed-in reader of the invoice may ask: the answer is about the caller
    and names nobody else, and a caller whose role the endpoint turns away gets
    ``role_not_permitted``.
    """
    await ensure_in_entity_scope(db, Invoice, invoice_id, entity_id, detail="Invoice not found")
    invoice = await db.get(Invoice, invoice_id)
    if invoice is None:
        raise HTTPException(status_code=404, detail="Invoice not found")
    review = await review_svc.review_refusals(db, invoice, actor=user, org_settings=org.settings)
    workflow = await workflow_action_refusals(
        db, invoice, actor=user, org=org, control_db=control_db
    )
    # The orphan-bill lookup (decisions §556, §560): present only on a failed
    # push that may have left a bill; the instance is read only for those.
    from app.services import erp_bill_void as ebv

    orphan_instance = (
        await _workflow_instance_locked(db, invoice_id, lock=False)
        if ebv.may_be_orphan(invoice)
        else None
    )
    shared = await ebv.shared_lookup_keys(
        db, org.settings, [invoice] if ebv.orphan_candidate(invoice, orphan_instance) else []
    )
    from app.services import erp_bill_confirm as ebc

    return {
        **review,
        **workflow,
        **ebv.orphan_lookup_verdicts(
            invoice, orphan_instance, user, org.settings, key_shared=invoice.id in shared
        ),
        # The shared-key bill confirmation (decisions §587): present only on a
        # push last refused `erp_bill_key_shared`.
        **ebc.confirm_verdicts(invoice, orphan_instance, user, org.settings),
        "resubmit": resubmit_refusal(user, invoice),
        "manage_file": manage_file_refusal(user, invoice),
        "edit_financials": await edit_financials_refusal(db, user, invoice),
        # The payment freeze (decisions §857, §863): `edit_amounts` (money,
        # line figures, currency) and `edit_payee` (vendor, remittance address,
        # payment method), each null or what the edit doors would answer.
        **await paid_invoice_freeze.paid_edit_verdicts(db, invoice),
        # `recall_approval`, and `recall_needs_new_steps` (decisions §1006).
        **await review_svc.recall_verdicts(db, invoice, actor=user, org_settings=org.settings),
        # `POST /void-erp` (decisions §595): the bill a push left in the ERP,
        # voided from the invoice itself. The adapter's scope is read from its
        # class; nothing is called.
        "void_erp": ebv.invoice_void_refusal(
            invoice, user, void_scope=ebv.bill_void_scope(org.settings)
        ),
        # `POST /replace-approval-steps` (decisions §945): present only while the
        # invoice's own steps are what stops its approval.
        **await replace_steps_verdicts(db, invoice, actor=user, org_settings=org.settings),
    }


@router.post(
    "/{invoice_id}/approve",
    response_model=InvoiceResponse,
    responses=refusal_responses(
        {
            404: "No such invoice.",
            409: "Not in review, changed since the approver loaded it, or held by a control "
            "the approval cannot pass.",
        }
    ),
)
async def approve_invoice(
    invoice_id: uuid.UUID,
    body: ApproveRequest | None = None,
    db: AsyncSession = Depends(get_tenant_db),
    org: Organization = Depends(get_tenant),
    user: User = Depends(require_permission(PERM_INVOICE_APPROVE)),
    entity_id: uuid.UUID | None = Depends(get_entity_id),
):
    """Approve an invoice in review, with optional field corrections.

    Corrections re-run the invoice's checks. An exchange rate or anomaly-model
    answer those need is asked with the row unlocked, and the approval is then
    judged again from the top (decisions §994): 409 ``invoice_stale_approval``
    if the invoice changed meanwhile, 503 ``invoice_checks_unsettled`` if the
    checks never settle.
    """
    corrections = body.model_dump(exclude_unset=True) if body else {}
    # The version the approver loaded, compared under the row lock: an edit
    # that landed after they read the invoice is refused, not signed
    # (`api/invoice_version.py`). A request token, not a correction: popped
    # before `corrections` reaches the review service.
    version = ApprovedVersion(corrections.pop("expected_updated_at", None))
    return await with_outside_answers(
        db,
        org_settings=org.settings,
        edit=lambda ahead: _approve_invoice_locked(
            db,
            invoice_id,
            corrections,
            org=org,
            user=user,
            entity_id=entity_id,
            ahead=ahead,
            version=version,
        ),
    )


async def _approve_invoice_locked(
    db: AsyncSession,
    invoice_id: uuid.UUID,
    corrections: dict,
    *,
    org: Organization,
    user: User,
    entity_id: uuid.UUID | None,
    ahead: OutsideAnswers,
    version: ApprovedVersion,
) -> InvoiceResponse:
    """One attempt at ``POST /{id}/approve``; may be run again from the top."""
    await ensure_in_entity_scope(db, Invoice, invoice_id, entity_id, detail="Invoice not found")
    invoice = await get_invoice_for_update(db, invoice_id)
    # The review stage, as the email / Slack / Teams doors already required:
    # without it this door approved a `new` draft straight past review (the
    # state machine allows `new → approved` for bulk status), which the modal
    # never offered and the verdict below would have had to restate.
    review_svc.refuse_unless_in_review(invoice)
    version.hold(invoice)
    # The body carries no currency: a corrected amount is held to the
    # invoice's own (a KWD correction keeps its fils, a USD one with a third
    # place is a 422), decisions §824.
    refuse_places_beyond((("amount", corrections.get("amount")),), invoice.currency)

    actor_roles = {r.name for r in user.roles} if user.roles else set()
    # `org_settings` is not optional detail on this path — it carries the org's
    # own `fraud_rules` (which rules raise a payment-BLOCKING exception), its
    # `matching` per-vendor/commodity PO tolerances, its `exceptions` routing/SLA
    # map, and the structuring-guard window the threshold gate measures against.
    # Omitting it silently reverted every one of them to the platform default
    # mid-approval: a rule an org had turned off still opened a `fraud_flag` that
    # then refused the payment run, and an approve-with-corrections recomputed
    # `invoice.po_match` at the default 5% tolerance, erasing a stricter rule's
    # `po_mismatch` from the row. `POST /api/invoices/bulk/status` always passed
    # it; the single-invoice endpoint didn't.
    await review_svc.approve_invoice(
        db,
        invoice,
        actor_id=user.id,
        actor_name=user.full_name,
        actor_roles=actor_roles,
        corrections=corrections or None,
        org_settings=org.settings,
        ahead=ahead,
    )
    return InvoiceResponse.from_db(invoice)


@router.post(
    "/{invoice_id}/reject",
    response_model=InvoiceResponse,
    responses=refusal_responses({404: "No such invoice.", 409: "The invoice is not in review."}),
)
async def reject_invoice(
    invoice_id: uuid.UUID,
    body: RejectRequest,
    db: AsyncSession = Depends(get_tenant_db),
    user: User = Depends(require_permission(PERM_INVOICE_APPROVE)),
    entity_id: uuid.UUID | None = Depends(get_entity_id),
):
    await ensure_in_entity_scope(db, Invoice, invoice_id, entity_id, detail="Invoice not found")
    invoice = await get_invoice_for_update(db, invoice_id)
    review_svc.refuse_unless_in_review(invoice)

    await review_svc.reject_invoice(
        db,
        invoice,
        actor_id=user.id,
        actor_name=user.full_name,
        reason=body.reason,
    )
    return InvoiceResponse.from_db(invoice)


@router.post(
    "/{invoice_id}/recall-approval",
    response_model=InvoiceResponse,
    responses=refusal_responses(
        {
            404: "No such invoice.",
            409: "There is no approval to recall, or a payment, a card or a bill in the ERP "
            "holds it.",
        }
    ),
)
async def recall_approval(
    invoice_id: uuid.UUID,
    body: RecallApprovalRequest,
    db: AsyncSession = Depends(get_tenant_db),
    org: Organization = Depends(get_tenant),
    user: User = Depends(require_permission(PERM_INVOICE_APPROVE)),
    entity_id: uuid.UUID | None = Depends(get_entity_id),
):
    """Take back the approval of an `approved` invoice, or of one whose ERP
    push failed after approval, and return it to `ready_for_review` so its
    figures can be corrected and approved again (decisions §374).

    Refused from ``review.recall_refusal`` — the rule ``GET /review-actions``
    serves as ``recall_approval`` — on the locked row: 403 without
    `invoice.approve`; 409
    ``invoice_not_recallable`` from any other status; 409
    ``invoice_recall_in_erp`` when the ERP may hold the bill; 409
    ``invoice_recall_peppol_transmitted`` once the document went out over
    PEPPOL; 409 ``invoice_recall_is_mirror`` / ``invoice_recall_mirror_unsigned``
    / ``invoice_recall_mirror_progressed`` while the invoice is paired
    inter-company (decisions §573); 409
    ``invoice_recall_claimed`` while a live payment or virtual card holds it;
    409 ``invoice_recall_no_approver`` when someone its frozen steps name can no
    longer approve here and nobody else could approve it again (decisions §873);
    409 ``workflow_approval_invalid`` when they hold a value no approval can be
    decided on (§885), unless an admin could replace them with the active
    workflow's once the invoice is back in review (§1006): nobody can approve it
    until one does.
    The permission is the approve and reject doors' (`invoice.approve`), so
    whoever may sign an approval may take one back; the predicate re-reads it
    for the verdict. Writes an `invoice.approval_recalled` audit row; the
    recalled approval's own row and signature are untouched. The recaller joins
    the invoice's segregation set, and the approval chain re-runs from its
    first level. Not money-moving, and a repeat is refused by the status gate.

    An exchange rate or anomaly-model answer the re-run checks need is asked
    with the row and the named accounts unlocked (decisions §977).
    """
    seen = ReviewStateSeen()
    return await with_outside_answers(
        db,
        org_settings=org.settings,
        edit=lambda ahead: _recall_approval_locked(
            db, invoice_id, body, org=org, user=user, entity_id=entity_id, ahead=ahead, seen=seen
        ),
    )


async def _recall_approval_locked(
    db: AsyncSession,
    invoice_id: uuid.UUID,
    body: RecallApprovalRequest,
    *,
    org: Organization,
    user: User,
    entity_id: uuid.UUID | None,
    ahead: OutsideAnswers,
    seen: ReviewStateSeen,
) -> InvoiceResponse:
    """One attempt at ``POST /{id}/recall-approval``; may be run again from the
    top, the steps it names and their accounts' locks included."""
    from app.api.refusals import ROLE_NOT_PERMITTED

    await ensure_in_entity_scope(db, Invoice, invoice_id, entity_id, detail="Invoice not found")
    # Everyone the invoice's steps name stays until this commits: a leave counts
    # no seat on an approved invoice, so one landing between the check and the
    # commit would strand it. The accounts before the invoice, the order a
    # leave takes them in.
    steps = await review_svc.recall_approval_steps(db, invoice_id)
    async with naming_approvers(org.id, steps):
        invoice = await get_invoice_for_update(db, invoice_id)
        refused = await review_svc.recall_refusal(
            db, invoice, actor=user, org_settings=org.settings
        )
        if refused is not None:
            code = (
                status.HTTP_403_FORBIDDEN
                if refused["code"] == ROLE_NOT_PERMITTED
                else status.HTTP_409_CONFLICT
            )
            raise HTTPException(status_code=code, detail=refused)

        # Another approval than the one the first attempt read is not this
        # request's to take back.
        seen.hold(invoice.status, await review_svc.review_round_of(db, invoice))
        # Every refusal is behind us and nothing is written or audited yet. A
        # recall changes nothing the rate or the anomaly rule reads. Leaving
        # the block to ask releases the accounts held above as well.
        ahead = await settle(db, invoice, org_settings=org.settings, known=ahead)

        # The recall counts a new review round on the instance, which is what
        # retires the old round's Approve links (decisions §891).
        await ensure_workflow_instance(db, invoice)
        await review_svc.recall_approval(
            db, invoice, actor_id=user.id, reason=body.reason, org_settings=org.settings
        )
        # The reviewer reads findings for the version in front of them, as
        # after a resubmit.
        await refresh_warnings(db, invoice, org_settings=org.settings, ahead=ahead)
        response = InvoiceResponse.from_db(invoice)
        await db.commit()
    return response


@router.post(
    "/{invoice_id}/resubmit",
    response_model=InvoiceResponse,
    responses=refusal_responses(
        {404: "No such invoice.", 409: "The invoice cannot be submitted for review as it stands."}
    ),
)
async def resubmit_invoice(
    invoice_id: uuid.UUID,
    db: AsyncSession = Depends(get_tenant_db),
    org: Organization = Depends(get_tenant),
    user: User = Depends(require_roles(*INVOICE_ENTRY_ROLES)),
    entity_id: uuid.UUID | None = Depends(get_entity_id),
):
    """Send a `rejected` invoice back to review (the modal's "Resubmit for
    review", and the bulk bar's `rejected → ready_for_review`).

    Refused, in :func:`resubmit_refusal`'s order, with 409
    ``invoice_not_resubmittable`` from any other status and 403
    ``invoice_entry_window_closed`` for an entry-only caller on an invoice that
    was ever approved. Warnings are re-run as the bulk resubmit does, so the
    reviewer reads findings for the version in front of them. An exchange rate
    or anomaly-model answer they need is asked with the row unlocked (decisions
    §977).
    """
    seen = ReviewStateSeen()
    return await with_outside_answers(
        db,
        org_settings=org.settings,
        edit=lambda ahead: _resubmit_invoice_locked(
            db, invoice_id, org=org, user=user, entity_id=entity_id, ahead=ahead, seen=seen
        ),
    )


async def _resubmit_invoice_locked(
    db: AsyncSession,
    invoice_id: uuid.UUID,
    *,
    org: Organization,
    user: User,
    entity_id: uuid.UUID | None,
    ahead: OutsideAnswers,
    seen: ReviewStateSeen,
) -> InvoiceResponse:
    """One attempt at ``POST /{id}/resubmit``; may be run again from the top."""
    await ensure_in_entity_scope(db, Invoice, invoice_id, entity_id, detail="Invoice not found")
    invoice = await get_invoice_for_update(db, invoice_id)
    refused = resubmit_refusal(user, invoice)
    if refused is not None:
        code = (
            status.HTTP_409_CONFLICT
            if refused["code"] == INVOICE_NOT_RESUBMITTABLE
            else status.HTTP_403_FORBIDDEN
        )
        raise HTTPException(status_code=code, detail=refused)

    seen.hold(invoice.status, await review_svc.review_round_of(db, invoice))
    # Both refusals are behind us and the transition's audit row is not written
    # yet. A resubmit changes nothing the rate or the anomaly rule reads.
    ahead = await settle(db, invoice, org_settings=org.settings, known=ahead)

    await review_svc.resubmit_invoice(
        db,
        invoice,
        actor_id=user.id,
    )
    await refresh_warnings(db, invoice, org_settings=org.settings, ahead=ahead)
    return InvoiceResponse.from_db(invoice)


# ---------- Stage 3: ERP ----------


@router.post(
    "/{invoice_id}/send-to-erp",
    status_code=status.HTTP_202_ACCEPTED,
    responses=refusal_responses(
        {
            404: "No such invoice.",
            409: "The invoice's status does not allow sending it, or a flag, a payment, a card"
            " or a void in progress holds it.",
        }
    ),
)
async def send_to_erp(
    invoice_id: uuid.UUID,
    db: AsyncSession = Depends(get_tenant_db),
    user: User = Depends(require_roles(ROLE_ADMIN, ROLE_AP_MANAGER, ROLE_CFO)),
    org_id: uuid.UUID = Depends(get_org_id),
    entity_id: uuid.UUID | None = Depends(get_entity_id),
    org: Organization = Depends(get_tenant),
    control_db: AsyncSession = Depends(get_control_db),
):
    await ensure_in_entity_scope(db, Invoice, invoice_id, entity_id, detail="Invoice not found")
    # The plan gate (a LIVE ERP needs the plan, decisions §258/§281), the row
    # lock, the export gate (an open duplicate / fraud flag, §286), the
    # transition, the commit, then the dispatch — the sequence every push
    # shares, approval's auto-send included (`services/erp_send`, §304). A
    # refusal is a 402 / 409 with the invoice still `approved`.
    invoice = await start_erp_send(
        db,
        org_id=org.id,
        org_settings=org.settings,
        invoice_id=invoice_id,
        actor_id=user.id,
        control_db=control_db,
    )

    return {
        "id": str(invoice.id),
        "correlation_id": str(invoice.correlation_id),
        "status": invoice.status.value,
    }


@router.post(
    "/{invoice_id}/retry-erp",
    status_code=status.HTTP_202_ACCEPTED,
    responses=refusal_responses(
        {
            404: "No such invoice.",
            409: "The invoice's status does not allow sending it, or a flag, a payment, a card"
            " or a void in progress holds it.",
        }
    ),
)
async def retry_erp(
    invoice_id: uuid.UUID,
    db: AsyncSession = Depends(get_tenant_db),
    user: User = Depends(require_roles(ROLE_ADMIN, ROLE_AP_MANAGER, ROLE_CFO)),
    org_id: uuid.UUID = Depends(get_org_id),
    entity_id: uuid.UUID | None = Depends(get_entity_id),
    org: Organization = Depends(get_tenant),
    control_db: AsyncSession = Depends(get_control_db),
):
    await ensure_in_entity_scope(db, Invoice, invoice_id, entity_id, detail="Invoice not found")
    # Same gates as send-to-erp; on a refusal the invoice stays `failed`.
    invoice = await start_erp_send(
        db,
        org_id=org.id,
        org_settings=org.settings,
        invoice_id=invoice_id,
        actor_id=user.id,
        control_db=control_db,
        retry=True,
    )

    return {
        "id": str(invoice.id),
        "correlation_id": str(invoice.correlation_id),
        "status": invoice.status.value,
    }


# ---------- The bill a failed push left in the ERP (decisions §556) ----------


def _found_bill_dict(found) -> dict | None:
    if found is None:
        return None
    return {
        "erp_document_id": found.document_id,
        "erp_document_number": found.document_number,
        "amount": json_money_string(found.amount) if found.amount is not None else None,
        "currency": found.currency,
        "erp_status": found.status.value,
    }


async def _workflow_instance_locked(db: AsyncSession, invoice_id: uuid.UUID, *, lock: bool):
    q = select(WorkflowInstance).where(WorkflowInstance.invoice_id == invoice_id)
    if lock:
        q = q.with_for_update().execution_options(populate_existing=True)
    return (await db.execute(q)).scalar_one_or_none()


@router.get(
    "/{invoice_id}/erp-orphan-bill",
    responses=refusal_responses(
        {
            404: "No such invoice.",
            409: "No failed push to look up, or the ERP cannot be searched for its bill.",
        }
    ),
)
async def lookup_erp_orphan_bill(
    invoice_id: uuid.UUID,
    db: AsyncSession = Depends(get_tenant_db),
    org: Organization = Depends(get_tenant),
    # The void's permission: only someone who may act on the answer spends an
    # ERP call on it (`erp_bill_void.orphan_lookup_refusal`).
    user: User = Depends(require_permission(PERM_PAYMENT_VOID)),
    entity_id: uuid.UUID | None = Depends(get_entity_id),
):
    """Name the bill a failed push may have left in the ERP, by the adapter's
    read-only idempotency lookup (the match its own push uses). Writes nothing
    to the ERP; an append-only row records who looked and what was named.
    ``found: false`` is the ERP's positive answer that it holds no such bill; a
    lookup that cannot finish is 502 ``erp_lookup_failed``, never "none"."""
    from app.services import erp_bill_void as ebv

    await ensure_in_entity_scope(db, Invoice, invoice_id, entity_id, detail="Invoice not found")
    invoice = (await db.execute(select(Invoice).where(Invoice.id == invoice_id))).scalar_one()
    instance = await _workflow_instance_locked(db, invoice_id, lock=False)
    # The verdict `GET /review-actions` and the exception row serve
    # (`erp_orphan_lookup_refusal`, decisions §560), raised from here.
    shared = await ebv.shared_lookup_keys(
        db, org.settings, [invoice] if ebv.orphan_candidate(invoice, instance) else []
    )
    refused = ebv.orphan_lookup_verdict(
        invoice, instance, user, org.settings, key_shared=invoice.id in shared
    )
    if refused is not None:
        code = 403 if refused["code"] == "role_not_permitted" else 409
        raise HTTPException(status_code=code, detail=refused)
    try:
        payload = await ebv.lookup_payload(db, org, invoice)
    except ebv.VoidRefused as refused_:
        raise HTTPException(status_code=refused_.status_code, detail=refused_.detail()) from None
    # No lock is held across the ERP call; end the read transaction first.
    await db.commit()
    try:
        found = await ebv.find_orphan(org, payload)
    except ebv.VoidRefused as refused_:
        raise HTTPException(status_code=refused_.status_code, detail=refused_.detail()) from None
    await ebv.record_lookup(db, invoice, user=user, found=found)
    await db.commit()
    return {
        "invoice_id": str(invoice.id),
        "found": found is not None,
        "bill": _found_bill_dict(found),
    }


class VoidErpOrphanBillRequest(BaseModel):
    """The bill the lookup named, and why it is being voided."""

    erp_document_id: str = Field(..., min_length=1, max_length=255)
    reason: str = Field(..., min_length=1, max_length=500)


@router.post(
    "/{invoice_id}/void-erp-orphan-bill",
    responses=refusal_responses(
        {
            404: "No such invoice.",
            409: "The bill cannot be voided: it is not the one the ERP names, is already paid,"
            " or a payment, a card or another void holds it, or the ERP cannot void it.",
        }
    ),
)
async def void_erp_orphan_bill(
    invoice_id: uuid.UUID,
    body: VoidErpOrphanBillRequest,
    response: Response,
    db: AsyncSession = Depends(get_tenant_db),
    org: Organization = Depends(get_tenant),
    user: User = Depends(require_permission(PERM_PAYMENT_VOID)),
    entity_id: uuid.UUID | None = Depends(get_entity_id),
):
    """Void, in the ERP, the bill a failed push left there, through the flag
    void's own three steps (``services/erp_bill_void``, decisions §545/§556):
    under the invoice and instance locks the refusals and a committed marker;
    with no lock the status read, the lookup run again (the bill must still be
    the one it names) and the void on a positive read; then the locks again to
    record it, or the orphan record. The invoice stays ``failed``. A replay of
    a void of the same bill answers 200 ``replayed: true``; a fresh one 201."""
    from app.services import erp_bill_void as ebv

    await ensure_in_entity_scope(db, Invoice, invoice_id, entity_id, detail="Invoice not found")
    document_id = body.erp_document_id.strip()
    reason = body.reason.strip()
    if not reason or not document_id:
        raise HTTPException(status_code=422, detail="A reason and the bill are required")

    async def _lock():
        inv = await get_invoice_for_update(db, invoice_id, refresh=True)
        return inv, await _workflow_instance_locked(db, invoice_id, lock=True)

    # The payload is read before any lock: it opens the ERP credentials.
    unlocked = (await db.execute(select(Invoice).where(Invoice.id == invoice_id))).scalar_one()
    try:
        payload = await ebv.lookup_payload(db, org, unlocked)
    except ebv.VoidRefused as refused:
        raise HTTPException(status_code=refused.status_code, detail=refused.detail()) from None

    invoice, instance = await _lock()
    try:
        started = await ebv.begin_orphan_void(
            db,
            invoice=invoice,
            instance=instance,
            user=user,
            reason=reason,
            document_id=document_id,
            payload=payload,
        )
    except ebv.VoidRefused as refused:
        raise HTTPException(status_code=refused.status_code, detail=refused.detail()) from None
    if isinstance(started, ebv.VoidOutcome):
        outcome = started
    else:
        await db.commit()
        refusal = None
        answer = None
        try:
            answer = await ebv.call_erp(org, started)
        except ebv.VoidRefused as refused:
            refusal = refused
        erp_type = ebv.configured_erp_type(org.settings)
        invoice, instance = await _lock()
        try:
            if refusal is not None:
                if refusal.code == ebv.ERP_VOID_UNCONFIRMED and ebv.lost_its_invoice(
                    invoice, started
                ):
                    await ebv.record_orphaned_void(
                        db,
                        attempt=started,
                        exception=None,
                        invoice=invoice,
                        user=user,
                        void_result="unconfirmed",
                        erp_type=erp_type,
                    )
                ebv.abandon_void(invoice, started)
                raise refusal
            outcome = await ebv.finish_orphan_void(
                db,
                attempt=started,
                answer=answer,
                invoice=invoice,
                instance=instance,
                user=user,
                reason=reason,
                erp_type=erp_type,
            )
        except ebv.VoidRefused as refused:
            await db.commit()
            raise HTTPException(status_code=refused.status_code, detail=refused.detail()) from None
        await db.commit()
        response.status_code = status.HTTP_201_CREATED
    return {
        "invoice_id": str(invoice_id),
        "erp_document_id": outcome.document_id,
        "invoice_status": outcome.status,
        "replayed": outcome.replayed,
    }


# ---------- Void a pushed bill from the invoice (decisions §595) ----------


class VoidErpRequest(BaseModel):
    """The bill the person saw on the invoice, and why it is being voided.

    ``erp_document_id`` is the void's idempotency key: a repeat naming a bill
    this door already voided answers 200 ``replayed``, and one naming a bill
    the invoice no longer holds is refused, so no repeat voids a bill a later
    push created."""

    erp_document_id: str = Field(..., min_length=1, max_length=255)
    reason: str = Field(..., min_length=1, max_length=500)


@router.post(
    "/{invoice_id}/void-erp",
    responses=refusal_responses(
        {
            404: "No such invoice.",
            409: "The bill cannot be voided: the invoice holds none or a different one, it is "
            "already paid, or a payment, a card or another void holds it, or the ERP "
            "cannot void it.",
        }
    ),
)
async def void_erp(
    invoice_id: uuid.UUID,
    body: VoidErpRequest,
    response: Response,
    db: AsyncSession = Depends(get_tenant_db),
    org: Organization = Depends(get_tenant),
    # The payment void's permission, as the flag's void (§539); the push's
    # role list is checked in the verdict (`erp_bill_void.invoice_void_refusal`,
    # decisions §595), as the shared-key confirmation does (§587).
    user: User = Depends(require_permission(PERM_PAYMENT_VOID)),
    entity_id: uuid.UUID | None = Depends(get_entity_id),
):
    """Void, in the ERP, the bill a push created for this invoice, and walk it
    ``sent_to_erp`` / ``posted_in_erp → approved`` so it can be recalled and
    corrected, re-pushed, or paid here (decisions §595).

    The flag's void generalised: the same three transactions in
    ``services/erp_bill_void`` (§545) — the refusals and a committed marker
    under the invoice and instance locks; the status read and the void with no
    lock (a bill the ERP reads paid or part-paid is refused, §542); then the
    locks again to finish (the ``invoice.erp_bill_voided`` transition, which
    announces no approval) or to clear the marker, or the orphan record (§550).
    It clears the document id and the push's ``erp_reference``, so
    ``review.recall_refusal`` lets the recall through. 201 on a void, 200
    ``replayed: true`` on a repeat, 409 ``erp_void_bill_changed`` when the
    invoice holds a different bill than the one named."""
    from app.services import erp_bill_void as ebv

    await ensure_in_entity_scope(db, Invoice, invoice_id, entity_id, detail="Invoice not found")
    document_id = body.erp_document_id.strip()
    reason = body.reason.strip()
    if not reason or not document_id:
        raise HTTPException(status_code=422, detail="A reason and the bill are required")

    async def _lock():
        inv = await get_invoice_for_update(db, invoice_id, refresh=True)
        return inv, await _workflow_instance_locked(db, invoice_id, lock=True)

    invoice, instance = await _lock()
    try:
        started = await ebv.begin_void(
            db,
            exception=None,
            invoice=invoice,
            instance=instance,
            user=user,
            reason=reason,
            expected_document_id=document_id,
            void_scope=ebv.bill_void_scope(org.settings),
            erp_type=ebv.configured_erp_type(org.settings),
        )
    except ebv.VoidRefused as refused:
        raise HTTPException(status_code=refused.status_code, detail=refused.detail()) from None
    if isinstance(started, ebv.VoidOutcome):
        outcome = started
    else:
        await db.commit()
        refusal = None
        answer = None
        try:
            answer = await ebv.call_erp(org, started)
        except ebv.VoidRefused as refused:
            refusal = refused
        erp_type = ebv.configured_erp_type(org.settings)
        invoice, instance = await _lock()
        try:
            if refusal is not None:
                if refusal.code == ebv.ERP_VOID_UNCONFIRMED:
                    if ebv.lost_its_invoice(invoice, started):
                        await ebv.record_orphaned_void(
                            db,
                            attempt=started,
                            exception=None,
                            invoice=invoice,
                            user=user,
                            void_result="unconfirmed",
                            erp_type=erp_type,
                        )
                    else:
                        # Nothing else holds it once the marker goes (§595).
                        await ebv.hold_unconfirmed_void(
                            db, attempt=started, invoice=invoice, user=user, erp_type=erp_type
                        )
                # Closes this attempt's in-flight hold (§611); an unconfirmed
                # void is held by the row opened above instead.
                await ebv.abandon_invoice_void(
                    db, invoice=invoice, attempt=started, user=user, outcome=refusal.code
                )
                raise refusal
            outcome = await ebv.finish_void(
                db,
                attempt=started,
                answer=answer,
                exception=None,
                invoice=invoice,
                instance=instance,
                user=user,
                reason=reason,
                erp_type=erp_type,
            )
        except ebv.VoidRefused as refused:
            await db.commit()
            raise HTTPException(status_code=refused.status_code, detail=refused.detail()) from None
        await db.commit()
        response.status_code = status.HTTP_201_CREATED
    return {
        "invoice_id": str(invoice_id),
        "erp_document_id": outcome.document_id,
        "invoice_status": outcome.status,
        "replayed": outcome.replayed,
    }


# ---------- A bill on a shared Xero key, confirmed as this invoice's (§587) ----------


def _raise_confirm_verdict(refused: dict | None) -> None:
    if refused is not None:
        code = 403 if refused["code"] == "role_not_permitted" else 409
        raise HTTPException(status_code=code, detail=refused)


@router.get(
    "/{invoice_id}/erp-bill-confirmation",
    responses=refusal_responses(
        {
            404: "No such invoice.",
            409: "The invoice has no shared bill to confirm, or the ERP cannot be searched for it.",
        }
    ),
)
async def lookup_erp_bill_to_confirm(
    invoice_id: uuid.UUID,
    db: AsyncSession = Depends(get_tenant_db),
    org: Organization = Depends(get_tenant),
    user: User = Depends(require_permission(PERM_PAYMENT_VOID)),
    entity_id: uuid.UUID | None = Depends(get_entity_id),
):
    """Name the bill on the supplier + number another invoice shares, for a
    push refused ``erp_bill_key_shared``, by the adapter's read-only lookup
    (the match its own push runs). Same answer shape as ``GET
    /erp-orphan-bill``; an append-only lookup row records who looked."""
    from app.services import erp_bill_confirm as ebc
    from app.services import erp_bill_void as ebv

    await ensure_in_entity_scope(db, Invoice, invoice_id, entity_id, detail="Invoice not found")
    invoice = (await db.execute(select(Invoice).where(Invoice.id == invoice_id))).scalar_one()
    instance = await _workflow_instance_locked(db, invoice_id, lock=False)
    _raise_confirm_verdict(ebc.confirm_lookup_refusal(invoice, instance, user, org.settings))
    payload = await ebc.payload_for(db, org, invoice)
    await db.commit()
    try:
        found = await ebv.find_orphan(org, payload)
    except ebv.VoidRefused as refused_:
        raise HTTPException(status_code=refused_.status_code, detail=refused_.detail()) from None
    await ebv.record_lookup(db, invoice, user=user, found=found)
    await db.commit()
    return {
        "invoice_id": str(invoice.id),
        "found": found is not None,
        "bill": _found_bill_dict(found),
    }


class ConfirmErpBillRequest(BaseModel):
    """The bill the lookup named, and why it is this invoice's."""

    erp_document_id: str = Field(..., min_length=1, max_length=255)
    reason: str = Field(..., min_length=1, max_length=500)


@router.post(
    "/{invoice_id}/confirm-erp-bill",
    status_code=status.HTTP_202_ACCEPTED,
    responses=refusal_responses(
        {
            404: "No such invoice.",
            409: "The bill cannot be confirmed: it is not the one the ERP names, another "
            "invoice holds it, or a void is in progress; or the retried push was refused.",
        }
    ),
)
async def confirm_erp_bill(
    invoice_id: uuid.UUID,
    body: ConfirmErpBillRequest,
    db: AsyncSession = Depends(get_tenant_db),
    org: Organization = Depends(get_tenant),
    user: User = Depends(require_permission(PERM_PAYMENT_VOID)),
    entity_id: uuid.UUID | None = Depends(get_entity_id),
    control_db: AsyncSession = Depends(get_control_db),
):
    """Confirm that the bill on a shared supplier + number is this invoice's,
    then retry the push, which adopts that bill and no other
    (``services/erp_bill_confirm``). The lookup runs again with no lock held;
    then, under the invoice and instance locks, the verdict, the bill being
    the one the lookup still names, and no other invoice holding it are
    re-checked before the confirmation and its audit row are committed. The
    retry is ``POST /retry-erp``'s own start; when one of its gates refuses,
    the confirmation stands and the invoice stays ``failed``."""
    from app.services import erp_bill_confirm as ebc
    from app.services import erp_bill_void as ebv

    await ensure_in_entity_scope(db, Invoice, invoice_id, entity_id, detail="Invoice not found")
    document_id = body.erp_document_id.strip()
    reason = body.reason.strip()
    if not reason or not document_id:
        raise HTTPException(status_code=422, detail="A reason and the bill are required")

    def _refuse(code: str) -> HTTPException:
        return HTTPException(status_code=409, detail=coded_refusal(code, ebc.MESSAGES[code]))

    # Before any ERP call: the verdict, and a bill another invoice holds.
    unlocked = (await db.execute(select(Invoice).where(Invoice.id == invoice_id))).scalar_one()
    instance = await _workflow_instance_locked(db, invoice_id, lock=False)
    _raise_confirm_verdict(ebc.confirm_lookup_refusal(unlocked, instance, user, org.settings))
    if await ebc.claimed_elsewhere(db, invoice_id, document_id):
        raise _refuse(ebc.ERP_BILL_CLAIMED)
    payload = await ebc.payload_for(db, org, unlocked)
    await db.commit()
    try:
        found = await ebv.find_orphan(org, payload)
    except ebv.VoidRefused as refused_:
        raise HTTPException(status_code=refused_.status_code, detail=refused_.detail()) from None

    invoice = await get_invoice_for_update(db, invoice_id)
    instance = await _workflow_instance_locked(db, invoice_id, lock=True)
    try:
        _raise_confirm_verdict(ebc.confirm_lookup_refusal(invoice, instance, user, org.settings))
        if ebv.live_pending(invoice) is not None:
            raise HTTPException(
                status_code=409,
                detail=coded_refusal(
                    ebv.ERP_VOID_IN_PROGRESS, ebv.refusal_message(ebv.ERP_VOID_IN_PROGRESS)
                ),
            )
        if found is None or found.document_id != document_id:
            raise _refuse(ebc.ERP_BILL_CONFIRM_NOT_FOUND)
        await ebc.lock_bill(db, document_id)
        if await ebc.claimed_elsewhere(db, invoice_id, document_id):
            raise _refuse(ebc.ERP_BILL_CLAIMED)
        await ebc.record_confirmation(
            db,
            invoice=invoice,
            instance=instance,
            user=user,
            document_id=document_id,
            reason=reason,
            found=found,
        )
    except HTTPException:
        await db.rollback()
        raise
    await db.commit()

    retried = await start_erp_send(
        db,
        org_id=org.id,
        org_settings=org.settings,
        invoice_id=invoice_id,
        actor_id=user.id,
        control_db=control_db,
        retry=True,
    )
    return {
        "id": str(invoice_id),
        "erp_document_id": document_id,
        "status": retried.status.value if retried is not None else InvoiceStatus.failed.value,
    }


# ---------- Stage 4: Complete ----------


@router.post(
    "/{invoice_id}/complete",
    status_code=status.HTTP_200_OK,
    responses=refusal_responses(
        {
            404: "No such invoice.",
            409: "Not at a status this can complete, held by a payment or card, or not sendable "
            "to the ERP yet.",
        }
    ),
)
async def complete_invoice(
    invoice_id: uuid.UUID,
    db: AsyncSession = Depends(get_tenant_db),
    org: Organization = Depends(get_tenant),
    user: User = Depends(require_roles(*INVOICE_ENTRY_ROLES)),
    org_id: uuid.UUID = Depends(get_org_id),
    entity_id: uuid.UUID | None = Depends(get_entity_id),
    control_db: AsyncSession = Depends(get_control_db),
):
    """Advance an invoice to the next logical step based on the workflow.

    - new + approval enabled → ready_for_review
    - new + no approval → done
    - approved + ERP enabled → triggers ERP dispatch
    - approved + no ERP → done

    An invoice that was ever approved counts as "approval enabled" and never
    meets the amount floor (:func:`approval_applies`, decisions §379): its
    figures were reopened after a sign-off, so a person signs them again. Nor
    does a failed read keyed in by hand (decisions §697): a person typed every
    figure from a document nobody read, so another person signs it.

    An entry-only caller (an AP clerk) may take only the first: submitting a
    `new` invoice for review is the end of entry, while closing an invoice with
    no approval step, or pushing an approved one to the ERP, is past it. Their
    submit ALWAYS lands at review — the amount-floor auto-approve below is
    skipped for them, whatever the org's `require_segregation`. The floor's own
    segregation degrade would usually catch a clerk (they are the uploader, or
    `stamp_entry_editor` put them in the set), but an org that opted out of
    segregation would then have the floor approve the clerk's own figures with
    no second person involved; entry never ends in an approval.

    An exchange rate or anomaly-model answer the checks need is asked with the
    row unlocked, and the attempt then runs again from its first gate, so the
    floor and the ERP gates decide on the row as it is locked the second time
    (decisions §977).
    """
    seen = ReviewStateSeen()
    return await with_outside_answers(
        db,
        org_settings=org.settings,
        edit=lambda ahead: _complete_invoice_locked(
            db,
            invoice_id,
            org=org,
            user=user,
            org_id=org_id,
            entity_id=entity_id,
            control_db=control_db,
            ahead=ahead,
            seen=seen,
        ),
    )


async def _complete_invoice_locked(
    db: AsyncSession,
    invoice_id: uuid.UUID,
    *,
    org: Organization,
    user: User,
    org_id: uuid.UUID,
    entity_id: uuid.UUID | None,
    control_db: AsyncSession,
    ahead: OutsideAnswers,
    seen: ReviewStateSeen,
) -> dict:
    """One attempt at ``POST /{id}/complete``; may be run again from the top."""
    await ensure_in_entity_scope(db, Invoice, invoice_id, entity_id, detail="Invoice not found")
    invoice = await get_invoice_for_update(db, invoice_id)

    # The gates `GET /review-actions` reads (`workflow_action_refusals`), in
    # its order, so the modal's Submit verdict and this door cannot disagree.
    refused = complete_status_refusal(invoice)
    if refused is not None:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=refused)
    # What this door does follows from the status, so a rerun must find the one
    # its first attempt read: approved meanwhile, a submit would become an ERP
    # push or a close.
    seen.hold(invoice.status, await review_svc.review_round_of(db, invoice))
    # A re-read in draft can take the invoice back under the steps an admin
    # replaced (decisions §945); an edit already has (`PATCH`). Before the gates,
    # which read the steps; audited below, once they have passed.
    restored = await put_back_replaced_steps(
        db, invoice, await get_workflow_instance(db, invoice.id), org_settings=org.settings
    )
    # Read before anything below stamps the row: the floor sets `approved_by`
    # ahead of its transition. A once-approved invoice goes to a person
    # whatever the workflow says (decisions §379).
    once_approved = was_ever_approved(invoice)
    approval_enabled = await approval_applies(db, org_id, invoice)
    entry_only = is_entry_only(user)
    refused = complete_entry_refusal(user, invoice, approval_enabled=approval_enabled)
    if refused is not None:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=refused)

    missing = missing_required_fields(invoice)
    if missing:
        # Coded (`api/refusals.coded_refusal`): the invoice modal suppresses this
        # toast because its form already highlights the fields, and it decides
        # that on the CODE — a substring match on the English broke the moment
        # the sentence was localized.
        raise HTTPException(
            status_code=422,
            detail=coded_refusal(
                INVOICE_REQUIRED_FIELDS_MISSING,
                f"Required fields missing: {', '.join(missing)}",
                fields=missing,
            ),
        )

    # Check workflow config for this invoice
    erp_enabled = await is_step_enabled(db, org_id, "erp_export", invoice_id=invoice.id)

    if _completes_to_done(invoice, approval_enabled=approval_enabled, erp_enabled=erp_enabled):
        # Closing it: refused while our rails hold a live payment or card on it
        # (decisions §357). The send branch below has its own claim gate (§309).
        refused = (await close_refusals(db, [invoice])).get(invoice.id)
        if refused is not None:
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=refused)

    # This door's own refusals are behind us and no transition is audited yet.
    # What must be asked outside ends this attempt here: the lock is released,
    # the questions are asked, and the door runs again from its first gate
    # (decisions §977). The ERP send's gates stay together further down, since
    # one of them reads the refresh's own findings (§286).
    ahead = await settle(db, invoice, org_settings=org.settings, known=ahead)

    # Leaving `new` through approval: the PO match runs now (a refresh skips it
    # on `new`), so the amount floor below decides on a matched invoice and the
    # reviewer sees the match (decisions §425).
    await refresh_warnings(
        db,
        invoice,
        org_settings=org.settings,
        match_po_on_new=invoice.status == InvoiceStatus.new and approval_enabled,
        ahead=ahead,
    )
    # Steps are put back on a draft only, and nothing below refuses one. Sent
    # any earlier, `lambda` audit mode would keep the row of a restore that a
    # gate, or a stop to ask, had rolled back (decisions §1008).
    if restored is not None:
        await audit_restored_steps(db, invoice, restored, actor_id=user.id)

    if invoice.status == InvoiceStatus.new and approval_enabled:
        # Check auto_approve_below — skip review for small invoices
        instance = await ensure_workflow_instance(db, invoice)
        approval_config: dict = {}
        if instance and instance.steps_config_snapshot:
            approval_config = get_step_config(instance.steps_config_snapshot, "approval")

        # Use the shared, gated decision so the amount-floor auto-approve still
        # honours the max_invoice_amount / require_cfo_above money-control gates
        # (a misconfigured high `auto_approve_below` must not slip a CFO-gated
        # amount past review).
        #
        # The extraction step's config is deliberately NOT passed. There is no
        # extraction result on this path — the `0.0` below is a sentinel meaning
        # "no confidence evidence", not a measurement — and `auto_approve_threshold`
        # is a schema-valid `0.0..1.0` float, so an org that set the bar to `0`
        # ("auto-approve at any confidence", meant for the extraction path) made
        # `0.0 >= 0.0` fire HERE: every manually-completed invoice auto-approved
        # with no amount floor configured at all, stamped `reason:
        # "below_threshold"` with a null threshold, and then 500-ing on the
        # response message AFTER the commit — so the caller saw an error while
        # the invoice was silently approved. Handing in `{}` makes the code match
        # the rule this branch documents: on the manual-complete path the amount
        # floor is the only trigger that means anything.
        from app.services.approval_chain import (
            finite_money_threshold,
            inspection_recorders,
            receipt_recorders,
            record_final_approval,
            reporting_gate_amount,
            violates_inspection_segregation,
            violates_receiving_segregation,
            violates_segregation,
        )
        from app.services.extraction import decide_auto_approve, resolve_gate_aggregate
        from app.services.workflow_engine import created_late, keyed_by_hand

        # The parsed floor: also what the success message formats, so the figure
        # shown can never diverge from the one compared against (and an unusable
        # value simply isn't a floor — `decide_auto_approve` reads it the same way).
        auto_below = finite_money_threshold(approval_config.get("auto_approve_below"))

        # Segregation of duties is another control gate the amount floor must
        # honour: if the caller uploaded this invoice and the org requires
        # segregation, the amount-floor auto-approve would make them the
        # effective approver of their own invoice. Degrade to human review (as
        # the CFO/max-amount gates already do) rather than 403 a legitimate
        # submission — a second pair of eyes still signs off. The same holds for
        # whoever hand-recorded a goods receipt this invoice is billed against
        # (decisions §267), and for whoever hand-recorded an inspection of those
        # goods (§404): the floor would make the receiver or inspector its
        # approver.
        # The max-amount / CFO gates inside decide_auto_approve are measured
        # against the same same-vendor rolling aggregate `review`'s human path
        # uses (the structuring guard), so splitting a payable can't slip each
        # piece past the controls unattended.
        gate_aggregate = await resolve_gate_aggregate(db, invoice, org_settings=org.settings)
        # `auto_approve_below` / `require_cfo_above` / `max_invoice_amount` are
        # bare numbers denominated in the org's REPORTING currency (like
        # `payments.cfo_approval_above`), so both operands are expressed there —
        # at the rate `refresh_warnings` above just locked onto the row, never
        # one fetched now. An invoice we can't express there fails closed: the
        # floor doesn't fire and the CFO / max gates do. Either way, a human.
        gate_amount = reporting_gate_amount(invoice, org_settings=org.settings)
        floor_fires = (
            decide_auto_approve(
                {},  # no extraction result here — see the note above
                approval_config,
                overall_confidence=0.0,
                amount=gate_amount,
                # Already in the reporting currency, every window row at its
                # own lock (`structuring.structuring_gate_amount`).
                aggregate_amount=gate_aggregate,
            )
            and not entry_only
            # An approval was given once and recalled (or the row predates
            # §379): the corrected figures need a person, never the floor.
            and not once_approved
            # Keyed by hand from a document the AI could not read (decisions
            # §697): a person signs it, whoever keyed it and through whichever
            # door. Every keyer in draft is also in the segregation set
            # (`record_hand_keying`); this holds the bill even if one was not.
            and not await keyed_by_hand(db, invoice)
            # Its workflow was created after it was, here or by an earlier
            # write (decisions §891): what happened to it before then is
            # recorded nowhere this could read, so a person signs it.
            and not created_late(instance)
            # Nor under steps an admin replaced its own with (decisions §945).
            and not steps_were_replaced(instance)
            and not violates_segregation(invoice, user.id, approval_config)
            and not violates_receiving_segregation(
                user.id, await receipt_recorders(db, invoice), approval_config
            )
            and not violates_inspection_segregation(
                user.id, await inspection_recorders(db, invoice), approval_config
            )
        )
        # The PO match the refresh above just ran gates the floor (decisions
        # §425): an open `po_mismatch` / `quality_hold` (a failed match, a PO
        # that cannot be found, goods not passed), or a clearance of one that
        # stamping the caller would undo (§422), sends the invoice to a person.
        # Asked BEFORE the stamp, so the floor never leaves it `approved` with a
        # hold open. An invoice with no PO reference has no such row.
        po_hold = (
            await po_match_hold_refusal(db, invoice, approver_id=user.id, org_settings=org.settings)
            if floor_fires
            else None
        )
        if floor_fires and po_hold is None:
            # The caller is the effective approver (§267), so their later
            # receipt cannot release this invoice either (§389).
            record_final_approval(invoice, approved_by="system (below threshold)", actor_id=user.id)
            # The refresh above judged the caller's earlier clearances before
            # they were the approver; re-judged now (decisions §422).
            await reraise_holds_cleared_by_an_approver(db, invoice, org_settings=org.settings)
            await transition_invoice(
                db,
                invoice,
                InvoiceStatus.approved,
                actor_id=user.id,
                action_name="invoice.auto_approved",
                details={
                    "reason": "below_threshold",
                    # Exact decimal string — money never rides an audit row as a
                    # float, and this is now guaranteed non-null: the branch is
                    # only reachable through the floor.
                    "threshold": str(auto_below),
                    "amount": str(invoice.amount),
                },
            )
            if instance:
                await advance_workflow(db, instance, "erp_push", action="auto_approved")
            # The workflow may say "send to the ERP on approval" (decisions
            # §304): queued for after this commit, in its own transaction.
            schedule_auto_send(db, invoice, instance, actor_id=user.id)
            await db.commit()
            await db.refresh(invoice)
            return {
                "id": str(invoice.id),
                "correlation_id": str(invoice.correlation_id),
                "status": invoice.status.value,
                "message": (
                    # `auto_below` is the SAME parsed Decimal the comparison
                    # used, so the figure shown can't diverge from the figure
                    # enforced — and formatting can't raise on a raw JSONB value
                    # the way `Decimal(str(auto_below))` did when the branch was
                    # reachable without a floor at all. The currency is named
                    # rather than assumed to be dollars: the threshold is
                    # denominated in the org's reporting currency.
                    f"Auto-approved (amount below the {auto_below:,.2f} "
                    f"{gate_amount.currency} threshold)."
                ),
            }

        # Submit for review
        await transition_invoice(
            db,
            invoice,
            InvoiceStatus.ready_for_review,
            actor_id=user.id,
            action_name="invoice.submitted_for_review",
            # Recorded only when the floor would have approved: "a person was
            # required where the policy alone would have approved" (§425).
            details={"auto_approve_suppressed": po_hold} if po_hold else None,
        )
        if instance:
            # A hand-entered invoice, or a clerk's read back in draft
            # (decisions §667), has no approval step open yet.
            await open_review_step(db, instance, action="submitted_for_review")
        await db.commit()
        await db.refresh(invoice)
        return {
            "id": str(invoice.id),
            "correlation_id": str(invoice.correlation_id),
            "status": invoice.status.value,
            "message": "Submitted for review.",
        }

    if invoice.status == InvoiceStatus.approved and erp_enabled:
        # The modal's "Send to ERP": the same gates as send-to-erp, refused
        # BEFORE the transition so the invoice stays `approved` (still payable
        # directly). After `refresh_warnings` above, so a duplicate it found
        # just now refuses too (decisions §286).
        # The row is already locked here; `start_erp_send` re-takes the same
        # lock in this transaction, which is a no-op.
        await start_erp_send(
            db,
            org_id=org.id,
            org_settings=org.settings,
            invoice_id=invoice.id,
            actor_id=user.id,
            control_db=control_db,
        )
        return {
            "id": str(invoice.id),
            "correlation_id": str(invoice.correlation_id),
            "status": invoice.status.value,
            "message": "Sending to the accounting system.",
        }

    # Default: mark as done
    await transition_invoice(
        db,
        invoice,
        InvoiceStatus.done,
        actor_id=user.id,
        action_name="invoice.completed",
    )
    await db.commit()
    await db.refresh(invoice)
    return {
        "id": str(invoice.id),
        "correlation_id": str(invoice.correlation_id),
        "status": invoice.status.value,
        "message": "Invoice complete.",
    }


@router.get("/{invoice_id}/export", responses=refusal_responses({404: "No such invoice."}))
async def export_invoice(
    invoice_id: uuid.UUID,
    format: str = "json",
    db: AsyncSession = Depends(get_tenant_db),
    user: User = Depends(get_current_user),
    entity_id: uuid.UUID | None = Depends(get_entity_id),
):
    """Export invoice data in the requested format for ERP upload."""
    await ensure_in_entity_scope(db, Invoice, invoice_id, entity_id, detail="Invoice not found")
    result = await db.execute(select(Invoice).where(Invoice.id == invoice_id))
    invoice = result.scalar_one_or_none()
    if not invoice:
        raise HTTPException(status_code=404, detail="Invoice not found")

    data = {
        "invoice_number": invoice.invoice_number,
        "vendor": invoice.vendor_name,
        "amount": str(invoice.amount),
        "currency": invoice.currency,
        "invoice_date": invoice.invoice_date.isoformat() if invoice.invoice_date else None,
        "due_date": invoice.due_date.isoformat() if invoice.due_date else None,
        "po_number": invoice.po_number,
        "description": invoice.description,
        "subtotal": str(invoice.subtotal) if invoice.subtotal else None,
        "tax_amount": str(invoice.tax_amount) if invoice.tax_amount else None,
        "gl_account": invoice.gl_account,
        "cost_center": invoice.cost_center,
        "correlation_id": str(invoice.correlation_id),
    }

    if format == "xml":
        import xml.etree.ElementTree as ET

        root = ET.Element("Invoice")
        for key, value in data.items():
            child = ET.SubElement(root, key)
            child.text = value if value is not None else ""
        content = ET.tostring(root, encoding="unicode", xml_declaration=True)

        from fastapi.responses import Response

        return Response(
            content=content,
            media_type="application/xml",
            headers={
                "Content-Disposition": (
                    f'attachment; filename="invoice-{invoice.invoice_number or invoice_id}.xml"'
                )
            },
        )

    elif format == "csv":
        import csv
        import io

        from app.services.report_export import csv_safe_cell

        output = io.StringIO()
        writer = csv.DictWriter(output, fieldnames=data.keys())
        writer.writeheader()
        # Neutralize CSV formula injection (CWE-1236).
        writer.writerow({k: csv_safe_cell(v) for k, v in data.items()})

        from fastapi.responses import Response

        return Response(
            content=output.getvalue(),
            media_type="text/csv",
            headers={
                "Content-Disposition": (
                    f'attachment; filename="invoice-{invoice.invoice_number or invoice_id}.csv"'
                )
            },
        )

    else:
        # JSON (default)
        return data


# ---------- File access ----------


@router.get("/file/{file_key:path}")
async def get_invoice_file(
    file_key: str,
    db: AsyncSession = Depends(get_tenant_db),
    user: User = Depends(get_current_user),
    entity_id: uuid.UUID | None = Depends(get_entity_id),
):
    """Proxy an invoice's source document from S3 to the browser.

    The key is not the authorisation: ``api/file_proxy`` parses the owning
    invoice out of ``<org_id>/<invoice_id>/<filename>``, resolves it within the
    caller's selected entity, and requires the key to be that invoice's CURRENT
    ``file_key``. Wrong org, wrong layout, another subsidiary's invoice, a
    superseded object and a missing one are all the same 404, so the response
    can't enumerate keys (``docs/decisions.md`` §226).
    """
    return await serve_owned_file(
        db, file_key, org_id=user.workspace_id, entity_id=entity_id, kind="invoice"
    )


# ---------- Read endpoints ----------


@router.get(
    "/{invoice_id}/workflow",
    responses=refusal_responses({404: "No such invoice, or it has no workflow."}),
)
async def get_workflow(
    invoice_id: uuid.UUID,
    db: AsyncSession = Depends(get_tenant_db),
    user: User = Depends(get_current_user),
    entity_id: uuid.UUID | None = Depends(get_entity_id),
):
    await ensure_in_entity_scope(
        db, Invoice, invoice_id, entity_id, detail="No workflow found for this invoice"
    )
    result = await db.execute(
        select(WorkflowInstance).where(WorkflowInstance.invoice_id == invoice_id)
    )
    instance = result.scalar_one_or_none()
    if not instance:
        raise HTTPException(status_code=404, detail="No workflow found for this invoice")

    steps_result = await db.execute(
        select(WorkflowStep)
        .where(WorkflowStep.instance_id == instance.id)
        .order_by(WorkflowStep.step_number, WorkflowStep.created_at)
    )
    steps = steps_result.scalars().all()

    return WorkflowInstanceResponse.from_db(instance, steps)


@router.get("/{invoice_id}/audit-log", responses=refusal_responses({404: "No such invoice."}))
async def get_audit_log(
    invoice_id: uuid.UUID,
    db: AsyncSession = Depends(get_tenant_db),
    control_db: AsyncSession = Depends(get_control_db),
    user: User = Depends(get_current_user),
    entity_id: uuid.UUID | None = Depends(get_entity_id),
):
    await ensure_in_entity_scope(db, Invoice, invoice_id, entity_id, detail="Invoice not found")
    # Get the invoice's correlation_id
    result = await db.execute(select(Invoice.correlation_id).where(Invoice.id == invoice_id))
    correlation_id = result.scalar_one_or_none()
    if not correlation_id:
        raise HTTPException(status_code=404, detail="Invoice not found")

    result = await db.execute(
        select(AuditLog)
        .where(AuditLog.correlation_id == correlation_id)
        .order_by(AuditLog.created_at)
    )
    entries = result.scalars().all()

    # Resolve actor names from control DB
    # Members of this workspace only (decisions §734): an actor it has
    # removed or erased keeps the row, not the account's name.
    from app.services.member_names import member_name_maps

    actor_names, _emails = await member_name_maps(
        control_db, user.workspace_id, {e.actor_id for e in entries if e.actor_id}
    )

    # SOX access-control auditing: viewing the audit trail is itself an
    # auditable event. Write the view-event on its own (a GET has no business
    # transaction to ride) before returning.
    from app.services.audit_access import log_access

    await log_access(
        db,
        user=user,
        organization_id=user.workspace_id,
        entity_type="audit",
        entity_id=invoice_id,
        correlation_id=correlation_id,
    )
    await db.commit()

    return [AuditLogEntryResponse.from_db(e, actor_names) for e in entries]


@router.get("/{invoice_id}/extraction", responses=refusal_responses({404: "No such invoice."}))
async def get_extraction_results(
    invoice_id: uuid.UUID,
    db: AsyncSession = Depends(get_tenant_db),
    user: User = Depends(get_current_user),
    entity_id: uuid.UUID | None = Depends(get_entity_id),
):
    await ensure_in_entity_scope(db, Invoice, invoice_id, entity_id, detail="Invoice not found")
    result = await db.execute(
        select(InvoiceExtractionResult)
        .where(InvoiceExtractionResult.invoice_id == invoice_id)
        .order_by(InvoiceExtractionResult.created_at.desc())
    )
    results = result.scalars().all()

    return [
        {
            "id": str(r.id),
            "method": r.method,
            "confidence": float(r.confidence) if r.confidence else None,
            "raw_result": r.raw_result,
            "created_at": r.created_at.isoformat() if r.created_at else "",
        }
        for r in results
    ]

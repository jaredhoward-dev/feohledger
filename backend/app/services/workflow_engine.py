"""Invoice workflow state machine — validates transitions and orchestrates steps."""

import logging
import uuid
from collections.abc import Collection, Iterable, Sequence
from datetime import UTC, datetime

from fastapi import HTTPException, status
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.api.refusals import coded_refusal
from app.models.invoice import Invoice, InvoiceStatus
from app.models.workflow import AuditLog, WorkflowDefinition, WorkflowInstance, WorkflowStep
from app.services.audit_dispatch import dispatch_audit

# Re-exported for callers that already import the vocabulary from the engine.
# The definitions live in workflow_step_types — see the note below STEP_TYPES.
from app.services.workflow_step_types import (
    BUILDER_STEP_TYPES,  # noqa: F401
    CANONICAL_STEP_TYPES,
    KNOWN_STEP_TYPES,  # noqa: F401
    canonical_step_index,
    is_known_step_type,  # noqa: F401
    resolve_step_type,
    step_config,
    step_enabled,
)

_log = logging.getLogger(__name__)

# ---------- valid status transitions ----------

VALID_TRANSITIONS: dict[InvoiceStatus, set[InvoiceStatus]] = {
    InvoiceStatus.new: {
        InvoiceStatus.pending,
        InvoiceStatus.ready_for_review,
        InvoiceStatus.approved,
        InvoiceStatus.done,
    },
    InvoiceStatus.pending: {
        InvoiceStatus.ready_for_review,
        InvoiceStatus.approved,
        InvoiceStatus.failed,
        # AI reading paused (decisions §253): the plan's allowance or the
        # customer's spending cap is used, so the extraction never called the
        # model and the invoice goes back to draft for manual entry — the state
        # an extraction-disabled upload is left in. Not `failed`: nothing broke,
        # and `failed` only leads back to re-extraction. `POST /bulk/status`
        # refuses this edge for a human (an invoice in `pending` is mid-read).
        InvoiceStatus.new,
    },
    InvoiceStatus.ready_for_review: {InvoiceStatus.approved, InvoiceStatus.rejected},
    InvoiceStatus.approved: {
        InvoiceStatus.sending_to_erp,
        InvoiceStatus.payment_scheduled,
        InvoiceStatus.done,
        # Recalling the approval (decisions §374): only through
        # `POST /{id}/recall-approval` (`review.recall_refusal`: no live
        # payment or card, no bill in the ERP). `POST /bulk/status` refuses it.
        InvoiceStatus.ready_for_review,
    },
    InvoiceStatus.rejected: {InvoiceStatus.ready_for_review, InvoiceStatus.new},
    InvoiceStatus.sending_to_erp: {InvoiceStatus.sent_to_erp, InvoiceStatus.failed},
    InvoiceStatus.sent_to_erp: {
        InvoiceStatus.posted_in_erp,
        InvoiceStatus.done,
        # The bill was voided in the ERP (`ERP_VOID_EDGES`): only through
        # `POST /api/exceptions/{id}/void-erp-bill` from a duplicate / fraud
        # flag (decisions §539) or `POST /api/invoices/{id}/void-erp` (§595).
        # `POST /bulk/status` refuses it.
        InvoiceStatus.approved,
    },
    InvoiceStatus.posted_in_erp: {
        InvoiceStatus.payment_scheduled,
        InvoiceStatus.done,
        InvoiceStatus.approved,  # the ERP void, as above (§539)
    },
    InvoiceStatus.payment_scheduled: {InvoiceStatus.paid, InvoiceStatus.approved},
    InvoiceStatus.paid: {InvoiceStatus.done, InvoiceStatus.approved},
    InvoiceStatus.done: set(),  # terminal
    InvoiceStatus.failed: {
        InvoiceStatus.pending,
        InvoiceStatus.sending_to_erp,
        # Recalling the approval of a failed ERP push (decisions §374) — the
        # same door and gate as from `approved`; a never-approved `failed`
        # extraction is refused there (`review.holds_recallable_approval`).
        InvoiceStatus.ready_for_review,
        # A failed extraction taken over by hand (decisions §697): only as
        # `take_over_failed_read` (`MANUAL_ENTRY_EDGES`), never once approved.
        InvoiceStatus.new,
    },
}

# The step-type vocabulary lives in ONE module (services/workflow_step_types.py)
# and is re-exported here for the many callers that already import it from the
# engine. Do NOT redeclare either tuple: they were hand-copied into this module
# and into workflow_builder with no cross-check, which is how the engine ended up
# validating a definition against nothing at all.
STEP_TYPES = CANONICAL_STEP_TYPES


DEFAULT_STEPS_CONFIG = {
    "steps": [
        {
            "number": 1,
            "type": "extraction",
            "name": "Data Extraction",
            "enabled": False,
            "config": {
                "auto_approve_enabled": False,
                "auto_approve_threshold": 0.95,
            },
        },
        {
            "number": 2,
            "type": "approval",
            "name": "Manager Approval",
            # Approval is ON in the fallback, deliberately. This config is what
            # `get_or_create_workflow_definition` mints when a tenant has NO
            # active definition, and with approval disabled `complete_invoice`
            # falls through every branch to the default `→ done` transition:
            # the invoice reaches a terminal, immutable state with no approval,
            # no approval signature, no `invoice.approved` audit row, no
            # segregation check and no CFO gate. A fallback must fail CLOSED.
            # `provision_tenant` seeds a real definition so this is a backstop,
            # not the operative config for any tenant.
            "enabled": True,
            "config": {
                "required": True,
                "approver_id": None,
                "approver_strategy": "manual",
                "require_segregation": True,
            },
        },
        {
            "number": 3,
            "type": "erp_export",
            "name": "ERP Export",
            "enabled": False,
            "config": {
                "erp_system": "default",
                "export_format": "json",
                "endpoint_url": "",
            },
        },
    ],
}


# One reader for a step under its canonical name or an old alias, whichever the
# caller and the row use (decisions §883).
_check_step_enabled = step_enabled
get_step_config = step_config


async def is_step_enabled(
    db: AsyncSession,
    organization_id: uuid.UUID,
    step_type: str,
    *,
    invoice_id: uuid.UUID | None = None,
) -> bool:
    """Check if a step type is enabled.

    If invoice_id is provided, reads from the instance's frozen snapshot.
    Otherwise reads from the org's active workflow definition.
    """
    if invoice_id:
        instance = await get_workflow_instance(db, invoice_id)
        if instance and instance.steps_config_snapshot:
            return _check_step_enabled(instance.steps_config_snapshot, step_type)
        # None yet: the definition its own entity's invoices follow, which is
        # the one :func:`ensure_workflow_instance` would freeze (decisions §891).
        entity_id = await db.scalar(select(Invoice.entity_id).where(Invoice.id == invoice_id))
        active = await resolve_active_workflow_definition(db, organization_id, entity_id)
        if active is not None:
            return _check_step_enabled(active.steps_config, step_type)

    defn = await get_or_create_workflow_definition(db, organization_id)
    return _check_step_enabled(defn.steps_config, step_type)


#: The audit action of the one transition allowed to walk :data:`RECALL_EDGES`
#: (`services/review.recall_approval`, decisions §374).
RECALL_ACTION = "invoice.approval_recalled"

#: `approved` / `failed → ready_for_review`: legal edges, but only as the
#: recall, which first asks `review.recall_refusal` (no live claim, no ERP
#: bill), stamps the recaller and clears the chain. Any other caller — a bulk
#: transition, an extraction re-read redelivered after a human approved the
#: invoice — is refused here, at the chokepoint, as it was before the edges
#: existed.
RECALL_EDGES: frozenset[tuple[InvoiceStatus, InvoiceStatus]] = frozenset(
    {
        (InvoiceStatus.approved, InvoiceStatus.ready_for_review),
        (InvoiceStatus.failed, InvoiceStatus.ready_for_review),
    }
)


#: The audit action of the one transition allowed to walk :data:`ERP_VOID_EDGES`
#: (`services/erp_bill_void.finish_void`, decisions §539, §545).
ERP_VOID_ACTION = "invoice.erp_bill_voided"

#: `sent_to_erp` / `posted_in_erp → approved`: the bill was voided in the ERP,
#: so the approval stands and nothing holds the invoice there any more. Legal
#: only as that void, which first voids the bill and clears its document id; any
#: other caller would leave a live bill behind an invoice that reads as unposted.
ERP_VOID_EDGES: frozenset[tuple[InvoiceStatus, InvoiceStatus]] = frozenset(
    {
        (InvoiceStatus.sent_to_erp, InvoiceStatus.approved),
        (InvoiceStatus.posted_in_erp, InvoiceStatus.approved),
    }
)

#: The audit action of the one transition allowed to walk
#: :data:`MANUAL_ENTRY_EDGES` (:func:`take_over_failed_read`, decisions §697).
MANUAL_ENTRY_ACTION = "invoice.manual_entry_started"

#: `failed → new`: a document the AI could not read, taken over by a person
#: who keys it in. Only as :func:`take_over_failed_read`, which also reopens the
#: workflow instance the failure marked `failed`; and never for an invoice that
#: was ever approved (its `failed` is a failed ERP push, and draft is refused to
#: it below, §379).
MANUAL_ENTRY_EDGES: frozenset[tuple[InvoiceStatus, InvoiceStatus]] = frozenset(
    {(InvoiceStatus.failed, InvoiceStatus.new)}
)

#: ``WorkflowInstance.state_data`` key: True once :func:`take_over_failed_read`
#: moved this invoice's failed read to draft for a person to key in. Marks the
#: BILL, not the door that keyed it: every content edit while it is a draft
#: makes its author a preparer (:func:`record_hand_keying`), and `/complete`'s
#: amount floor never approves it (decisions §697). Never cleared: figures
#: once keyed from a document nobody read stay keyed.
KEYED_BY_HAND_KEY = "keyed_by_hand"

#: ``WorkflowInstance.state_data`` key: True on an instance created after its
#: invoice was (:func:`ensure_workflow_instance`, decisions §891). Whatever was
#: done to the invoice before then was recorded on no instance, so nothing
#: approves it unattended: `/complete`'s amount floor and the extraction
#: worker's auto-approve both leave it to a person. Never cleared.
CREATED_LATE_KEY = "created_late"

#: The audit action of the payment void's `payment_scheduled` / `paid →
#: approved` (`POST /api/payments/{id}/void`).
PAYMENT_VOID_ACTION = "invoice.voided_return_to_approved"

#: Transitions that land on `approved` without anyone approving anything: the
#: approval already stood and something downstream of it was undone. They do
#: not announce an approval — no `invoice.approved` event, no "approved"
#: notice — because an integrator that posts approved invoices to its ERP would
#: post the bill again (decisions §542). Each has its own outbound event.
RETURN_TO_APPROVED_ACTIONS = frozenset({ERP_VOID_ACTION, PAYMENT_VOID_ACTION})


# ---------- the engine's refusals, coded ----------
#
# Every 409 below is a `coded_refusal` (`api/refusals.py`): it reaches a person
# through `POST /bulk/status`'s skip rows and every single-invoice door that
# transitions, so the browser states it from the code and its params (the
# statuses, as `InvoiceStatus` values) and keeps the English for a code it
# predates. The codes are only as specific as the sentences they replace.

#: No edge from ``params.status`` to ``params.target`` in the state machine.
INVOICE_TRANSITION_INVALID = "invoice_transition_invalid"
#: ``params.status → params.target`` is a :data:`RECALL_EDGES` edge, walked by
#: the recall alone (§374).
INVOICE_TRANSITION_RECALL_ONLY = "invoice_transition_recall_only"
#: A once-approved invoice's document is never read again (`→ pending`, §374).
INVOICE_ONCE_APPROVED_NOT_REREAD = "invoice_once_approved_not_reread"
#: A once-approved invoice never goes back to draft (`→ new`, §379).
INVOICE_ONCE_APPROVED_NOT_TO_DRAFT = "invoice_once_approved_not_to_draft"
#: A once-approved invoice is never closed from draft (`new → done`, §379).
INVOICE_ONCE_APPROVED_NOT_CLOSED_FROM_DRAFT = "invoice_once_approved_not_closed_from_draft"


def _engine_refusal(code: str, message: str, **params: object) -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_409_CONFLICT, detail=coded_refusal(code, message, **params)
    )


def validate_transition(current: InvoiceStatus, target: InvoiceStatus) -> None:
    allowed = VALID_TRANSITIONS.get(current, set())
    if target not in allowed:
        raise _engine_refusal(
            INVOICE_TRANSITION_INVALID,
            f"Cannot transition from '{current.value}' to '{target.value}'",
            status=current.value,
            target=target.value,
        )


#: Why a once-approved invoice's document may not be read again (§374).
ONCE_APPROVED_NOT_REREAD = (
    "This invoice has already been approved, so its document can't be read "
    "again. Recall its approval and correct it instead."
)
#: Why a once-approved invoice may not go back to draft (decisions §374, §379).
ONCE_APPROVED_NOT_TO_DRAFT = (
    "This invoice has already been approved, so it can't go back to draft. "
    "Resubmit it for review instead."
)
#: Why a once-approved invoice may not be closed from draft without a fresh
#: approval (§379). Reached only by a row written before that rule.
ONCE_APPROVED_NOT_CLOSED_FROM_DRAFT = (
    "This invoice has already been approved once, so it can't be closed without "
    "being approved again. Submit it for review."
)


def _refuse_outside_the_recall(invoice: Invoice, target: InvoiceStatus, action_name: str) -> None:
    """The engine-level rules the recall's edges need (decisions §374, §379).

    * :data:`RECALL_EDGES` are walked by the recall alone.
    * An invoice that was ever approved never re-enters ``pending``. Extraction
      rewrites the vendor, amount and lines, and `failed` with an approval stamp
      is read everywhere (`/retry-erp`, `financially_locked`, the recall itself)
      as "an approved invoice whose push failed". A once-approved invoice that
      reached `failed` through a re-read would be pushed, and then paid, on
      figures nobody approved. `/extract` already refused it; this holds it for
      `POST /bulk/status`, the portal resubmit and any future door.
    * Nor does it re-enter ``new`` (§379). Draft is where the unattended exits
      start: `/complete`'s amount-floor auto-approve (`new → approved`) and its
      close with no approval step (`new → done`). Recall, reject, then
      `POST /bulk/status → new` used to land a recalled invoice there, its
      financial lock off; anyone outside the segregation set could re-point the
      payee, and the floor then approved it as "system (below threshold)" with
      nobody independent signing. From `rejected` the one way back is
      `→ ready_for_review` (resubmit), where a person approves.
    * And it never leaves ``new`` for ``done`` (§379): a row that reached draft
      with a stamp before the rule above cannot be closed without a second
      approval. (`new → approved` cannot be held here — every approval site sets
      the stamp before its transition — so `/complete` reads the stamp before
      the floor stamps it and sends such a row to review.)
    """
    if (invoice.status, target) in ERP_VOID_EDGES and action_name != ERP_VOID_ACTION:
        # Stated as the plain invalid edge: to every other caller it is one.
        raise _engine_refusal(
            INVOICE_TRANSITION_INVALID,
            f"Cannot transition from '{invoice.status.value}' to '{target.value}'",
            status=invoice.status.value,
            target=target.value,
        )
    if (invoice.status, target) in MANUAL_ENTRY_EDGES and action_name != MANUAL_ENTRY_ACTION:
        raise _engine_refusal(
            INVOICE_TRANSITION_INVALID,
            f"Cannot transition from '{invoice.status.value}' to '{target.value}'",
            status=invoice.status.value,
            target=target.value,
        )
    if (invoice.status, target) in RECALL_EDGES and action_name != RECALL_ACTION:
        raise _engine_refusal(
            INVOICE_TRANSITION_RECALL_ONLY,
            f"Cannot transition from '{invoice.status.value}' to '{target.value}' "
            "except by recalling the approval",
            status=invoice.status.value,
            target=target.value,
        )
    if not ever_approved(invoice):
        return
    if target == InvoiceStatus.pending:
        raise _engine_refusal(INVOICE_ONCE_APPROVED_NOT_REREAD, ONCE_APPROVED_NOT_REREAD)
    if target == InvoiceStatus.new:
        raise _engine_refusal(INVOICE_ONCE_APPROVED_NOT_TO_DRAFT, ONCE_APPROVED_NOT_TO_DRAFT)
    if invoice.status == InvoiceStatus.new and target == InvoiceStatus.done:
        raise _engine_refusal(
            INVOICE_ONCE_APPROVED_NOT_CLOSED_FROM_DRAFT, ONCE_APPROVED_NOT_CLOSED_FROM_DRAFT
        )


def ever_approved(invoice) -> bool:
    """`models/invoice_status.was_ever_approved`, read through getattr: unit
    tests drive the engine with bare namespaces that carry no approval stamp."""
    return getattr(invoice, "approval_date", None) is not None or bool(
        getattr(invoice, "approved_by", None)
    )


async def get_invoice_for_update(
    db: AsyncSession, invoice_id: uuid.UUID, *, refresh: bool = False
) -> Invoice:
    """Fetch an invoice with a row-level lock to prevent concurrent transitions.

    ``refresh=True`` overwrites the identity map's copy with the locked row
    (``populate_existing``). A caller that re-locks an invoice it loaded
    earlier in the same session — across a commit, since tenant sessions keep
    ``expire_on_commit=False`` — needs it, or it validates the stale copy: the
    ERP voids lock, commit, call the ERP and lock again (decisions §545, §595).
    Opt-in, so the forty-odd other callers keep their behaviour unchanged.

    Eager-loads `extraction_results` so callers that build an
    InvoiceResponse from the returned row don't trigger an
    async-illegal lazy load inside `_priors_summary`. Every
    /api/invoices/<id>/* endpoint that returns InvoiceResponse goes
    through here.
    """
    result = await db.execute(
        select(Invoice)
        .options(selectinload(Invoice.extraction_results))
        .where(Invoice.id == invoice_id)
        .with_for_update()
        .execution_options(populate_existing=refresh)
    )
    invoice = result.scalar_one_or_none()
    if not invoice:
        raise HTTPException(status_code=404, detail="Invoice not found")
    return invoice


def refuse_transition(invoice: Invoice, target: InvoiceStatus, action_name: str) -> None:
    """Raise the coded 409 :func:`transition_invoice` would refuse with. Writes
    nothing, so a door can ask before it does anything it cannot take back."""
    validate_transition(invoice.status, target)
    _refuse_outside_the_recall(invoice, target, action_name)


async def transition_invoice(
    db: AsyncSession,
    invoice: Invoice,
    target_status: InvoiceStatus,
    *,
    actor_id: uuid.UUID | None = None,
    action_name: str,
    details: dict | None = None,
) -> Invoice:
    """Validate and apply a status transition, writing an audit log entry."""
    refuse_transition(invoice, target_status, action_name)
    old_status = invoice.status.value
    if target_status in (InvoiceStatus.ready_for_review, InvoiceStatus.rejected):
        # A review round is counted on the instance, and approvers' links bind
        # it, so an invoice stored without one gets it here (decisions §891).
        await ensure_workflow_instance(db, invoice)
    invoice.status = target_status
    if target_status is InvoiceStatus.rejected:
        # A rejected invoice's confirmation of a bill in the ERP (§587) must
        # not keep claiming that bill from its real owner (decisions §588).
        from app.services.erp_bill_confirm import withdraw_on_reject

        await withdraw_on_reject(db, invoice, actor_id=actor_id)

    # One id per transition OCCURRENCE. An invoice legitimately reaches
    # `approved` (and `paid`) more than once — `POST /api/payments/{id}/void`
    # takes it back to `approved` and a later run settles it again — so the
    # outbound webhook event id has to be minted per transition, not per
    # invoice. Keyed on the invoice id, the second genuine occurrence was
    # swallowed by the `(subscription_id, event_id)` dedupe index and the
    # customer's ERP never heard about the void-and-re-pay.
    occurrence_id = uuid.uuid4()

    await dispatch_audit(
        db,
        correlation_id=invoice.correlation_id,
        organization_id=invoice.organization_id,
        actor_id=actor_id,
        action=action_name,
        entity_type="invoice",
        entity_id=invoice.id,
        details={**(details or {}), "old_status": old_status, "new_status": target_status.value},
    )

    # Best-effort notification fan-out. Keyed off the *resulting* status so all
    # the paths that converge on a given status (e.g. payment webhook + ERP
    # webhook + ERP-sync all reaching `paid`) notify once, here, rather than at
    # every call site. Never allowed to break the transition — notify_event
    # swallows its own failures, and this outer guard is a final backstop so a
    # bug in recipient resolution can't abort a committed status change.
    try:
        await _maybe_notify_transition(
            db,
            invoice,
            target_status,
            actor_id=actor_id,
            details=details,
            action_name=action_name,
        )
    except Exception:  # noqa: BLE001
        _log.exception("notification hook failed for invoice transition to %s", target_status.value)

    # Best-effort outbound-webhook emit (the push counterpart of the /api/v1
    # pull surface). Same chokepoint as the notification hook — keyed off the
    # resulting status so every path that converges on `approved`/`paid` emits
    # exactly once, and off the action for the recall, whose resulting status
    # (`ready_for_review`) other transitions share. The emitters queue the event
    # on `db` and send it only once the caller commits (`post_commit`), so a
    # transition that rolls back announces nothing (decisions §427). Never
    # raises into here, and a silent no-op when FEOH_WEBHOOKS_ENABLED is off.
    try:
        await _maybe_emit_webhook(
            db,
            invoice,
            target_status,
            occurrence_id=occurrence_id,
            action_name=action_name,
            old_status=old_status,
            details=details,
        )
    except Exception:  # noqa: BLE001 — a webhook emit must never break the transition
        _log.exception("webhook emit hook failed for invoice transition to %s", target_status.value)
    return invoice


async def _maybe_emit_webhook(
    db: AsyncSession,
    invoice: Invoice,
    target_status: InvoiceStatus,
    *,
    occurrence_id: uuid.UUID | None = None,
    action_name: str | None = None,
    old_status: str | None = None,
    details: dict | None = None,
) -> None:
    """Map an invoice status transition to an outbound webhook event + emit.

    Emitted here: `approved` → `invoice.approved`, `paid` → `payment.settled`,
    and the recall (:data:`RECALL_ACTION`, the one action allowed to walk
    :data:`RECALL_EDGES`) → `invoice.approval_recalled`, carrying the status
    it was recalled from and who recalled it (decisions §374, §414). The recall
    is matched on the action, not the resulting status, because
    `ready_for_review` is also where a resubmit or a fresh extraction lands.
    `exception.raised` is emitted from `exception_service.create_exception`.

    The two returns to `approved` that approve nothing
    (:data:`RETURN_TO_APPROVED_ACTIONS`) are matched on the action first and
    never emit `invoice.approved` (decisions §542): the ERP bill void emits
    `invoice.erp_bill_voided`, the payment void `payment.voided`.

    `occurrence_id` is the caller's per-transition id and becomes the event's
    dedupe key. Re-emitting the SAME transition (same id) still dedupes; a NEW
    transition mints a new id and therefore a new, deliverable event.

    The event is built now and sent after `db` commits; a rollback drops it.
    """
    if action_name == RECALL_ACTION:
        from app.services.webhooks import emit_invoice_approval_recalled

        await emit_invoice_approval_recalled(
            invoice,
            db=db,
            recalled_from=old_status,
            occurrence_id=occurrence_id,
        )
    elif action_name == ERP_VOID_ACTION:
        from app.services.webhooks import emit_invoice_erp_bill_voided

        await emit_invoice_erp_bill_voided(
            invoice,
            db=db,
            erp_document_id=str((details or {}).get("erp_document_id") or ""),
            occurrence_id=occurrence_id,
        )
    elif action_name == PAYMENT_VOID_ACTION:
        from app.services.webhooks import emit_payment_voided

        await emit_payment_voided(invoice, db=db, occurrence_id=occurrence_id)
    elif target_status is InvoiceStatus.approved:
        from app.services.webhooks import emit_invoice_approved

        await emit_invoice_approved(invoice, db=db, occurrence_id=occurrence_id)
    elif target_status is InvoiceStatus.paid:
        from app.services.webhooks import emit_payment_settled

        await emit_payment_settled(invoice, db=db, occurrence_id=occurrence_id)


async def _maybe_notify_transition(
    db: AsyncSession,
    invoice: Invoice,
    target_status: InvoiceStatus,
    *,
    actor_id: uuid.UUID | None,
    details: dict | None,
    action_name: str | None = None,
) -> None:
    """Map a status transition to a notification event + recipients and dispatch.

    A return to `approved` that approves nothing (:data:`RETURN_TO_APPROVED_
    ACTIONS`, a voided ERP bill or payment) sends no "approved" notice: nobody
    approved anything (decisions §542).

    The "assigned" event is fired explicitly from `review.assign_reviewer`
    (assignment doesn't always change status). The one status-keyed use of it
    is here: entering `ready_for_review` tells the approvers of a `specific`,
    `auto` or `chain` step that the invoice awaits them
    (`review_notifications`, decisions §667).
    """
    from app.models.notification import (
        EVENT_INVOICE_APPROVED,
        EVENT_INVOICE_PAID,
        EVENT_INVOICE_REJECTED,
    )
    from app.services.notification_dispatch import (
        notify_event,
        resolve_role_user_ids,
    )
    from app.services.notification_templates import InvoiceContext
    from app.services.payment_runs import (
        payable_currency_code as _payable_currency_code,
    )

    event_type: str | None = None
    recipients: list[uuid.UUID] = []

    # Read every invoice field defensively — the hook must never assume more
    # about `invoice` than `dispatch_audit` does (which only needs id /
    # correlation_id / organization_id). A missing optional field degrades to
    # "no notification," never an exception that aborts the transition.
    uploaded_by_id = getattr(invoice, "uploaded_by_id", None)

    if action_name in RETURN_TO_APPROVED_ACTIONS:
        return
    if target_status is InvoiceStatus.ready_for_review:
        from app.services.review_notifications import notify_awaiting_approvers

        await notify_awaiting_approvers(db, invoice, actor_id=actor_id)
        return
    if target_status is InvoiceStatus.approved:
        event_type = EVENT_INVOICE_APPROVED
        if uploaded_by_id:
            recipients.append(uploaded_by_id)
    elif target_status is InvoiceStatus.rejected:
        event_type = EVENT_INVOICE_REJECTED
        if uploaded_by_id:
            recipients.append(uploaded_by_id)
    elif target_status is InvoiceStatus.paid:
        event_type = EVENT_INVOICE_PAID
        if uploaded_by_id:
            recipients.append(uploaded_by_id)
        try:
            recipients.extend(await resolve_role_user_ids(invoice.organization_id, "ap_manager"))
        except Exception as exc:  # noqa: BLE001 — role lookup must not break the transition
            # The uploader is still notified; the AP managers are not, so say so
            # (class only — the message may carry a recipient's address).
            _log.warning(
                "paid notification: AP manager lookup failed (%s); managers not notified",
                type(exc).__name__,
            )

    if not event_type:
        return

    # Vendor-portal fan-out (paid / rejected) — supplier portal users who own
    # this invoice get an email IF their per-user preference allows it. This is
    # independent of the control-plane recipient resolution above: a
    # portal-submitted invoice often has no `uploaded_by_id` (the actor is a
    # VendorUser, not a User), so it has zero control-plane recipients yet still
    # must reach the supplier. Best-effort + self-contained (never raises).
    try:
        from app.services.vendor_notifications import notify_vendor_of_invoice_event

        await notify_vendor_of_invoice_event(
            db,
            event_type=event_type,
            invoice=invoice,
            reason=(details or {}).get("reason"),
        )
    except Exception:  # noqa: BLE001 — vendor email must not break the transition
        _log.exception("vendor notification hook failed for invoice event %s", event_type)

    if not recipients:
        return

    ctx = InvoiceContext(
        invoice_number=getattr(invoice, "invoice_number", ""),
        vendor_name=getattr(invoice, "vendor_name", ""),
        amount=getattr(invoice, "amount", None),
        currency=_payable_currency_code(getattr(invoice, "currency", None)),
        reason=(details or {}).get("reason"),
    )
    await notify_event(
        db,
        correlation_id=invoice.correlation_id,
        organization_id=invoice.organization_id,
        event_type=event_type,
        entity_id=invoice.id,
        recipient_user_ids=recipients,
        invoice_ctx=ctx,
        actor_id=actor_id,
    )


# ---------- workflow instance / step helpers ----------


async def resolve_active_workflow_definition(
    db: AsyncSession,
    organization_id: uuid.UUID,
    entity_id: uuid.UUID | None = None,
) -> WorkflowDefinition | None:
    """Read-only resolve of the active WorkflowDefinition governing an invoice.

    The selection half of ``get_or_create_workflow_definition`` — split out so a
    caller that must NOT write (a control re-deriving an invoice's approval
    config on the fly, e.g. ``review._enforce_approval_thresholds``) can ask the
    same question without a definition appearing as a side effect of an
    approval. Returns ``None`` when the org has no active definition at all.

    Selection precedence (multi-entity Phase 3 — see docs/multi-entity.md):

    1. The invoice's own entity has an active definition (``entity_id`` matches)
       — prefer its ``is_default`` one, then any active (stable ``created_at``
       tiebreak).
    2. Otherwise a shared / org-wide active definition (``entity_id IS NULL``) —
       same default-then-oldest ordering.
    3. Otherwise ANY active definition in the org, whatever its scope. An entity
       with no definition of its own and no shared fallback inherits the org's
       existing default rather than getting a fresh stub.

    Step 3 is also what a no-entity (consolidated) call resolves directly, and
    it must NOT prefer a NULL-scoped row blindly: a fully-disabled "Invoice
    Processing" stub (auto-created by an earlier no-entity call, or left over
    from migration 0029) is also ``is_default``, so a NULL-only lookup would
    return the stub and shadow the seeded entity-scoped default — breaking
    active-steps (every step reads disabled) and routing no-entity invoices
    through an empty workflow. Oldest-default-wins returns the genuine seeded
    definition instead.
    """
    # Deterministic ordering: prefer the explicit default, then the oldest
    # active definition as a stable tiebreak.
    order = (
        WorkflowDefinition.is_default.desc(),
        WorkflowDefinition.created_at.asc(),
    )

    async def _first(*extra_conditions) -> WorkflowDefinition | None:
        result = await db.execute(
            select(WorkflowDefinition)
            .where(
                WorkflowDefinition.organization_id == organization_id,
                WorkflowDefinition.is_active == True,  # noqa: E712
                *extra_conditions,
            )
            .order_by(*order)
        )
        return result.scalars().first()

    if entity_id is not None:
        defn = await _first(WorkflowDefinition.entity_id == entity_id)
        if defn:
            return defn
        # An entity was requested but has no definition of its own — fall back
        # to a shared (entity_id IS NULL) org-wide definition.
        defn = await _first(WorkflowDefinition.entity_id.is_(None))
        if defn:
            return defn

    return await _first()


async def get_or_create_workflow_definition(
    db: AsyncSession,
    organization_id: uuid.UUID,
    entity_id: uuid.UUID | None = None,
) -> WorkflowDefinition:
    """Resolve the active WorkflowDefinition that governs a new invoice, minting
    the org-wide default when the org has none at all.

    Selection is ``resolve_active_workflow_definition`` (see its docstring for
    the precedence). Creating is reserved for an org that genuinely has NO
    active definition: minting one otherwise is the accumulation bug
    `tests-e2e/fixtures/globalSetup.ts` fails the whole e2e run over and
    `docs/known-issues.md` records — a second ``is_default=True`` row appears in
    a different entity scope, and because the auto-created stub has every step
    disabled it can then shadow the real seeded default for no-entity reads.
    """
    defn = await resolve_active_workflow_definition(db, organization_id, entity_id)
    if defn:
        return defn

    # NULL — the SHARED org-wide bucket — deliberately, and unlike the other
    # three creation paths (`POST /api/workflows`, the `GET /api/workflows`
    # auto-seed, and `tenant_provisioning`), which all stamp the caller's
    # entity to match migration 0029's backfill.
    #
    # This one is different because it is the LAST-RESORT fallback: nothing
    # resolved for the requested entity and nothing shared exists either. A
    # shared row serves every entity at once, which is what a fallback should
    # do; stamping the requesting entity would mint one stub per entity and
    # couple each to that entity's lifetime (deleting the entity then fails on
    # this row's FK). The one-active-per-scope invariant is unaffected — the
    # paths a user actually creates definitions through all agree, and this
    # fires only when there is nothing to conflict with.
    defn = WorkflowDefinition(
        name="Invoice Processing",
        description="Upload → Review → ERP → Done",
        steps_config=DEFAULT_STEPS_CONFIG,
        is_active=True,
        is_default=True,
        organization_id=organization_id,
        entity_id=None,
    )
    db.add(defn)
    await db.flush()
    return defn


async def definition_to_freeze(
    db: AsyncSession, organization_id: uuid.UUID, entity_id: uuid.UUID | None
) -> WorkflowDefinition:
    """The definition a new invoice freezes, read under ``FOR SHARE`` so what
    is frozen is still what it says when the invoice commits (``docs/
    decisions.md`` §868).

    Without it the steps were read first and the instance's insert then waited
    on the row (its foreign key takes ``FOR KEY SHARE``) while someone's seats
    were handed over, and landed with the old steps, naming an account that is
    gone. ``FOR KEY SHARE`` here would not do: an edit's ``UPDATE`` leaves the
    key alone and does not conflict with it. Creates share the lock with each
    other; an edit waits for the ones in flight. An invoice's own row is
    always taken before this one, here and in ``services/approval_handover``."""
    for _ in range(3):
        defn = await get_or_create_workflow_definition(db, organization_id, entity_id)
        current = (
            await db.execute(
                select(WorkflowDefinition)
                .where(WorkflowDefinition.id == defn.id, WorkflowDefinition.is_active.is_(True))
                .with_for_update(read=True)
                .execution_options(populate_existing=True)
            )
        ).scalar_one_or_none()
        if current is not None:
            return current
        # Switched off while its lock was awaited: another one governs now.
    return defn


async def create_workflow_instance(
    db: AsyncSession,
    invoice: Invoice,
    *,
    experiment: bool = True,
    late: bool = False,
    definition: WorkflowDefinition | None = None,
) -> WorkflowInstance:
    """Freeze the active workflow onto ``invoice``. Every path that creates an
    invoice calls this in the same transaction (decisions §891; pinned by
    ``tests/test_invoice_workflow_instance.py``).

    ``experiment=False`` keeps the invoice out of a running A/B experiment: one
    that is not entering the workflow now is no evidence about either arm.
    ``late=True`` is for an invoice stored earlier without an instance: it
    joins no experiment either, and is marked :data:`CREATED_LATE_KEY`.
    ``definition`` is :func:`definition_to_freeze`'s answer for this entity,
    when the caller already holds it. Many invoices created together go
    through :func:`create_workflow_instances`."""
    defn = definition or await definition_to_freeze(db, invoice.organization_id, invoice.entity_id)
    snapshot = defn.steps_config
    if experiment and not late:
        snapshot = (await _experiment_snapshots(db, [invoice], defn)).get(invoice.id, snapshot)
    instance = WorkflowInstance(
        correlation_id=invoice.correlation_id,
        definition_id=defn.id,
        invoice_id=invoice.id,
        current_step=0,
        state="active",
        steps_config_snapshot=snapshot,
    )
    if late:
        # Set only then: an explicit None would be stored as JSON null.
        instance.state_data = {CREATED_LATE_KEY: True}
    db.add(instance)
    await db.flush()
    return instance


async def _experiment_snapshots(
    db: AsyncSession, invoices: Sequence[Invoice], defn: WorkflowDefinition
) -> dict[uuid.UUID, dict]:
    """A/B testing: the steps to freeze instead of ``defn``'s, per invoice id,
    for each of ``invoices`` a running experiment on ``defn`` takes. An invoice
    is deterministically assigned to a variant and that variant's config is
    frozen onto its snapshot (respecting the per-invoice snapshot invariant).

    Best-effort: a failure here never blocks invoice creation. Nobody is then
    assigned (the runtime records nothing when it raises) and every invoice
    falls back to the live definition's config."""
    try:
        from app.services.workflow_experiments_runtime import assign_experiment_variants

        return await assign_experiment_variants(db, invoices, defn)
    except Exception:  # noqa: BLE001 — experiment routing must never break creation
        _log.exception("workflow-experiment assignment failed; using live config")
        return {}


async def create_workflow_instances(
    db: AsyncSession,
    invoices: Sequence[Invoice],
    *,
    definition: WorkflowDefinition,
    settled: Collection[Invoice] = (),
) -> list[WorkflowInstance]:
    """:func:`create_workflow_instance` for many invoices of one entity created
    in this transaction, such as a file's rows (decisions §943). One instance
    each, in the order given.

    ``definition`` is :func:`definition_to_freeze`'s answer for their entity,
    asked by the caller as late as it can be: the row stays share-locked until
    the transaction commits, and a running experiment's row is locked from
    here to the same commit. So what is done under those locks is kept to one
    read of the experiment, one write of its ``assignments`` for the whole
    batch, and one flush that inserts every instance, rather than a read, a
    rewrite of the growing map and an insert per invoice.

    ``settled`` holds the invoices that are history: one went through nobody's
    steps here and has none left, so its instance is ``completed`` from the
    start and it joins no experiment (``experiment=False`` on the one-invoice
    door). Every other invoice gets the arm it would have been given alone."""
    if not invoices:
        return []
    over = {id(invoice) for invoice in settled}
    eligible = [invoice for invoice in invoices if id(invoice) not in over]
    variants = await _experiment_snapshots(db, eligible, definition) if eligible else {}
    instances = [
        WorkflowInstance(
            correlation_id=invoice.correlation_id,
            definition_id=definition.id,
            invoice_id=invoice.id,
            current_step=0,
            state="completed" if id(invoice) in over else "active",
            steps_config_snapshot=variants.get(invoice.id, definition.steps_config),
        )
        for invoice in invoices
    ]
    for instance in instances:
        db.add(instance)
    await db.flush()
    return instances


async def get_workflow_instance(db: AsyncSession, invoice_id: uuid.UUID) -> WorkflowInstance | None:
    result = await db.execute(
        select(WorkflowInstance).where(WorkflowInstance.invoice_id == invoice_id)
    )
    return result.scalar_one_or_none()


async def ensure_workflow_instance(db: AsyncSession, invoice: Invoice) -> WorkflowInstance | None:
    """``invoice``'s workflow instance, created now when it has none.

    An invoice stored before every path created one is given it by the first
    write that has to record something on it: its approval, its entry into
    review, its rejection, its push to the ERP, a failed read taken over by
    hand (decisions §891). It freezes the active definition, which is what
    ``review.resolve_approval_config`` had been answering every reader with, so
    nothing they were shown changes. It is marked :data:`CREATED_LATE_KEY`, and
    whoever the audit trail says keyed the bill by hand joins its segregation
    set (:func:`_stamp_recorded_keyers`). Only writers call this; a page never
    does.

    ``None`` when the workspace has no active definition: there is nothing to
    freeze, and an approval must not be what makes one appear."""
    instance = await get_workflow_instance(db, invoice.id)
    if instance is not None:
        return instance
    # One per invoice: a second writer waits here, then finds the first's. The
    # invoice's row before the definition's, as every door takes them.
    # The row's two clocks are read here, from the row and not the loaded
    # object: an attribute a flush expired would lazy-load, which raises under
    # the async ORM.
    last_written, stamped = (
        await db.execute(
            select(Invoice.updated_at, Invoice.entered_review_at)
            .where(Invoice.id == invoice.id)
            .with_for_update()
        )
    ).one_or_none() or (None, None)
    instance = await get_workflow_instance(db, invoice.id)
    if instance is not None:
        return instance
    in_review = invoice.status is InvoiceStatus.ready_for_review
    # Read before anything below writes the row and moves `updated_at`.
    entered_review = (
        await _entered_review_at(db, invoice, stamped=stamped, last_written=last_written)
        if in_review
        else None
    )
    await _stamp_recorded_keyers(db, invoice)
    if (
        await resolve_active_workflow_definition(db, invoice.organization_id, invoice.entity_id)
        is None
    ):
        return None
    instance = await create_workflow_instance(db, invoice, late=True)
    if in_review:
        # Already in review: the step whose age the escalation sweep reads,
        # opened as of when the invoice entered review, not as of this write
        # (decisions §941).
        await create_workflow_step(db, instance, "approval", opened_at=entered_review)
        instance.current_step = 1
    return instance


async def _entered_review_at(
    db: AsyncSession,
    invoice: Invoice,
    *,
    stamped: datetime | None,
    last_written: datetime | None,
) -> datetime | None:
    """When ``invoice`` entered the review it is waiting in, for an invoice that
    has no approval step to say so (decisions §941, §978).

    Two records, and the later of them. The audit trail's latest move into
    ``ready_for_review``: every transition writes one
    (:func:`transition_invoice`). And the row's own ``entered_review_at`` (``stamped``), which
    the status assignment itself stamps (``Invoice._stamp_pending_since``) in
    the transition's transaction. Neither alone is enough. The trail's newest
    row can be missing where a queue worker writes it
    (``FEOH_AUDIT_MODE=lambda``: not yet landed, or dead-lettered), and the row
    before it is an earlier round of review; the column is NULL on a row that
    entered review before it existed, and stale on one a release without it
    moved. Each is a real entry into review, so neither is later than the
    latest one, and the later of the two is the closest to it. ``stamped`` is
    the column as the caller read it under the row's lock.

    Where both hold nothing, ``last_written`` (the row's ``updated_at``) stands
    in. The move into review wrote the row, and every later write only moves it
    forward, so it is never earlier than the truth: a level can be passed on
    late on it, never early. ``None`` when nothing is known; the step then
    opens now."""
    recorded = (
        await db.execute(
            select(func.max(AuditLog.created_at)).where(
                AuditLog.correlation_id == invoice.correlation_id,
                AuditLog.entity_id == invoice.id,
                AuditLog.entity_type == "invoice",
                AuditLog.details["new_status"].astext == InvoiceStatus.ready_for_review.value,
            )
        )
    ).scalar_one_or_none()
    return _latest_entry(recorded, stamped) or last_written


def _latest_entry(*entries: datetime | None) -> datetime | None:
    """The latest of the recorded entries into review; ``None`` when none is
    recorded (decisions §978)."""
    known = [entry for entry in entries if entry is not None]
    return max(known) if known else None


async def create_workflow_step(
    db: AsyncSession,
    instance: WorkflowInstance,
    step_type: str,
    *,
    assigned_to: uuid.UUID | None = None,
    opened_at: datetime | None = None,
) -> WorkflowStep:
    # Normalise to the canonical step type BEFORE persisting. Callers pass a mix
    # of canonical names and legacy aliases ("upload"/"review"/"erp_push"); if we
    # stored the raw alias, queries that filter on the canonical name (e.g. the
    # dashboard pending-approvals / analytics / assistant lookups for
    # step_type == "approval") would silently miss alias-named rows. Storing the
    # resolved name keeps the persisted data consistent across all call sites
    # (and matches what scripts/seed.py writes).
    #
    # `canonical_step_index` is the guard: it refuses a no-code builder type
    # (orchestration config, no place in the pipeline) and an unrecognised one
    # BY NAME, before anything is added to the session. The bare
    # `STEP_TYPES.index(resolved)` this replaces raised
    # `ValueError: list.index(x): x not in list` — a 500 naming neither the
    # value nor the reason.
    resolved = resolve_step_type(step_type)
    step_number = canonical_step_index(resolved)
    step = WorkflowStep(
        correlation_id=instance.correlation_id,
        instance_id=instance.id,
        step_number=step_number,
        step_type=resolved,
        assigned_to=assigned_to,
    )
    if opened_at is not None:
        # Only :func:`ensure_workflow_instance` passes one: a step for a review
        # that began before the step could be written.
        step.created_at = opened_at
    db.add(step)
    await db.flush()
    return step


async def complete_current_step(
    db: AsyncSession,
    instance: WorkflowInstance,
    action: str,
) -> WorkflowStep | None:
    """Mark the most recent incomplete step as completed."""
    result = await db.execute(
        select(WorkflowStep)
        .where(
            WorkflowStep.instance_id == instance.id,
            WorkflowStep.completed_at.is_(None),
        )
        .order_by(WorkflowStep.step_number.desc())
        .limit(1)
    )
    step = result.scalar_one_or_none()
    if step:
        step.action = action
        step.completed_at = datetime.now(UTC)
    return step


#: The audit actions of the doors that call :func:`record_hand_keying`.
_KEYING_ACTIONS = frozenset({"invoice.edited", "invoice.line_items_edited"})


def created_late(instance: WorkflowInstance | None) -> bool:
    """True for an instance created after its invoice was
    (:data:`CREATED_LATE_KEY`, decisions §891)."""
    return bool(instance is not None and (instance.state_data or {}).get(CREATED_LATE_KEY))


async def take_over_failed_read(
    db: AsyncSession,
    invoice: Invoice,
    *,
    actor_id: uuid.UUID | None,
    via: str,
) -> bool:
    """Move an invoice whose extraction failed back to draft for manual entry.

    The AI could not read the document, so a person keys it in; the invoice
    then needs the ordinary draft exits (Submit for review, `/complete`), which
    start from `new` only (decisions §697). Called through
    :func:`record_hand_keying` by the doors that key figures (`PATCH
    /invoices/{id}` and `PUT /invoices/{id}/line-items`, ``via="edit"`` /
    ``"line_items"``) and by `POST /bulk/status → new` (``via="bulk_status"``).
    A no-op, returning False, for anything but a never-approved `failed`
    invoice: a once-approved `failed` is a failed ERP push, recalled through
    `POST /{id}/recall-approval` instead.

    The workflow instance the failure marked `failed` is active again, marked
    :data:`KEYED_BY_HAND_KEY`, and its upload step closes as
    ``entered_manually``; the approval step (and its escalation clock) opens at
    the submit, as for any draft (:func:`open_review_step`). The move itself
    stamps nobody: who becomes a preparer is decided by what they key, in
    :func:`record_hand_keying`. The `extraction_failed` exception stays as it
    is: it records what happened and is resolved in the queue.
    """
    if invoice.status is not InvoiceStatus.failed or ever_approved(invoice):
        return False
    # Before the marker: an invoice stored without an instance had nowhere to
    # keep it (decisions §891).
    instance = await ensure_workflow_instance(db, invoice)
    await transition_invoice(
        db,
        invoice,
        InvoiceStatus.new,
        actor_id=actor_id,
        action_name=MANUAL_ENTRY_ACTION,
        details={"via": via},
    )
    if instance is not None:
        instance.state = "active"
        # A new dict, not an in-place update: the JSONB column does not track
        # mutation.
        instance.state_data = {**(instance.state_data or {}), KEYED_BY_HAND_KEY: True}
        await complete_current_step(db, instance, "entered_manually")
    return True


async def keyed_by_hand(db: AsyncSession, invoice: Invoice) -> bool:
    """True when this invoice's figures were keyed in by hand after its AI read
    failed (:data:`KEYED_BY_HAND_KEY`, decisions §697).

    The audit trail answers where the marker cannot: a bill taken over while it
    had no instance to carry one (decisions §891)."""
    instance = await get_workflow_instance(db, invoice.id)
    if instance is not None and (instance.state_data or {}).get(KEYED_BY_HAND_KEY):
        return True
    taken_over = await db.scalar(
        select(AuditLog.id)
        .where(
            AuditLog.correlation_id == invoice.correlation_id,
            AuditLog.entity_id == invoice.id,
            AuditLog.action == MANUAL_ENTRY_ACTION,
        )
        .limit(1)
    )
    return taken_over is not None


async def _stamp_recorded_keyers(db: AsyncSession, invoice: Invoice) -> None:
    """Add to the segregation set whoever the audit trail says keyed this bill by
    hand while it was a draft: what :func:`record_hand_keying` stamps, for a bill
    keyed while it had no instance to say so (decisions §891). A no-op for every
    bill that was never taken over."""
    from app.services.approval_chain import add_implicated_actor

    for keyer in (await recorded_keyers_by_invoice(db, [invoice])).get(invoice.id, ()):
        add_implicated_actor(invoice, keyer)


async def recorded_keyers_by_invoice(
    db: AsyncSession, invoices: Collection[Invoice]
) -> dict[uuid.UUID, tuple[uuid.UUID, ...]]:
    """``{invoice_id: keyers}``: whoever the audit trail says keyed each bill by
    hand while it was a draft (:func:`keyers_in_trail`), in one query for the
    lot. Only bills the trail shows taken over (:data:`MANUAL_ENTRY_ACTION`) have
    their trail read; every other invoice is absent.

    The one reading of the trail: :func:`ensure_workflow_instance` stamps what
    it answers when it gives an invoice its instance, and the review verdict
    judges an invoice still without one as if it had (decisions §891, §955)."""
    if not invoices:
        return {}
    by_id = {inv.id: inv for inv in invoices}
    taken_over = select(AuditLog.entity_id).where(
        AuditLog.entity_type == "invoice",
        AuditLog.entity_id.in_(list(by_id)),
        AuditLog.action == MANUAL_ENTRY_ACTION,
    )
    rows = (
        await db.execute(
            select(
                AuditLog.entity_id,
                AuditLog.correlation_id,
                AuditLog.action,
                AuditLog.actor_id,
                AuditLog.details,
            )
            .where(
                AuditLog.entity_type == "invoice",
                AuditLog.entity_id.in_(taken_over),
                AuditLog.correlation_id.in_({inv.correlation_id for inv in invoices}),
            )
            .order_by(AuditLog.created_at)
        )
    ).all()
    trails: dict[uuid.UUID, list] = {}
    for entity_id, correlation_id, action, actor_id, details in rows:
        # The invoice's own correlation id, as the single read had it.
        if by_id[entity_id].correlation_id == correlation_id:
            trails.setdefault(entity_id, []).append((action, actor_id, details))
    return {invoice_id: keyers_in_trail(trail) for invoice_id, trail in trails.items()}


def keyers_in_trail(
    trail: Iterable[tuple[str, uuid.UUID | None, dict | None]],
) -> tuple[uuid.UUID, ...]:
    """Whoever an invoice's trail, ``(action, actor_id, details)`` oldest first,
    shows keying it by hand while it was a draft, in the order they first did.
    Empty for a bill never taken over."""
    keyers: list[uuid.UUID] = []
    taken_over = keying = False
    for action, actor_id, details in trail:
        details = details or {}
        if action == MANUAL_ENTRY_ACTION:
            taken_over = keying = True
            # The bulk move keys nothing; the other two doors move the bill
            # because their caller keyed it.
            keyed = details.get("via") != "bulk_status"
        else:
            keyed = keying and action in _KEYING_ACTIONS
        if keyed and actor_id is not None and actor_id not in keyers:
            keyers.append(actor_id)
        # Out of draft an edit is a reviewer's correction; back in draft, once
        # the bill was taken over, it keys figures again.
        moved_to = details.get("new_status")
        if moved_to is not None:
            keying = taken_over and moved_to == InvoiceStatus.new.value
    return tuple(keyers)


async def record_hand_keying(
    db: AsyncSession,
    invoice: Invoice,
    *,
    actor_id: uuid.UUID | None,
    via: str,
) -> None:
    """A content edit's part in a failed read keyed by hand (decisions §697).

    Called by every door that changes the figures a person keys from the
    document (`PATCH /invoices/{id}` with a field diff, `PUT /line-items` that
    moved a line), after the change. A never-approved `failed` invoice is taken
    over to draft first (:func:`take_over_failed_read`). Then, while the
    invoice is a draft keyed by hand, the editor joins its segregation set,
    whatever their role: keying a document nobody read is authoring it, as an
    upload would have been, so they may not approve it nor have the amount
    floor approve it for them. That is keyed on the bill, so the bulk move to
    draft, a second keyer and a line-only keyer all land here alike.

    An edit the doors accept on a `pending` invoice is the same act: they refuse
    one while a read is under way (`api/invoice_entry.refuse_edit_under_a_read`,
    §996), so no read is coming and the editor is keying the document. It is
    stamped at once, because the reaper later moves the bill to `failed` and a
    bulk move to draft names nobody.

    Not stamped once it leaves draft: a manage-role edit at review is
    approve-with-corrections, as on any invoice (`api/invoice_entry.
    stamp_entry_editor`), and `/complete`'s floor never approves a bill keyed
    by hand in any case.
    """
    taken_over = await take_over_failed_read(db, invoice, actor_id=actor_id, via=via)
    if actor_id is None:
        return
    if invoice.status is InvoiceStatus.pending:
        from app.services.approval_chain import add_implicated_actor

        add_implicated_actor(invoice, actor_id)
        return
    if invoice.status is not InvoiceStatus.new:
        return
    # `taken_over` itself, not only the marker: with no active workflow there is
    # no instance to carry one, and the keyer is a preparer all the same.
    if taken_over or await keyed_by_hand(db, invoice):
        from app.services.approval_chain import add_implicated_actor

        add_implicated_actor(invoice, actor_id)


async def advance_workflow(
    db: AsyncSession,
    instance: WorkflowInstance,
    next_step_type: str,
    *,
    action: str,
    assigned_to: uuid.UUID | None = None,
) -> WorkflowStep:
    """Complete the current step and create the next one."""
    # Resolve BEFORE closing the current step: this used to run after
    # `complete_current_step`, so a step type the pipeline can't drive left the
    # current step closed with no successor opened — a permanently stranded
    # instance — on its way to raising.
    resolved_next = resolve_step_type(next_step_type)
    next_index = canonical_step_index(resolved_next) - 1
    await complete_current_step(db, instance, action)
    instance.current_step = next_index
    new_step = await create_workflow_step(db, instance, next_step_type, assigned_to=assigned_to)
    return new_step


async def open_review_step(db: AsyncSession, instance: WorkflowInstance, *, action: str) -> None:
    """Open the approval step for an invoice entering review from draft, unless
    one is already open.

    `POST /invoices/{id}/complete`'s submit: an invoice entered by hand, or an
    entry-only uploader's read that landed back in draft (decisions §667), has
    no open approval step yet, and the escalation sweep reads that step's
    ``created_at`` as the moment the invoice entered review.
    """
    open_approval = (
        await db.execute(
            select(WorkflowStep.id)
            .where(
                WorkflowStep.instance_id == instance.id,
                WorkflowStep.step_type.in_(("approval", "review")),
                WorkflowStep.completed_at.is_(None),
            )
            .limit(1)
        )
    ).scalar_one_or_none()
    if open_approval is None:
        await advance_workflow(db, instance, "review", action=action)


async def complete_workflow(
    db: AsyncSession,
    instance: WorkflowInstance,
    action: str = "completed",
) -> None:
    """Mark the workflow as completed."""
    await complete_current_step(db, instance, action)
    # Create the final "done" step
    done_step = await create_workflow_step(db, instance, "done")
    done_step.action = "completed"
    done_step.completed_at = datetime.now(UTC)
    instance.current_step = len(STEP_TYPES) - 1
    instance.state = "completed"

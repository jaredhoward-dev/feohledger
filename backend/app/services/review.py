"""Review service — approve, reject, and resubmit invoices."""

import asyncio
import logging
import uuid
from collections.abc import Collection, Mapping
from decimal import Decimal
from typing import NoReturn

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.refusals import coded_refusal
from app.config import settings
from app.models.invoice import Invoice, InvoiceStatus
from app.schemas.money import json_money_string
from app.services.approval_chain import (
    ApproverLookup,
    SoleUserLookup,
    UnreadableApprovalStep,
)
from app.services.outside_answers import (
    NOTHING_ASKED,
    OutsideAnswerOutdated,
    OutsideAnswers,
    settle,
)
from app.services.rag import store_embedding
from app.services.vendor_priors import record_corrections
from app.services.workflow_engine import (
    advance_workflow,
    complete_current_step,
    create_workflow_step,
    ensure_workflow_instance,
    get_step_config,
    get_workflow_instance,
    transition_invoice,
)

_log = logging.getLogger(__name__)

# The approval money gates' refusal codes (`api/refusals.coded_refusal`). The
# two "exceeded" refusals carry every figure their sentence names as typed
# params (`_enforce_approval_thresholds._gate_params`); the misconfigured one
# names none. Siblings of `approval_chain.APPROVAL_*`.
APPROVAL_MAX_AMOUNT_EXCEEDED = "approval_max_amount_exceeded"
APPROVAL_MAX_AMOUNT_MISCONFIGURED = "approval_max_amount_misconfigured"
APPROVAL_CFO_REQUIRED = "approval_cfo_required"

#: Approve or reject asked of an invoice that is not awaiting review. The
#: single in-app doors (`POST /api/invoices/{id}/approve|reject`) refuse it with
#: this code — the email / Slack / Teams doors already refused it — and the
#: review verdict (:func:`review_refusals`) states it, so the invoice modal can
#: never offer a decision on an invoice that is not in review.
INVOICE_NOT_IN_REVIEW = "invoice_not_in_review"

# ── Recalling an approval (decisions §374) ─────────────────────────────────

#: `POST /api/invoices/{id}/recall-approval` on an invoice holding no approval
#: it can take back: anything but `approved`, or a `failed` ERP push after an
#: approval. ``params.status``. The clients hide the action on this code.
INVOICE_NOT_RECALLABLE = "invoice_not_recallable"
#: Refused because the ERP may already hold the invoice's bill: a confirmed
#: push (``erp_document_id``, or an approved invoice a void walked back from
#: ``posted_in_erp``), or a failed push that may have created one
#: (``services/erp.possibly_posted``). A bill there can be paid there, and
#: nothing in FeohLedger recalls it yet (``docs/followups.md``, void-erp).
INVOICE_RECALL_IN_ERP = "invoice_recall_in_erp"
#: Refused because one of our rails is already paying the invoice: a live
#: payment (a staged, approved, exported or executed run) or a live virtual
#: card, read by ``erp_export_gate.live_claims`` (decisions §309 / §357).
#: ``params.claim`` is ``payment`` / ``virtual_card``.
INVOICE_RECALL_CLAIMED = "invoice_recall_claimed"
#: Refused because the approved document has already gone out over PEPPOL: a
#: live (not `failed`) outbound ``peppol_transmissions`` row. The receiver's
#: Access Point holds the approved figures and nothing un-sends them; a
#: transmitted e-invoice is corrected by a credit note and a new document,
#: never a silent edit (decisions §573). A `sending` row counts — its outcome
#: is unknown, so it fails closed as an unknown ERP push does.
INVOICE_RECALL_PEPPOL_TRANSMITTED = "invoice_recall_peppol_transmitted"
#: Refused because the invoice was routed inter-company and its mirror payable
#: under the counterparty entity is still unsigned (never approved, nothing
#: paying it): the mirror carries this invoice's approved amount and
#: segregation set, copied at routing. Delete the mirror, then recall, and
#: route again once re-approved — routing copies the corrected figures and the
#: then-current set afresh (decisions §573).
INVOICE_RECALL_MIRROR_UNSIGNED = "invoice_recall_mirror_unsigned"
#: Refused because the mirror has progressed past that: it was approved under
#: the counterparty entity, or one of our rails is paying it. Its copy of the
#: figures has been signed, so the pair is corrected by a credit memo on each
#: side, not by reopening one (decisions §573).
INVOICE_RECALL_MIRROR_PROGRESSED = "invoice_recall_mirror_progressed"
#: Refused because the invoice IS an inter-company mirror: its figures are
#: copied from the originating invoice under the other entity, so correcting
#: it alone leaves the pair disagreeing. Delete it and correct the original
#: (decisions §573).
INVOICE_RECALL_IS_MIRROR = "invoice_recall_is_mirror"
#: Recall refused: someone the frozen approval steps name can no longer approve
#: here, and without them nobody could approve the invoice again (409).
#: ``params.reason``: ``recaller`` (someone else may recall it) or ``departed``
#: (``workflow_approvers.nobody_left_to_approve``, decisions §873).
INVOICE_RECALL_NO_APPROVER = "invoice_recall_no_approver"
_RECALL_NO_APPROVER_MESSAGES = {
    "recaller": (
        "This invoice can't be approved again without your approval, and whoever recalls "
        "an approval can't approve the invoice again. Ask someone else who can approve "
        "invoices to recall it."
    ),
    "departed": (
        "This invoice needs the approval of people who can no longer approve in this "
        "workspace, so nobody could approve it again. Give one of them approval access "
        "again, or delete the invoice and enter it again."
    ),
}

_KEEPS_ITS_STEPS = (
    "This invoice keeps the steps it was entered with, so correcting the workflow "
    "doesn't change them. "
)
_WAY_OUT_MESSAGES = {
    "reenter": _KEEPS_ITS_STEPS
    + "Once the workflow is right, delete the invoice and enter it again.",
    "replace_steps": _KEEPS_ITS_STEPS
    + "Once the workflow is right, an admin can open this invoice on the website and choose "
    "Replace Approval Steps.",
}

_RECALL_CLAIM_MESSAGES = {
    "payment": (
        "FeohLedger is already paying this invoice: it has a live payment. Cancel its "
        "payment run or void the payment before recalling the approval."
    ),
    "virtual_card": (
        "A virtual card has been issued to pay this invoice. Cancel the card before "
        "recalling the approval."
    ),
}


#: ``session.info`` key: the lock that runs one transaction's embedding jobs one
#: at a time, so a bulk approval never holds all of its documents in memory.
_EMBEDDING_LOCK_KEY = "_feoh_embedding_lock"


def _schedule_embedding(db: AsyncSession, invoice: Invoice) -> None:
    """Queue the invoice's RAG embedding for after THIS transaction commits.

    Reading the document and embedding it take as long as object storage and
    the embedding provider do, and an approval holds the invoice, its workflow
    instance and, when it has just given the invoice one, its workflow
    definition (decisions §891). A refused or rolled-back approval stores
    nothing."""
    if not settings.rag_enabled or not invoice.file_key:
        return
    from app.database import in_dispatch_scope
    from app.services.post_commit import enqueue_post_commit

    if in_dispatch_scope():
        # The job would run inline while the committing session holds the scope's
        # one connection (`erp_send.schedule_auto_send`). No approval door runs
        # in one; best-effort, so none is stored rather than waiting it out.
        _log.warning("RAG embedding not queued for %s: dispatcher scope", invoice.id)
        return
    # The engine the approval ran on: the same tenant database.
    bind, invoice_id = db.bind, invoice.id
    lock = db.info.setdefault(_EMBEDDING_LOCK_KEY, asyncio.Lock())
    enqueue_post_commit(
        db, lambda: _store_embedding_of(bind, invoice_id, lock), name="rag-embedding"
    )


async def _store_embedding_of(bind, invoice_id: uuid.UUID, lock: asyncio.Lock) -> None:
    """Read the approved invoice's document and upsert its embedding, on a
    session of its own that holds no connection while it waits on either
    provider. Best-effort: the approval stands whatever happens here."""
    async with lock, AsyncSession(bind, expire_on_commit=False) as db:
        invoice = await db.get(Invoice, invoice_id)
        if invoice is None:
            return
        await db.commit()
        file_bytes = await _fetch_invoice_bytes(invoice)
        if file_bytes:
            await store_embedding(db, invoice, file_bytes=file_bytes)
            await db.commit()


async def _fetch_invoice_bytes(invoice: Invoice) -> bytes | None:
    """Best-effort S3 fetch of the invoice file for RAG embedding.

    Returns None on any failure — RAG storage is a learning-side-effect, not
    a correctness requirement, so we never block the approval on it.
    """
    file_key = invoice.file_key
    if not file_key:
        return None
    try:
        # boto3 is blocking; `_get_object` runs it in a worker thread so an
        # approval never parks the event loop on an S3 round trip.
        from app.services.storage import _get_object

        content, _content_type = await _get_object(file_key)
        return content
    except Exception as exc:
        _log.warning("Failed to fetch bytes for RAG embedding of %s: %s", invoice.id, exc)
        return None


async def resolve_approval_config(
    db: AsyncSession,
    invoice: Invoice,
    instance=None,
) -> dict:
    """The approval-step config governing THIS invoice's approval.

    The frozen per-invoice snapshot first (the invariant: an in-flight invoice
    is governed by the config it entered under, not the live definition), and —
    only when there is no snapshot to read — the org's currently-active
    definition as a **fail-closed** fallback.

    That fallback is the whole point. Not every invoice has a
    ``WorkflowInstance``: every path that creates one makes it with its instance
    (decisions §891), but an older or directly-inserted row may have none until
    its next write. Returning ``{}`` there did not mean "no rules apply" — it meant the
    max-amount cap, the CFO gate, the structuring guard and the named-approver
    check were ALL skipped, so a $50,000 invoice that arrived by email cleared a
    $1,000 ``require_cfo_above`` on a lone ap_manager's approval. A money
    control must not be contingent on a bookkeeping row existing.

    Resolution is read-only (``resolve_active_workflow_definition``, never the
    get-or-CREATE variant) — a definition must never appear as a side effect of
    an approval. ``{}`` now means only "this org has no active definition, or
    its definition has no approval step", which is genuinely nothing to enforce.

    Pass ``instance`` when the caller already loaded it, to save a query.
    """
    if instance is None:
        instance = await get_workflow_instance(db, invoice.id)
    return _approval_step_of(await _governing_steps(db, invoice, instance))


async def _governing_steps(db: AsyncSession, invoice: Invoice, instance) -> dict | None:
    """The steps :func:`resolve_approval_config` reads the approval step from."""
    from app.services.workflow_engine import resolve_active_workflow_definition

    snapshot = getattr(instance, "steps_config_snapshot", None) if instance else None
    if not snapshot:
        defn = await resolve_active_workflow_definition(
            db, invoice.organization_id, getattr(invoice, "entity_id", None)
        )
        snapshot = defn.steps_config if defn else None
    return snapshot


def _approval_step_of(snapshot) -> dict:
    if not snapshot:
        return {}
    return get_step_config(snapshot, "approval") or {}


async def approval_configs_by_invoice(
    db: AsyncSession, invoices: Collection[Invoice], instances: Mapping[uuid.UUID, object]
) -> dict[uuid.UUID, dict]:
    """:func:`resolve_approval_config` for many invoices whose instances the
    caller already loaded (``instances``, keyed by invoice id; a missing key is
    an invoice with no instance). The snapshot where there is one; for the rest
    the active definition is resolved once per ``(organization, entity)``
    rather than once per invoice, so a backlog of older rows costs one
    lookup per entity."""
    from app.services.workflow_engine import resolve_active_workflow_definition

    active: dict[tuple, dict] = {}
    configs: dict[uuid.UUID, dict] = {}
    for inv in invoices:
        instance = instances.get(inv.id)
        snapshot = getattr(instance, "steps_config_snapshot", None) if instance else None
        if snapshot:
            configs[inv.id] = _approval_step_of(snapshot)
            continue
        key = (inv.organization_id, getattr(inv, "entity_id", None))
        if key not in active:
            defn = await resolve_active_workflow_definition(db, *key)
            active[key] = _approval_step_of(defn.steps_config if defn else None)
        configs[inv.id] = active[key]
    return configs


async def _enforce_approval_thresholds(
    db: AsyncSession,
    invoice: Invoice,
    actor_roles: set[str],
    *,
    org_settings: dict | None = None,
    approval_config: dict | None = None,
) -> bool:
    """Check approval thresholds from the workflow snapshot. Raises on violation;
    returns whether the CFO gate applies to the invoice, so every signature its
    chain still needs is a CFO's (:func:`cfo_signature_required`)."""
    from fastapi import HTTPException, status

    config = (
        approval_config
        if approval_config is not None
        else await resolve_approval_config(db, invoice)
    )
    if not config:
        return False

    # Compare on the money path with Decimal, never float — a float cast of the
    # invoice amount can misjudge a boundary amount against the CFO/max gate.
    amount = Decimal(str(invoice.amount or 0))

    # Structuring guard: a same-vendor rolling-window aggregate that can push
    # the effective amount over the max/CFO gate even though THIS invoice
    # alone doesn't cross it — closes the "split one big payable into several
    # small ones, each under threshold, with distinct invoice numbers so the
    # exact-match duplicate check never fires" bypass. See services/structuring.py.
    aggregate_amount = amount
    recent_spend = Decimal(0)
    # The invoice's OWN currency, or None when it records none (NULL, blank,
    # whitespace-only or malformed — the shared run-path predicate). Never a
    # "USD" stand-in: a code-less amount compared against a limit as dollars is
    # the §196 substitution inside the approval gate (decisions §466). The
    # gate below cannot express a None-currency figure in the limit's currency,
    # so both money gates fire for it (fail-closed), and the refusal's typed
    # params and English message state the figure bare (decisions §160 / §196).
    from app.services.payment_runs import payable_currency_code

    invoice_currency = payable_currency_code(getattr(invoice, "currency", None))
    params_currency = invoice_currency
    # The same rule for the English `message`, which several surfaces show as-is
    # (the email-action page, bulk-status skip reasons, agent rationales): a
    # code-less invoice's figure is stated bare, never as dollars.
    message_currency = f" {params_currency}" if params_currency else ""
    vendor_id = getattr(invoice, "vendor_id", None)
    structuring_window_days = 0
    structuring = None
    # No structuring aggregate for a code-less invoice: its own figure cannot
    # be expressed in the gate currency, so its gates fail closed anyway.
    if vendor_id is not None and invoice_currency is not None:
        from app.services.structuring import get_structuring_config, structuring_gate_amount

        s_cfg = get_structuring_config(org_settings)
        if s_cfg["enabled"]:
            structuring_window_days = s_cfg["window_days"]
            # Every currency in the window, each row at its own locked rate: a
            # vendor billing USD 6,000 and GBP 6,000 is not under a 10,000 gate.
            structuring = await structuring_gate_amount(
                db,
                invoice,
                amount=amount,
                window_days=structuring_window_days,
                org_settings=org_settings,
            )
            recent_spend = structuring.recent_face
            aggregate_amount = amount + recent_spend

    # Both money gates below are BARE NUMBERS denominated in the org's REPORTING
    # currency — the same convention `payments.cfo_approval_above` follows (see
    # `services/payment_controls.cfo_approval_decision`) and
    # `settings.expense_approval.cfo_threshold` follows. So the figure compared
    # is the aggregate expressed in that currency, at the rate already LOCKED on
    # this invoice row, not the amount as billed. Without it a GBP 9,000 invoice
    # (USD 11,400) sailed under a USD 10,000 `require_cfo_above` and was approved
    # with no CFO signature at all. With the structuring guard on, the figure is
    # `structuring_gate_amount`'s: this invoice and its same-currency window at
    # the invoice's lock, every other-currency group at its own lock.
    #
    # An invoice we cannot express in that currency reports `expressible=False`,
    # which `approval_chain`'s shared gate body reads as fail-CLOSED: the gate
    # fires and a human (a CFO, for the CFO gate) has to decide.
    from app.services.approval_chain import reporting_gate_amount

    #
    # A window row we cannot express (a NULL-currency sibling, §473, or one with
    # no locked rate) is the WINDOW's gap, not this invoice's: the gates
    # measure what is known (`structuring.known`), and the gap escalates to the
    # CFO gate below rather than tripping the hard max-amount cap, which no
    # role can clear and which would have blocked every other invoice of the
    # vendor for one unpriced sibling.
    window_gap = False
    if structuring is not None:
        gate_amount = structuring.known
        window_gap = structuring.window_inexpressible and gate_amount.expressible
    else:
        gate_amount = reporting_gate_amount(
            invoice, amount=aggregate_amount, org_settings=org_settings
        )
    gate_currency = gate_amount.currency

    # The structuring figures a refusal states. A window all in the invoice's
    # own currency is stated at face, as billed. One that holds another
    # currency has no face sum, so it is stated in the gate currency: the
    # window as converted, and the aggregate the gate actually measured. The
    # refusal's `structuring_currency` param names the currency either way.
    note_currency = params_currency
    if structuring is not None and structuring.mixed:
        recent_spend = structuring.recent_reporting
        aggregate_amount = gate_amount.amount
        note_currency = gate_currency
    note_currency_text = f" {note_currency}" if note_currency else ""

    def _structuring_applies(threshold_dec: Decimal) -> bool:
        return recent_spend > 0 and amount <= threshold_dec

    def _structuring_note(threshold_dec: Decimal) -> str:
        if not _structuring_applies(threshold_dec):
            return ""
        return (
            f" This invoice alone is under the threshold, but combined with "
            f"{recent_spend:,.2f}{note_currency_text} in other recent invoices from this "
            f"vendor (last {structuring_window_days} days) it totals "
            f"{aggregate_amount:,.2f}{note_currency_text}."
        )

    def _measured_differs() -> bool:
        return gate_amount.expressible and not (
            gate_amount.amount == aggregate_amount and invoice_currency == gate_currency
        )

    def _compared_note() -> str:
        """What was actually measured, when it isn't the billed figure."""
        if not gate_amount.expressible and invoice_currency is None:
            return (
                " This invoice records no currency, so it cannot be cleared against a limit "
                f"set in {gate_currency}."
            )
        if not gate_amount.expressible:
            return (
                f" This invoice could not be expressed in {gate_currency}, the currency the "
                f"limit is set in, so it cannot be cleared against it."
            )
        if not _measured_differs():
            return ""
        return (
            f" Measured as {gate_amount.amount:,.2f} {gate_currency} — the limit is set in "
            f"{gate_currency}."
        )

    def _gate_params(threshold_dec: Decimal | None) -> dict:
        """The typed half of a money-gate refusal — every figure its sentence
        names, as an exact string beside its currency, so a client states the
        sentence (and its two optional notes) in the reader's language and
        number format. A `None` is a note that does not apply; `limit` is
        `None` only when the threshold itself is malformed."""
        structuring = threshold_dec is not None and _structuring_applies(threshold_dec)
        return {
            "amount": json_money_string(amount),
            "currency": params_currency,
            "limit": json_money_string(threshold_dec) if threshold_dec is not None else None,
            "limit_currency": gate_currency,
            "recent_spend": json_money_string(recent_spend) if structuring else None,
            "aggregate_amount": json_money_string(aggregate_amount) if structuring else None,
            "window_days": structuring_window_days if structuring else None,
            "structuring_currency": note_currency if structuring else None,
            "expressible": gate_amount.expressible,
            "measured_amount": (
                json_money_string(gate_amount.amount) if _measured_differs() else None
            ),
        }

    # Both money gates below read the config through the shared fail-CLOSED
    # parsers in `approval_chain`. `steps_config` is a JSONB blob and
    # `POST /api/workflows/import` accepts it free-form (no Pydantic `Decimal`
    # field constrains it there), so a threshold can genuinely arrive as a
    # non-numeric string — and a bare `Decimal(str(...))` on it raises
    # InvalidOperation, which is a 500 on EVERY approval under that workflow,
    # legitimate ones included. A misconfigured money control must refuse
    # loudly, never crash and never silently skip itself.
    from app.services.approval_chain import _to_decimal, cfo_gate_applies, max_amount_gate_applies

    # Hard reject if over max. The parsed Decimal is used for BOTH the
    # comparison and the message; when it is unusable the gate still fires
    # (fail-closed) and the message names the misconfiguration instead of
    # formatting a value that would raise.
    max_amount = config.get("max_invoice_amount")
    if max_amount_gate_applies(max_amount, gate_amount):
        max_amount_dec = _to_decimal(max_amount)
        if max_amount_dec is None or not max_amount_dec.is_finite():
            way_out = await _way_out(
                db, invoice, await get_workflow_instance(db, invoice.id), org_settings=org_settings
            )
            detail = coded_refusal(
                APPROVAL_MAX_AMOUNT_MISCONFIGURED,
                f"The approval step has an unusable 'max_invoice_amount'. "
                f"{_WAY_OUT_MESSAGES[way_out]}"
                if way_out
                else "This workflow's approval step has an unusable 'max_invoice_amount'. "
                "Approval is blocked until an admin corrects the workflow definition.",
                way_out=way_out,
            )
        else:
            detail = coded_refusal(
                APPROVAL_MAX_AMOUNT_EXCEEDED,
                f"Invoice amount {amount:,.2f}{message_currency} exceeds maximum allowed "
                f"{max_amount_dec:,.2f} {gate_currency}."
                + _structuring_note(max_amount_dec)
                + _compared_note(),
                **_gate_params(max_amount_dec),
            )
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=detail)

    # CFO role gate for high-value invoices. `cfo_gate_applies` is the shared
    # fail-CLOSED parse: a configured-but-malformed `require_cfo_above` demands
    # CFO sign-off (never silently skips the gate) instead of raising an
    # InvalidOperation that would 500 every approval — even a legitimate CFO's —
    # and brick the queue on a single settings typo.
    cfo_threshold = config.get("require_cfo_above")
    # The gate reads `aggregate_amount`, not `amount`, so the structuring bypass
    # (split one payable into several under-threshold invoices from the same
    # vendor) can't walk under it either.
    over_limit = cfo_gate_applies(cfo_threshold, gate_amount)
    unpriced = window_gap and _money_gate_configured(cfo_threshold, max_amount)
    if unpriced and not over_limit and "cfo" not in actor_roles:
        # The known aggregate clears every limit, but the window holds spend we
        # could not price, so the vendor's real total is unknown: a CFO decides.
        threshold_dec = _to_decimal(cfo_threshold)
        if threshold_dec is not None and not threshold_dec.is_finite():
            threshold_dec = None
        params = _gate_params(threshold_dec)
        params["window_days"] = structuring_window_days
        params["structuring_inexpressible"] = True
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=coded_refusal(
                APPROVAL_CFO_REQUIRED,
                f"Another invoice from this vendor in the last {structuring_window_days} "
                f"days could not be expressed in {gate_currency}, the currency the limit "
                f"is set in, so this vendor's combined spend cannot be cleared against "
                f"it. CFO approval required.",
                **params,
            ),
        )
    if over_limit and "cfo" not in actor_roles:
        threshold_dec = _to_decimal(cfo_threshold)
        if threshold_dec is not None and not threshold_dec.is_finite():
            threshold_dec = None
        limit = (
            f"{threshold_dec:,.2f} {gate_currency}"
            if threshold_dec is not None
            else "the configured limit"
        )
        # A malformed threshold has no Decimal to measure the aggregate against,
        # so the note is omitted — the gate itself still fires (fail-closed).
        note = _structuring_note(threshold_dec) if threshold_dec is not None else ""
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=coded_refusal(
                APPROVAL_CFO_REQUIRED,
                f"Invoice amount {amount:,.2f}{message_currency} exceeds {limit}. "
                f"CFO approval required." + note + _compared_note(),
                **_gate_params(threshold_dec),
            ),
        )
    return over_limit or unpriced


async def cfo_signature_required(
    db: AsyncSession, invoice: Invoice, approval_config: dict, *, org_settings: dict | None
) -> bool:
    """Whether the CFO gate applies to ``invoice`` as it stands, asked of the
    gate itself as a CFO would meet it. ``False`` past the maximum amount too,
    where no role helps: that refusal is its own."""
    from fastapi import HTTPException

    if not _money_gate_configured(
        approval_config.get("require_cfo_above"), approval_config.get("max_invoice_amount")
    ):
        return False
    try:
        return await _enforce_approval_thresholds(
            db, invoice, {"cfo"}, org_settings=org_settings, approval_config=approval_config
        )
    except HTTPException:
        return False


def _escalation_will_come(
    instance,
    invoice: Invoice,
    approval_config: Mapping,
    *,
    changed_fields: Collection[str] = (),
) -> bool:
    """Whether the escalation sweep will reach ``invoice``'s chain, as
    ``approval_chain.refuse_before_escalation`` needs to know before it tells
    somebody to wait: the sweep is switched on, and it will find a chain to
    pass on.

    ``instance`` is the row as it was before this approval, ``None`` when there
    was none: a refusal takes back whatever the approval created. The same goes
    for a correction to a figure or a routing input, so with one the chain left
    behind may be another chain.

    **With an instance** the answer is read from its own frozen steps, never the
    live definition: it is active, and its approval step is a chain.

    **With none** the sweep still comes: its next tick gives an invoice in
    review its instance, frozen from the active workflow of its entity, and
    sweeps it in the same tick (``approval_escalation._give_instances_to_reviews``,
    decisions §941). So the answer is read from ``approval_config``, which the
    caller resolved through :func:`resolve_approval_config`: with no instance
    that is the active workflow's approval step, the steps the sweep will
    freeze and the reading its own ``_prepare_for_escalation`` then makes of
    them. Answering "no" here let a signature the level's escalation needed be
    spent in the minutes before that tick (decisions §972). An invoice outside
    review gets no instance from the sweep, and a workspace with no active
    workflow has no chain: both are "no", as before.
    """
    from app.config import settings
    from app.services.approval_chain import CHAIN_RESET_FIELDS

    if not settings.approval_escalation_enabled:
        return False
    if CHAIN_RESET_FIELDS.intersection(changed_fields):
        return False
    if instance is None:
        return awaiting_review(invoice) and _runs_as_chain(approval_config)
    step = _approval_step_of(getattr(instance, "steps_config_snapshot", None))
    return instance.state == "active" and _runs_as_chain(step)


def _runs_as_chain(approval_step: Mapping) -> bool:
    """Whether an approval step, as :func:`_approval_step_of` reads it from a
    frozen snapshot or from the active workflow, is run as a chain."""
    return approval_step.get("approver_strategy") == "chain"


async def _refuse_unreadable(
    db: AsyncSession | None,
    invoice: Invoice,
    instance,
    exc: UnreadableApprovalStep,
    *,
    org_settings: dict | None,
) -> NoReturn:
    """Raise :func:`_unreadable_refusal`."""
    raise await _unreadable_refusal(db, invoice, instance, exc, org_settings=org_settings) from exc


async def _unreadable_refusal(
    db: AsyncSession | None,
    invoice: Invoice,
    instance,
    exc: UnreadableApprovalStep,
    *,
    org_settings: dict | None,
):
    """:func:`_unreadable_step_refusal` for the steps governing ``invoice``: its
    snapshot, else the active workflow's, as :func:`resolve_approval_config`
    reads them."""
    steps = await _governing_steps(db, invoice, instance) if db is not None else None
    way_out = None
    if db is not None:
        way_out = await _way_out(db, invoice, instance, org_settings=org_settings)
    return _unreadable_step_refusal(steps, exc, way_out=way_out)


async def _way_out(
    db: AsyncSession, invoice: Invoice, instance, *, org_settings: dict | None
) -> str | None:
    """``params.way_out`` of a refusal for an unreadable approval step.
    ``replace_steps``: an admin can replace the invoice's own steps where it
    stands (``approval_steps_repair``, decisions §945). ``reenter``: the value
    is in those steps and that action is not open, as on an approved invoice
    whose recall is refused. ``None``: it is not in them."""
    from app.services.approval_steps_repair import approval_is_stuck

    if not await _keeps_unreadable_steps(db, instance):
        return None
    if awaiting_review(invoice) and approval_is_stuck(invoice, instance, org_settings=org_settings):
        return "replace_steps"
    return "reenter"


async def _keeps_unreadable_steps(db: AsyncSession, instance) -> bool:
    """Whether the unreadable step is in the invoice's own frozen copy, which
    correcting the workflow, or rejecting and resubmitting, does not change
    (decisions §885). Not when only the chain started
    from it is unreadable, and not for a copy this very transaction made
    (`approve_invoice` makes one before it refuses, and the refusal takes it
    back): then the active workflow still governs."""
    from app.models.workflow import WorkflowInstance
    from app.services.approval_chain import steps_are_unreadable

    snapshot = getattr(instance, "steps_config_snapshot", None) if instance else None
    if not snapshot or not steps_are_unreadable(_approval_step_of(snapshot)):
        return False
    # `created_at` and `now()` are both the start of their transaction.
    return bool(
        await db.scalar(
            select(WorkflowInstance.created_at < func.now()).where(
                WorkflowInstance.id == instance.id
            )
        )
    )


def _unreadable_step_refusal(
    snapshot: object, exc: UnreadableApprovalStep, *, way_out: str | None = None
):
    """The coded 409 for a stored approval step no approval can be decided on:
    the refusal an import or a restore of the same steps gets
    (``workflow_builder.approval_refusal``, decisions §883, §885).
    ``way_out`` is :func:`_way_out`'s answer."""
    from fastapi import HTTPException

    from app.services.workflow_builder import (
        WORKFLOW_APPROVAL_INVALID,
        _shown_number,
    )
    from app.services.workflow_step_types import clashing_steps, resolve_step_type

    steps = snapshot.get("steps") if isinstance(snapshot, dict) else None
    # Of two under different names, the one an import names: under the old name.
    found = (
        clashing_steps(steps)
        if exc.field == "type"
        else enumerate(steps if isinstance(steps, list) else [], start=1)
    )
    number = next(
        (
            _shown_number(step, position)
            for position, step in found
            if isinstance(step, dict) and resolve_step_type(step.get("type")) == "approval"
        ),
        1,
    )
    where = f"Step {number}" + (f", approval level {exc.level}" if exc.level else "")
    return HTTPException(
        status_code=409,
        detail=coded_refusal(
            WORKFLOW_APPROVAL_INVALID,
            f"{where}: the value of '{exc.field}' is not valid."
            + (f" {_WAY_OUT_MESSAGES[way_out]}" if way_out else ""),
            step=number,
            level=exc.level,
            field=exc.field,
            way_out=way_out,
        ),
    )


def _money_gate_configured(*thresholds) -> bool:
    """Whether any of the approval step's money limits is set at all (a
    malformed one counts, as ``approval_chain._money_gate_applies`` reads it:
    its gate fails closed). An unset limit is no control, so an unpriced window
    row has nothing to escalate past."""
    return any(t is not None for t in thresholds)


# ── The approval gates ─────────────────────────────────────────────────────
#
# `approve_invoice` and `review_refusals` (the verdict the invoice modal reads
# before it offers Approve) run THESE functions, so the page and the endpoint
# cannot disagree on who may approve what (issue #575 § One rule, one place).
# Each raises the coded HTTPException the endpoint answers with.


def awaiting_review(invoice: Invoice) -> bool:
    """Whether ``invoice`` awaits a review decision — the ONE predicate every
    review-decision door reads: the in-app approve / reject
    (:func:`refuse_unless_in_review`), the email, Slack and Teams action links,
    and the review verdict (:func:`review_refusals`)."""
    return invoice.status == InvoiceStatus.ready_for_review


def start_review_round(invoice: Invoice) -> None:
    """Count a new review round on ``invoice``'s own row: a rejection, a recall,
    or a discarded signed chain ended the last one. Called at each of those
    moments whether or not the invoice has a workflow instance, so a workspace
    with no active workflow still retires the earlier round's links (decisions
    §956). The instance's ``email_action_token.ROUND_COUNTERS`` are still
    written beside it where an instance exists."""
    invoice.review_round = (invoice.review_round or 0) + 1


async def review_round_of(db: AsyncSession, invoice: Invoice) -> int:
    """The invoice's review round: rounds ended by a rejection, a recall or a
    discarded signed chain. Read from the row (``invoices.review_round``,
    :func:`start_review_round`), and from the workflow instance's counters
    (``email_action_token.round_from_state_data``), taking the larger.

    The row is the record; the instance is read too because a deploy migrates
    while the previous release serves (``docs/database.md`` § Migration safety
    checks), and that release counts a round on the instance only. Without the
    larger of the two, a rejection in that window would leave the row one
    round behind, and a link from the round it ended would verify again. The
    migration copied every instance's count onto its row, so the two agree for
    every invoice the old release did not touch (decisions §956).

    The one reading both sides of an out-of-app approval use:
    :func:`approval_message_facts` when a message is minted, and the email,
    Slack and Teams doors against the locked row (decisions §379)."""
    from app.services.email_action_token import round_from_state_data

    instance = await get_workflow_instance(db, invoice.id)
    held = round_from_state_data(instance.state_data if instance is not None else None)
    return max(invoice.review_round or 0, held)


async def approval_message_facts(db: AsyncSession, invoice: Invoice) -> str:
    """``email_action_token.digest_of_invoice`` of ``invoice`` in its current
    review round: what every `invoice_assigned` notification binds its Approve /
    Reject actions to. A link minted in one round fails the facts check in any
    later one, so a recall or an in-app reject retires the earlier round's
    messages without anyone having to click them."""
    from app.services.email_action_token import digest_of_invoice

    return digest_of_invoice(invoice, review_round=await review_round_of(db, invoice))


def refuse_unless_in_review(invoice: Invoice) -> None:
    """409 ``invoice_not_in_review`` unless :func:`awaiting_review`.

    The single in-app approve / reject doors call it first; the email, Slack
    and Teams doors answer the same predicate in their own response shapes.
    ``POST /api/invoices/bulk/status`` calls it per row for an ``approved``
    target and reports a refusal as that row's coded skip (decisions §418);
    its ``rejected`` target is held to the same stage by the state machine,
    where ``ready_for_review → rejected`` is the only edge into ``rejected``.
    """
    from fastapi import HTTPException, status

    if not awaiting_review(invoice):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=coded_refusal(
                INVOICE_NOT_IN_REVIEW,
                "This invoice is not awaiting review, so it cannot be approved or rejected.",
            ),
        )


async def _identity_gates(
    invoice: Invoice,
    actor_id: uuid.UUID,
    approval_config: dict,
    *,
    db: AsyncSession | None = None,
    instance=None,
    org_settings: dict | None = None,
    sole_user: SoleUserLookup | None = None,
    approvers: ApproverLookup | None = None,
) -> None:
    """The gates read BEFORE any correction: segregation of duties (the
    invoice's implicated actors may not approve it) and the single-level
    named-approver gate.

    ``sole_user`` is the caller's per-request :class:`SoleUserLookup` (a page
    of verdicts, a bulk approve), so the ``params.sole_user`` hint costs one
    control-plane query per request rather than one per refused row; ``None``
    looks it up for this call alone. ``approvers`` is the same seam for the
    named approvers' delegates and standing (``approval_chain.ApproverLookup``).

    A segregation refusal of someone who holds a seat on a chain level that
    segregation leaves unable to clear (an ``all`` level, or an ``any`` level
    short of ``required``: ``approval_chain.segregation_conflicts``) keeps its
    code and sentence and also names the conflict in ``params``
    (``chain_conflict``, ``level``), so the refused approver is told their seat
    strands the invoice (decisions §606, §612)."""
    from fastapi import HTTPException

    from app.services.approval_chain import (
        APPROVAL_CHAIN_SEGREGATION_CONFLICT,
        chain_levels_for,
        check_level_approver,
        check_segregation,
        implicated_actors,
        refuse_unreadable_step,
        segregation_conflicts,
        specific_approver_ids,
    )

    # First, and whoever asks: nobody can approve a step that does not say who
    # decides, so no other refusal would tell the reader what to do.
    try:
        refuse_unreadable_step(approval_config)
    except UnreadableApprovalStep as exc:
        await _refuse_unreadable(db, invoice, instance, exc, org_settings=org_settings)
    try:
        check_segregation(invoice, actor_id, approval_config)
    except HTTPException as exc:
        if sole_user is None:
            sole_user = SoleUserLookup(actor_id, invoice.organization_id)
        if isinstance(exc.detail, dict) and await sole_user():
            # A one-person workspace has no one else to approve: the client
            # appends the way out (decisions §672).
            exc.detail = {
                **exc.detail,
                "params": {**(exc.detail.get("params") or {}), "sole_user": True},
            }
        if isinstance(exc.detail, dict):
            refused = implicated_actors(invoice)
            levels, start = chain_levels_for(
                instance, invoice, approval_config, org_settings=org_settings
            )
            held = [
                c
                for c in segregation_conflicts(levels, refused, start=start)
                if str(actor_id) in c["blocked_user_ids"]
            ]
            if held:
                exc.detail = {
                    **exc.detail,
                    "params": {
                        **(exc.detail.get("params") or {}),
                        "chain_conflict": APPROVAL_CHAIN_SEGREGATION_CONFLICT,
                        "level": held[0]["name"],
                    },
                }
            elif not exc.detail["params"].get("sole_user"):
                # Who CAN approve, as far as the step itself says: how many of
                # the seats this decision awaits (the `specific` step's
                # approvers, the current chain level's unsigned ones)
                # segregation leaves free AND whose holder could sign today —
                # an active user of this workspace holding `invoice.approve`.
                # A count only, so it names no one; a step that names nobody
                # adds nothing. A chain conflict or a one-person workspace
                # already says what to do instead (decisions §673).
                count = await _named_others(
                    instance,
                    invoice,
                    actor_id,
                    approval_config,
                    refused,
                    org_settings=org_settings,
                    approvers=approvers,
                )
                if count is not None:
                    exc.detail = {
                        **exc.detail,
                        "params": {**exc.detail["params"], "named_others": count},
                    }
        raise
    # "specific" restricts this step to the listed approver_ids (or their active
    # delegate) — the coarse require_permission(PERM_INVOICE_APPROVE) RBAC gate
    # on the endpoint only confirms the actor holds an approving role, not that
    # they are one of the named approvers.
    if approval_config.get("approver_strategy") == "specific":
        try:
            specific_ids = specific_approver_ids(approval_config)
        except UnreadableApprovalStep as exc:
            await _refuse_unreadable(db, invoice, instance, exc, org_settings=org_settings)
        await check_level_approver(
            specific_ids, actor_id, organization_id=invoice.organization_id, approvers=approvers
        )


async def _named_others(
    instance,
    invoice: Invoice,
    actor_id: uuid.UUID,
    approval_config: dict,
    refused: Collection[str],
    *,
    org_settings: dict | None,
    approvers: ApproverLookup | None,
) -> int | None:
    """``params.named_others`` for a segregation refusal: how many of the
    awaited named seats are neither the reader nor refused, and are held by an
    active user of the invoice's workspace with ``invoice.approve``. ``None``
    (no count) when the step names nobody, or when the lookup fails — a hint
    must never replace the refusal it decorates."""
    from app.services.approval_chain import active_approvers
    from app.services.review_notifications import awaiting_seats

    seats = awaiting_seats(instance, invoice, approval_config, org_settings)
    if not seats:
        return None
    candidates = {uid for uid in seats if uid not in refused and uid != str(actor_id)}
    if not candidates:
        return 0
    try:
        able = (
            await approvers.approvers(candidates, invoice.organization_id)
            if approvers is not None
            else await active_approvers(candidates, invoice.organization_id)
        )
    except Exception:  # noqa: BLE001 — the hint is optional; the refusal is not
        _log.warning("named_others lookup failed for invoice %s", invoice.id, exc_info=True)
        return None
    return len(candidates & able)


async def _figure_gates(
    db: AsyncSession,
    invoice: Invoice,
    *,
    actor_id: uuid.UUID,
    actor_roles: set[str],
    approval_config: dict,
    org_settings: dict | None,
    receipt_recorders: Collection[str] | None,
    inspection_recorders: Collection[str] | None,
) -> bool:
    """The gates read AFTER any correction: receiving ≠ approving, inspecting ≠
    approving, then the max-amount and CFO money gates.

    Receiving: whoever hand-recorded a live goods receipt on the invoice's PO
    may not approve it (decisions §267); inspecting: nor may whoever
    hand-recorded a quality inspection of those goods (decisions §404). Both
    after the corrections, so a ``po_number`` correction cannot re-point the
    invoice at a PO the approver received or inspected and slip past a set
    read for the old one. Not looked up at all when the step opted out of
    segregation. Each set is resolved up front (bulk approve), or ``None`` to
    look it up here.

    Returns whether the CFO gate applies (:func:`_enforce_approval_thresholds`).
    """
    from app.services.approval_chain import (
        check_inspection_segregation,
        check_receiving_segregation,
    )
    from app.services.approval_chain import inspection_recorders as lookup_inspection_recorders
    from app.services.approval_chain import receipt_recorders as lookup_receipt_recorders

    if approval_config.get("require_segregation", True) is not False:
        if receipt_recorders is None:
            receipt_recorders = await lookup_receipt_recorders(db, invoice)
        check_receiving_segregation(actor_id, receipt_recorders, approval_config)
        if inspection_recorders is None:
            inspection_recorders = await lookup_inspection_recorders(db, invoice)
        check_inspection_segregation(actor_id, inspection_recorders, approval_config)
    return await _enforce_approval_thresholds(
        db,
        invoice,
        actor_roles,
        org_settings=org_settings,
        approval_config=approval_config,
    )


async def _chain_level_gate(
    instance,
    invoice: Invoice,
    actor_id: uuid.UUID,
    approval_config: dict,
    *,
    org_settings: dict | None,
    db: AsyncSession,
    workflow_instance,
    approvers: ApproverLookup | None = None,
) -> int:
    """Route ``instance``'s chain against the invoice as it now stands and
    refuse an actor who is not the current level's named approver. Returns the
    current level's index.

    Initialises the chain on first approval — or, when the escalation sweep
    initialised it and nobody has approved yet, re-routes it against the
    CORRECTED invoice (``approval_chain.ensure_chain_routed``). No applicable
    level → single-level. Without the named-approver check, any actor holding
    the coarse RBAC permission could clear a level meant for a specific person
    (e.g. the named CFO), collapsing the SoD control the chain exists for.

    A chain stored with a value it cannot be decided on is refused, 409
    ``workflow_approval_invalid`` (:func:`_unreadable_step_refusal`), whoever
    asks: such a level never clears. ``workflow_instance`` is the invoice's own
    row, whose steps the refusal numbers; ``instance`` may be a scratch copy.
    """
    from app.services.approval_chain import (
        check_level_approver,
        ensure_chain_routed,
        refuse_unreadable_chain,
        started_chain,
    )

    try:
        # Before re-routing too: it copies a started level's approvers over.
        refuse_unreadable_chain(instance)
        ensure_chain_routed(instance, invoice, approval_config, org_settings=org_settings)
        refuse_unreadable_chain(instance)
        levels, current = started_chain(instance)
    except UnreadableApprovalStep as exc:
        await _refuse_unreadable(db, invoice, workflow_instance, exc, org_settings=org_settings)
    if current < len(levels):
        await check_level_approver(
            levels[current].get("approver_ids", []),
            actor_id,
            organization_id=invoice.organization_id,
            approvers=approvers,
        )
    return current


#: "Not looked up yet" for :func:`review_refusals`' ``instance`` — distinct
#: from ``None``, which is a looked-up invoice with no workflow instance.
_UNLOADED = object()


async def review_refusals(
    db: AsyncSession,
    invoice: Invoice,
    *,
    actor,
    org_settings: dict | None,
    instance=_UNLOADED,
    receipt_recorders: Collection[str] | None = None,
    inspection_recorders: Collection[str] | None = None,
    sole_user: SoleUserLookup | None = None,
    approval_config: dict | None = None,
    approvers: ApproverLookup | None = None,
    recorded_keyers: Collection[uuid.UUID] | None = None,
) -> dict[str, dict | None]:
    """What ``POST /approve`` and ``POST /reject`` would answer ``actor`` for
    ``invoice`` right now: ``{"approve": refusal | None, "reject": refusal |
    None}``, each refusal the coded ``{code, message, params}`` detail the
    endpoint would refuse with.

    The invoice modal reads this to decide whether to offer — and, when not,
    why not — the two review decisions, instead of restating any of their rules
    (issue #575). It is computed by running the gates the endpoint runs, in the
    endpoint's order, on an approval with no corrections (the modal's own
    corrections are submitted with the approval and re-gated there):

    * the permission ``require_permission(invoice.approve)`` checks;
    * :func:`refuse_unless_in_review`;
    * for an invoice still without a workflow instance, the segregation set
      the door judges once it has given it one: whoever the audit trail says
      keyed the bill by hand joins it (``workflow_engine.
      recorded_keyers_by_invoice``, decisions §891, §955), on a view of the
      invoice (``approval_chain.with_implicated_actors``), so nothing is
      written;
    * :func:`_identity_gates`, :func:`_figure_gates`;
    * for a chain, :func:`_chain_level_gate`,
      ``approval_chain.refuse_before_escalation`` and
      ``approval_chain.advance_approval_chain`` (level reuse, a seat a later
      level needs) on a SCRATCH copy
      of the workflow instance's state, so reading the verdict writes nothing.

    Deliberately NOT covered: the optimistic-concurrency check (it compares the
    version the page loaded, which this read IS), and a correction's own
    refusals (GL chart, applied-credit stranding), which depend on what the
    reviewer types.

    Reject has no segregation or threshold gate on the server — a reviewer may
    always send an invoice back — so its verdict is the permission and the
    review stage only.

    ``instance`` / ``receipt_recorders`` / ``inspection_recorders`` /
    ``sole_user`` / ``approval_config`` / ``approvers`` / ``recorded_keyers``
    let :func:`review_refusals_by_invoice` hand in a page's worth resolved up front
    (the same seam :func:`approve_invoice` gives bulk approve); left out, each
    is looked up here.
    """
    import copy
    from types import SimpleNamespace

    from fastapi import HTTPException

    from app.api.deps import holds_any_permission
    from app.api.permissions import PERM_INVOICE_APPROVE
    from app.api.refusals import refusal_of, role_not_permitted
    from app.services.approval_chain import (
        advance_approval_chain,
        delegated_seat,
        later_seat_signers,
        refuse_before_escalation,
        refused_at_later_levels,
    )

    if not holds_any_permission(actor, {PERM_INVOICE_APPROVE}):
        return {"approve": role_not_permitted(), "reject": role_not_permitted()}
    try:
        refuse_unless_in_review(invoice)
    except HTTPException as exc:
        refused = refusal_of(exc, fallback_code=INVOICE_NOT_IN_REVIEW)
        return {"approve": refused, "reject": refused}

    if instance is _UNLOADED:
        instance = await get_workflow_instance(db, invoice.id)
    if approval_config is None:
        approval_config = await resolve_approval_config(db, invoice, instance)
    if instance is None:
        # The door creates the instance before its gates, and that stamps the
        # trail's keyers (decisions §891, §955).
        if recorded_keyers is None:
            from app.services.workflow_engine import recorded_keyers_by_invoice

            recorded_keyers = (await recorded_keyers_by_invoice(db, [invoice])).get(invoice.id, ())
        from app.services.approval_chain import with_implicated_actors

        invoice = with_implicated_actors(invoice, recorded_keyers)
    actor_roles = {r.name for r in actor.roles} if actor.roles else set()
    try:
        await _identity_gates(
            invoice,
            actor.id,
            approval_config,
            db=db,
            instance=instance,
            org_settings=org_settings,
            sole_user=sole_user,
            approvers=approvers,
        )
        cfo_required = await _figure_gates(
            db,
            invoice,
            actor_id=actor.id,
            actor_roles=actor_roles,
            approval_config=approval_config,
            org_settings=org_settings,
            receipt_recorders=receipt_recorders,
            inspection_recorders=inspection_recorders,
        )
        if approval_config.get("approver_strategy") == "chain":
            # With no instance yet, the chain the approval would start: it
            # creates the instance from these same steps (decisions §891).
            scratch = SimpleNamespace(
                state_data=copy.deepcopy(instance.state_data or {}) if instance else {}
            )
            await _chain_level_gate(
                scratch,
                invoice,
                actor.id,
                approval_config,
                org_settings=org_settings,
                db=db,
                workflow_instance=instance,
                approvers=approvers,
            )
            seat_signers = await later_seat_signers(
                scratch, invoice, cfo_required=cfo_required, approvers=approvers
            )
            seat = await delegated_seat(
                db,
                scratch,
                invoice,
                actor.id,
                approval_config,
                receipt_recorder_ids=receipt_recorders,
                inspection_recorder_ids=inspection_recorders,
                approvers=approvers,
                seat_signers=seat_signers,
            )
            if _escalation_will_come(instance, invoice, approval_config):
                await refuse_before_escalation(
                    db,
                    scratch,
                    invoice,
                    actor.id,
                    approval_config,
                    on_behalf_of=seat,
                    seat_signers=seat_signers,
                    receipt_recorder_ids=receipt_recorders,
                    inspection_recorder_ids=inspection_recorders,
                    approvers=approvers,
                )
            advance_approval_chain(
                scratch,
                actor.id,
                on_behalf_of=seat,
                ineligible=await refused_at_later_levels(
                    db,
                    scratch,
                    invoice,
                    approval_config,
                    receipt_recorder_ids=receipt_recorders,
                    inspection_recorder_ids=inspection_recorders,
                ),
                seat_signers=seat_signers,
            )
    except HTTPException as exc:
        return {"approve": refusal_of(exc, fallback_code="approval_refused"), "reject": None}
    return {"approve": None, "reject": None}


async def review_refusals_by_invoice(
    db: AsyncSession,
    invoices: Collection[Invoice],
    *,
    actor,
    org_settings: dict | None,
    instances: Mapping[uuid.UUID, object] | None = None,
    approval_configs: Mapping[uuid.UUID, dict] | None = None,
    approvers: ApproverLookup | None = None,
) -> dict[uuid.UUID, dict[str, dict | None]]:
    """:func:`review_refusals` for a page of invoices — ``{invoice_id:
    {"approve", "reject"}}`` — with the per-invoice lookups batched.

    The rule is :func:`review_refusals`' own, run once per invoice; only its
    inputs are resolved up front: the workflow instances in one query, the
    approval configs (:func:`approval_configs_by_invoice`: one active-definition
    lookup per entity for the rows with no snapshot), the receiving and
    inspecting recorders through ``approval_chain.receipt_recorders_by_invoice``
    / ``inspection_recorders_by_invoice`` (bulk approve's batch), and one
    ``ApproverLookup`` so each named approver's delegate and standing is read
    once per call, not once per row. A caller that already loaded the
    instances, configs or lookup (the "awaiting my decision" queue) hands them
    in. The trail's hand keyers of the rows with no instance are read in one
    query too (``workflow_engine.recorded_keyers_by_invoice``, decisions §955).
    Only an invoice that reaches the gates needs any of it: a caller
    without ``invoice.approve`` and a row not awaiting review are answered
    before any lookup, so a page with neither pays nothing. What stays per row
    is the structuring guard's same-vendor spend when that guard is on.
    """
    from app.api.deps import holds_any_permission
    from app.api.permissions import PERM_INVOICE_APPROVE
    from app.models.workflow import WorkflowInstance
    from app.services.approval_chain import (
        cfo_seat_signers,
        chain_levels_for,
        inspection_recorders_by_invoice,
        receipt_recorders_by_invoice,
    )

    gated = (
        [inv for inv in invoices if awaiting_review(inv)]
        if holds_any_permission(actor, {PERM_INVOICE_APPROVE})
        else []
    )
    from app.services.workflow_engine import recorded_keyers_by_invoice

    receivers: dict[uuid.UUID, frozenset[str]] = {}
    inspectors: dict[uuid.UUID, frozenset[str]] = {}
    keyers: dict[uuid.UUID, tuple[uuid.UUID, ...]] = {}
    if gated:
        if instances is None:
            rows = await db.execute(
                select(WorkflowInstance).where(
                    WorkflowInstance.invoice_id.in_([inv.id for inv in gated])
                )
            )
            instances = {row.invoice_id: row for row in rows.scalars().all()}
        if approval_configs is None:
            approval_configs = await approval_configs_by_invoice(db, gated, instances)
        receivers = await receipt_recorders_by_invoice(db, gated)
        inspectors = await inspection_recorders_by_invoice(db, gated)
        keyers = await recorded_keyers_by_invoice(
            db, [inv for inv in gated if instances.get(inv.id) is None]
        )
    instances = instances or {}
    approval_configs = approval_configs or {}
    if approvers is None:
        approvers = ApproverLookup()
    # Only a CFO gets past the CFO gate to have their seat weighed against the
    # later levels', so only their page asks who else could sign those.
    if "cfo" in {r.name for r in actor.roles or ()}:
        chains = (
            chain_levels_for(
                instances.get(inv.id), inv, approval_configs[inv.id], org_settings=org_settings
            )[0]
            for inv in gated
            if approval_configs[inv.id].get("approver_strategy") == "chain"
            and _money_gate_configured(
                approval_configs[inv.id].get("require_cfo_above"),
                approval_configs[inv.id].get("max_invoice_amount"),
            )
        )
        levels = [level for chain in chains for level in chain]
        if levels:
            await cfo_seat_signers(levels, gated[0].organization_id, approvers)
    # One sole-user answer for the whole page, read only if a row is refused.
    # A page is one tenant's invoices, so one workspace: theirs.
    workspace_id = next((inv.organization_id for inv in invoices), None)
    sole_user = SoleUserLookup(actor.id, workspace_id)
    return {
        inv.id: await review_refusals(
            db,
            inv,
            actor=actor,
            org_settings=org_settings,
            instance=instances.get(inv.id),
            receipt_recorders=receivers.get(inv.id),
            inspection_recorders=inspectors.get(inv.id),
            sole_user=sole_user,
            approval_config=approval_configs.get(inv.id),
            approvers=approvers,
            recorded_keyers=keyers.get(inv.id, ()),
        )
        for inv in invoices
    }


#: Audit action for a multi-level chain whose recorded sign-offs were discarded
#: because the invoice's figures, payee or routing inputs changed under it.
APPROVAL_CHAIN_RESET_ACTION = "invoice.approval_chain_reset"


async def reset_signed_chain_on_change(
    db: AsyncSession,
    invoice: Invoice,
    *,
    actor_id: uuid.UUID,
    changed_fields: Collection[str],
    org_settings: dict | None,
    instance=None,
    approval_config: dict | None = None,
) -> bool:
    """Discard a multi-level chain's sign-offs when ``changed_fields`` (the
    columns an edit or a correction actually changed) touch
    ``approval_chain.CHAIN_RESET_FIELDS``, re-route it on the invoice as it now
    stands, and write an ``invoice.approval_chain_reset`` audit row.

    Without this, level 0 could sign $500, a PATCH (or the level-1 approver's
    approve-with-corrections) make it $50,000, and the chain complete on the
    $500 routing — never meeting its ``min_amount`` 10,000 level, and carrying
    a signature onto figures its signer never saw. The shared door for
    ``PATCH /api/invoices/{id}`` and :func:`approve_invoice`'s corrections
    path, which calls it before ``_chain_level_gate``.

    The re-routed chain is initialised at once, its clock starting now, so the
    escalation sweep does not read the invoice's original review-entry time as
    the new level 0's wait. ``instance`` must already be row-locked when
    passed; ``None`` loads and locks it here. Returns True when a chain was
    reset.

    Only an invoice still in review (:func:`awaiting_review`) has a chain in
    progress. Once it is approved the chain is the record of who approved it:
    ``approval_chain.approver_ids`` reads its sign-offs for the receiving,
    inspection and exception segregation checks (decisions §389, §401, §420),
    and ``PATCH`` still lets an approved (or failed-after-approval) invoice's
    GL coding be corrected. A recode there must neither drop those approvers
    out of the set nor open a new chain on an invoice nobody will review
    again, so it resets nothing. Changing the figures of an approved invoice is
    the recall's job (decisions §374), which clears the chain itself."""
    from app.services.approval_chain import (
        CHAIN_RESET_FIELDS,
        discard_signed_chain,
        init_chain_for_invoice,
    )
    from app.services.audit_dispatch import dispatch_audit

    reset_on = sorted(CHAIN_RESET_FIELDS & set(changed_fields))
    if not reset_on:
        return False
    from app.services.approval_steps_repair import restore_replaced_steps

    # Steps an admin replaced come back when this edit makes them apply again;
    # that starts the approval over by itself (decisions §945).
    held = instance if instance is not None else await get_workflow_instance(db, invoice.id)
    if await restore_replaced_steps(
        db, invoice, held, actor_id=actor_id, org_settings=org_settings
    ):
        return True
    if not awaiting_review(invoice):
        return False
    if instance is None:
        from app.models.workflow import WorkflowInstance

        instance = (
            await db.execute(
                select(WorkflowInstance)
                .where(WorkflowInstance.invoice_id == invoice.id)
                .with_for_update()
            )
        ).scalar_one_or_none()
    before = instance.state_data if instance is not None else None
    discarded = discard_signed_chain(instance)
    if not discarded:
        return False
    # A new review round, as a rejection or a recall starts one: every email,
    # Slack and Teams Approve link minted for the discarded chain binds the old
    # round, so it stops verifying (`email_action_token.round_from_state_data`).
    # The digest alone would not catch a GL / cost-centre / department recode.
    state = dict(instance.state_data or {})
    state["chain_reset_count"] = int(state.get("chain_reset_count") or 0) + 1
    instance.state_data = state
    start_review_round(invoice)
    if approval_config is None:
        approval_config = await resolve_approval_config(db, invoice, instance)
    rerouted = False
    if approval_config.get("approver_strategy") == "chain":
        try:
            rerouted = init_chain_for_invoice(
                instance, invoice, approval_config, org_settings=org_settings
            )
        except UnreadableApprovalStep as exc:
            # The refusal takes the change back, and the signed chain with it:
            # the way out is judged on that one.
            instance.state_data = before
            await _refuse_unreadable(db, invoice, instance, exc, org_settings=org_settings)
    await dispatch_audit(
        db,
        correlation_id=invoice.correlation_id,
        organization_id=invoice.organization_id,
        actor_id=actor_id,
        action=APPROVAL_CHAIN_RESET_ACTION,
        entity_type="invoice",
        entity_id=invoice.id,
        details={
            "changed_fields": reset_on,
            "discarded_approvals": discarded,
            "rerouted": rerouted,
        },
    )
    return True


async def approve_invoice(
    db: AsyncSession,
    invoice: Invoice,
    *,
    actor_id: uuid.UUID,
    actor_name: str,
    actor_roles: set[str] | None = None,
    corrections: dict | None = None,
    org_settings: dict | None = None,
    receipt_recorders: Collection[str] | None = None,
    inspection_recorders: Collection[str] | None = None,
    sole_user: SoleUserLookup | None = None,
    ahead: OutsideAnswers = NOTHING_ASKED,
) -> Invoice:
    """Approve ``invoice`` as ``actor_id`` — the one door every approval path
    (in-app single and bulk, email / Slack / Teams links, mobile, the exception
    agents) goes through, so every control below holds on all of them.

    ``receipt_recorders`` / ``inspection_recorders`` let bulk approve hand in
    the batch's ``approval_chain.receipt_recorders_by_invoice`` /
    ``inspection_recorders_by_invoice`` resolved up front; ``None`` looks them
    up here. Either way they are re-read after a correction, which can re-point
    the invoice at another PO. ``sole_user`` is the batch's one
    ``approval_chain.SoleUserLookup`` for the same reason.

    ``corrections`` re-run the invoice's checks, which can need an exchange
    rate or the anomaly model's verdict. Neither is ever asked for from here,
    under the caller's locks: ``ahead`` holds the answers in hand, and
    ``outside_answers.OutsideAnswerNeeded`` is raised when one is missing. The
    caller then rolls its whole transaction back, asks, and approves again from
    its lock (``with_outside_answers``, or the exception agents' coordinator;
    decisions §994). Without corrections nothing is asked.
    """
    from app.services.approval_chain import (
        advance_approval_chain,
        delegated_seat,
        later_seat_signers,
        refuse_before_escalation,
        refused_at_later_levels,
    )
    from app.services.invoice_warnings import reraise_holds_cleared_by_an_approver

    # Read the approval config: the invoice's frozen snapshot, falling back —
    # fail-CLOSED — to the org's active definition when it has none. See
    # `resolve_approval_config`. Resolved ONCE and threaded into
    # `_enforce_approval_thresholds` below, so the segregation / named-approver
    # gates and the money gates can never read different configs.
    # An invoice stored without an instance gets it first, or a chain would have
    # nowhere to record its levels (decisions §891).
    instance = await get_workflow_instance(db, invoice.id)
    had_instance = instance is not None
    if instance is None:
        instance = await ensure_workflow_instance(db, invoice)
    from app.services.approval_steps_repair import audit_restored_steps, put_back_replaced_steps

    # For a change that reached the figures by no edit door (a re-read). Put
    # back before the gates, which read the steps, and audited after the last of
    # them: in `lambda` audit mode a row is out of a rollback's reach at once
    # (decisions §1008).
    restored = await put_back_replaced_steps(db, invoice, instance, org_settings=org_settings)
    approval_config: dict = await resolve_approval_config(db, invoice, instance)

    # Segregation of duties + the single-level named-approver gate, before any
    # correction lands (`_identity_gates`, shared with `review_refusals`).
    await _identity_gates(
        invoice,
        actor_id,
        approval_config,
        db=db,
        instance=instance,
        org_settings=org_settings,
        sole_user=sole_user,
    )

    # Apply any field corrections FIRST, capturing a per-field before/after diff
    # for the audit trail (SOX change-history requirement). Money fields
    # serialise as string-Decimal inside the diff (build_field_diff handles the
    # typing).
    #
    # Order matters: corrections (which can include `amount`) must be applied
    # BEFORE threshold enforcement so the max-amount cap and the CFO gate are
    # evaluated against the POST-correction amount. Enforcing first would let a
    # reviewer approve a $100 invoice with corrections={"amount": 5000} and slip
    # past a $1000 cap / $500 CFO gate — the gate would read the stale $100.
    field_diff: dict = {}
    if corrections:
        from app.services.audit_access import build_field_diff
        from app.services.gl_chart import refuse_gl_codes_outside_chart

        # A GL correction is a coding decision like any other write, so it must
        # resolve in the invoice's own chart (shared ∪ its entity) — never
        # another entity's, and an active account of it whenever it has any
        # (decisions §194/§199) — refused BEFORE any correction is applied. This
        # is also the door the GL-coding exception agent approves through; its
        # coordinator turns the 422 into an escalation with this text as the
        # rationale, so a vendor's dominant historical code whose account has
        # since been retired escalates instead of being approved in.
        new_gl = corrections.get("gl_account")
        if new_gl and new_gl != invoice.gl_account:
            await refuse_gl_codes_outside_chart(
                db,
                organization_id=invoice.organization_id,
                entity_id=invoice.entity_id,
                codes=[new_gl],
            )

        # An invoice with a payment row keeps its amounts (decisions §857).
        from app.services.paid_invoice_freeze import (
            payee_of,
            refuse_money_edit_with_payments,
            refuse_payee_change_with_payments,
        )

        await refuse_money_edit_with_payments(
            db, invoice, header={f: v for f, v in corrections.items() if v is not None}
        )
        payee_before = payee_of(invoice)

        field_map = {"vendor": "vendor_name"}
        before: dict = {}
        after: dict = {}
        for field, value in corrections.items():
            if value is not None:
                attr = field_map.get(field, field)
                before[attr] = getattr(invoice, attr, None)
                setattr(invoice, attr, value)
                after[attr] = getattr(invoice, attr, None)
        diff_fields = list(after.keys())
        if after.get("vendor_name") != before.get("vendor_name"):
            invoice.vendor_name_origin = "given"  # typed here (decisions §1040)

        # Re-resolve the vendor LINK whenever the correction (re)saved the
        # vendor name and the link is stale or absent — the same rule
        # `PATCH /api/invoices/{id}` applies (`api/invoices.py`). `vendor_id`,
        # not `vendor_name`, is what the payment run reads the payee's bank
        # details from and what the credit-memo vendor guard compares against,
        # so approving a corrected vendor NAME without re-linking left
        # `Invoice.vendor_id` pointing at the PRE-correction vendor — a
        # display/payee mismatch of the same shape the PATCH-path fix already
        # closed, just missing on this one entry point into `approved`.
        # Blank name → no provable vendor → NULL (un-creditable / unpayable
        # until someone names the vendor again), mirroring the PATCH path.
        if "vendor_name" in after and (
            before.get("vendor_name") != invoice.vendor_name or invoice.vendor_id is None
        ):
            from app.services.vendor_matching import match_and_link_vendor

            before["vendor_id"] = invoice.vendor_id
            if (invoice.vendor_name or "").strip():
                await match_and_link_vendor(db, invoice, invoice.organization_id, source="manual")
            else:
                invoice.vendor_id = None
            after["vendor_id"] = invoice.vendor_id
            diff_fields.append("vendor_id")

        # The payee, judged on the link just resolved (decisions §857).
        await refuse_payee_change_with_payments(db, invoice, payee_before)

        # The PATCH path's applied-credit guard, for the same reason: a
        # corrected vendor, currency or amount must not strand a credit memo
        # already applied to this invoice (decisions §214). Unfiltered by field:
        # `corrections` is a bare dict internal callers also pass, and the guard
        # is a no-op query for an invoice with no applied memo.
        if after:
            from app.services.applied_credit_integrity import (
                refuse_edit_stranding_applied_credits,
            )

            await refuse_edit_stranding_applied_credits(
                db, invoice, currency_edited="currency" in after
            )

        # The invoice stands as it will be signed. A missing outside answer
        # ends the attempt here, before the correction is learned from, audited
        # or judged by the money gates, which read the rate (decisions §994).
        ahead = await settle(db, invoice, org_settings=org_settings, known=ahead)

        field_diff = build_field_diff(before, after, diff_fields)

        # Store vendor-consistent corrections in the correction cache so
        # future extractions from the same vendor pick up the right values.
        await record_corrections(db, invoice, corrections)

        # Recompute warnings + po_match against the CORRECTED fields. Without
        # this the approved invoice keeps the pre-correction artefacts: a
        # po_number correction leaves a stale `po_mismatch` warning and a failed
        # match against the old PO on the row, and a vendor_name correction skips
        # the duplicate check on the new value. The PATCH path already refreshes
        # after setattr; the approve path must too. Best-effort — a warnings
        # recompute must never break an otherwise-valid approval.
        from app.services.invoice_warnings import refresh_warnings

        try:
            await refresh_warnings(db, invoice, org_settings=org_settings, ahead=ahead)
        except OutsideAnswerOutdated:
            raise  # a check without its answer is never signed past
        except Exception as exc:  # noqa: BLE001
            _log.warning("refresh_warnings after corrections failed for %s: %s", invoice.id, exc)

        # The correction can take the invoice back under the steps an admin
        # replaced (decisions §945): their approvers decide it then.
        restored_now = await put_back_replaced_steps(
            db, invoice, instance, org_settings=org_settings
        )
        if restored_now is not None:
            restored = restored_now  # at most one: the first leaves none to put back
            approval_config = await resolve_approval_config(db, invoice, instance)
            await _identity_gates(
                invoice,
                actor_id,
                approval_config,
                db=db,
                instance=instance,
                org_settings=org_settings,
                sole_user=sole_user,
            )

    # Receiving / inspecting segregation + the money gates, against the
    # now-corrected invoice (`_figure_gates`, shared with `review_refusals`). A
    # correction can re-point the invoice at another PO, so batch-resolved
    # recorder sets are re-read.
    cfo_required = await _figure_gates(
        db,
        invoice,
        actor_id=actor_id,
        actor_roles=actor_roles or set(),
        approval_config=approval_config,
        org_settings=org_settings,
        receipt_recorders=None if corrections else receipt_recorders,
        inspection_recorders=None if corrections else inspection_recorders,
    )

    # Upsert the RAG embedding from the corrected fields, once this commits.
    _schedule_embedding(db, invoice)

    # Multi-level chain: check if this approval satisfies the current level
    # or if more levels remain.
    on_behalf_of: str | None = None
    if approval_config.get("approver_strategy") == "chain":
        # Lock the workflow instance row to prevent concurrent approval races
        from app.models.workflow import WorkflowInstance

        locked_result = await db.execute(
            select(WorkflowInstance).where(WorkflowInstance.id == instance.id).with_for_update()
        )
        instance = locked_result.scalar_one()

        # A correction to the figures, the payee or a routing input voids the
        # sign-offs already on the chain: they were given to other figures, and
        # the routing they completed may no longer include the level the
        # corrected invoice needs. Reset and re-route BEFORE the level gate, so
        # this approval is judged against the chain as the invoice now routes.
        if field_diff:
            await reset_signed_chain_on_change(
                db,
                invoice,
                actor_id=actor_id,
                changed_fields=field_diff.keys(),
                org_settings=org_settings,
                instance=instance,
                approval_config=approval_config,
            )

        # Route the chain against the corrected invoice and refuse an actor who
        # is not this level's named approver (`_chain_level_gate`, shared with
        # `review_refusals`). The level index is read BEFORE advancing —
        # advance_approval_chain bumps current_level once the level is
        # satisfied — for the partial-approval audit row below.
        approved_level = await _chain_level_gate(
            instance,
            invoice,
            actor_id,
            approval_config,
            org_settings=org_settings,
            db=db,
            workflow_instance=instance,
        )
        # Whose signature the CFO gate leaves for the later levels' seats.
        seat_signers = await later_seat_signers(instance, invoice, cfo_required=cfo_required)

        # An out-of-office delegate's signature fills the delegator's seat on
        # an `all` or `any` level (decisions §858); `delegated_seat` holds the rules.
        on_behalf_of = await delegated_seat(
            db,
            instance,
            invoice,
            actor_id,
            approval_config,
            receipt_recorder_ids=None if corrections else receipt_recorders,
            inspection_recorder_ids=None if corrections else inspection_recorders,
            seat_signers=seat_signers,
        )
        # A seat on this very level that only its escalation can fill may need
        # the same person (`approval_wait_for_escalation`, decisions §922).
        # An invoice that had no instance is judged on the active workflow's
        # steps, which the sweep's next tick freezes onto it (decisions §972).
        if _escalation_will_come(
            instance if had_instance else None,
            invoice,
            approval_config,
            changed_fields=field_diff or (),
        ):
            await refuse_before_escalation(
                db,
                instance,
                invoice,
                actor_id,
                approval_config,
                on_behalf_of=on_behalf_of,
                seat_signers=seat_signers,
                receipt_recorder_ids=None if corrections else receipt_recorders,
                inspection_recorder_ids=None if corrections else inspection_recorders,
            )
        # Records the approval; refuses an approver who already signed another
        # level (`approval_level_reuse`) and one a later level cannot clear
        # without (`approval_seat_needed_later`, decisions §885).
        chain_complete = advance_approval_chain(
            instance,
            actor_id,
            on_behalf_of=on_behalf_of,
            ineligible=await refused_at_later_levels(
                db,
                instance,
                invoice,
                approval_config,
                receipt_recorder_ids=None if corrections else receipt_recorders,
                inspection_recorder_ids=None if corrections else inspection_recorders,
            ),
            seat_signers=seat_signers,
        )
        if restored is not None:
            await audit_restored_steps(db, invoice, restored, actor_id=actor_id)
        # The level approver is now an approver of the invoice: a receipt or
        # inspection hold they cleared before signing is raised again
        # (decisions §422).
        await reraise_holds_cleared_by_an_approver(db, invoice, org_settings=org_settings)
        if not chain_complete:
            # A level this chain still has to clear may be one segregation has
            # made unclearable (an `all` seat held by an implicated actor, no
            # eligible escalation), or one short of a CFO (decisions §922): say
            # so on the queue rather than leave the invoice silently stranded
            # (decisions §606).
            from app.services.approval_chain_conflict import surface_segregation_conflict

            await surface_segregation_conflict(
                db,
                invoice,
                instance,
                approval_config=approval_config,
                org_settings=org_settings,
            )
            # More levels needed — stay in ready_for_review, record partial.
            #
            # Each intermediate approver's decision must land in the immutable
            # audit trail, not only in the mutable state_data JSONB. Without
            # this, a 3-level chain produced exactly ONE audit row (the final
            # approval), so an auditor could never reconstruct who approved at
            # levels 1..N-1. Write an append-only `invoice.approval_step` row
            # capturing the actor + the level they approved at.
            from app.services.audit_dispatch import dispatch_audit

            await dispatch_audit(
                db,
                correlation_id=invoice.correlation_id,
                organization_id=invoice.organization_id,
                actor_id=actor_id,
                action="invoice.approval_step",
                entity_type="invoice",
                entity_id=invoice.id,
                details={
                    "decision": "approved",
                    "level": approved_level,
                    **({"on_behalf_of": on_behalf_of} if on_behalf_of else {}),
                    **({"changes": field_diff} if field_diff else {}),
                },
            )
            from app.services.approval_chain import chain_state_of

            moved_on = chain_state_of(instance.state_data).get("current_level", 0) != approved_level
            if moved_on or restored is not None:
                # The level cleared and the chain moved on: tell the next
                # level it is their turn (decisions §667). Or the steps were
                # just put back, and whoever else this level names was never
                # asked (decisions §1008).
                from app.services.review_notifications import notify_awaiting_approvers

                await notify_awaiting_approvers(
                    db,
                    invoice,
                    actor_id=actor_id,
                    instance=instance,
                    approval_config=approval_config,
                    org_settings=org_settings,
                )
            await db.flush()
            return invoice
    elif restored is not None:
        await audit_restored_steps(db, invoice, restored, actor_id=actor_id)

    # All approvals satisfied (or single-level) — finalize
    from app.services.approval_chain import record_final_approval

    # By id, beside the display name: a receipt this approver hand-records
    # afterwards must not lift the invoice's payment hold (decisions §389).
    record_final_approval(invoice, approved_by=actor_name, actor_id=actor_id)
    # And a `po_mismatch` / `quality_hold` they cleared before approving no
    # longer stands: it is raised again in this transaction, before any run
    # can stage the invoice (decisions §422, amending §420).
    await reraise_holds_cleared_by_an_approver(db, invoice, org_settings=org_settings)

    # Digital signature on the approval (SOX non-repudiation): an HMAC-SHA256
    # "timestamp + user hash" over the canonical approval facts (invoice id +
    # exact Decimal amount + actor + decision + timestamp), stamped into THIS
    # approval audit row's immutable `details`. Re-verifiable later via
    # GET /api/audit/invoice/{id}/verify-signatures. No-op (None) when no signing
    # key is configured. The same `signed_at` timestamp feeds both the digest and
    # the stored block so a re-derivation reproduces identical canonical bytes.
    from datetime import UTC, datetime

    from app.services.approval_signature import build_signature_detail

    # Flush first: the money-grid hook rounds a written amount onto its
    # currency's grid at flush, so the figure signed is the one stored, not a
    # pending value the flush would still change (decisions §823).
    await db.flush()
    signed_at = datetime.now(UTC)
    audit_details: dict = {}
    if on_behalf_of:
        audit_details["on_behalf_of"] = on_behalf_of
    if field_diff:
        audit_details["changes"] = field_diff
    signature = build_signature_detail(
        invoice_id=invoice.id,
        amount=Decimal(str(invoice.amount or 0)),
        actor_id=actor_id,
        decision="approved",
        timestamp=signed_at,
        signing_key=settings.approval_signing_key,
    )
    if signature:
        audit_details["signature"] = signature

    await transition_invoice(
        db,
        invoice,
        InvoiceStatus.approved,
        actor_id=actor_id,
        action_name="invoice.approved",
        details=audit_details or None,
    )

    if instance:
        await advance_workflow(db, instance, "erp_push", action="approved")

    # Every control above has passed and the invoice is `approved`. When its
    # frozen workflow says "send to the ERP on approval", the push is queued
    # for AFTER the caller commits, in a transaction of its own, so a plan or
    # duplicate refusal there can never undo this approval (decisions §304).
    from app.services.erp_send import schedule_auto_send

    schedule_auto_send(db, invoice, instance, actor_id=actor_id)

    return invoice


async def reject_invoice(
    db: AsyncSession,
    invoice: Invoice,
    *,
    actor_id: uuid.UUID,
    actor_name: str,
    reason: str,
) -> Invoice:
    invoice.rejected_by = actor_name
    await transition_invoice(
        db,
        invoice,
        InvoiceStatus.rejected,
        actor_id=actor_id,
        action_name="invoice.rejected",
        details={"reason": reason},
    )

    # Create an exception record (shared chokepoint → emits `exception.raised`)
    from app.services.exception_service import create_exception

    await create_exception(
        db,
        exception_type="review_rejected",
        description=reason,
        status="open",
        organization_id=invoice.organization_id,
        invoice=invoice,  # exception follows its invoice (P2)
        # `actor_id` (the rejecter) IS in scope here and is deliberately not
        # stamped. This row notifies AP of a decision the reviewer already made
        # and already audited (`invoice.rejected`); it is not a second look at
        # their act, so there is nothing for a different person to check.
        # Recording them would make finishing your own rework queue item a
        # segregation breach.
        raised_by_user_id=None,
    )

    # A new review round, counted on the row with or without an instance: a
    # link minted before the rejection binds the round it ends (decisions §956).
    start_review_round(invoice)
    instance = await get_workflow_instance(db, invoice.id)
    if instance:
        await complete_current_step(db, instance, "rejected")
        # Track rejection count + reset any multi-level approval chain state.
        #
        # `approve_invoice` only initialises chain state when
        # `approval_levels` is absent. If a rejected-and-reworked invoice kept
        # its old chain state, the next approval would RESUME at whatever level
        # it was rejected at — silently skipping every already-satisfied level
        # (a manager→CFO chain rejected at L0 would then need only the CFO). A
        # reworked invoice must re-run the whole chain, so clear it here (the
        # single reject chokepoint) and let the next approval re-initialise.
        from app.services.approval_chain import clear_chain_state

        state_data = dict(instance.state_data or {})
        state_data["rejection_count"] = state_data.get("rejection_count", 0) + 1
        clear_chain_state(state_data)
        instance.state_data = state_data

    return invoice


def holds_recallable_approval(invoice: Invoice) -> bool:
    """Whether ``invoice``'s status holds an approval a recall can take back:
    `approved`, or `failed` once it was ever approved (an approved invoice's
    failed ERP push — `models/invoice_status.financially_locked`'s second case).
    A `failed` extraction was never approved; there is nothing to recall."""
    from app.models.invoice_status import was_ever_approved

    if invoice.status == InvoiceStatus.approved:
        return True
    return invoice.status == InvoiceStatus.failed and was_ever_approved(invoice)


async def _peppol_transmitted(db: AsyncSession, invoice_id: uuid.UUID) -> bool:
    """Whether a live (not `failed`) outbound PEPPOL transmission exists for
    the invoice — the rows ``uq_peppol_one_live_per_invoice_direction`` counts."""
    from app.models.peppol_transmission import PeppolTransmission

    row = await db.execute(
        select(PeppolTransmission.id)
        .where(
            PeppolTransmission.invoice_id == invoice_id,
            PeppolTransmission.direction == "outbound",
            PeppolTransmission.status != "failed",
        )
        .limit(1)
    )
    return row.first() is not None


async def _is_intercompany_mirror(db: AsyncSession, invoice_id: uuid.UUID) -> bool:
    """Whether ``invoice_id`` is the MIRROR side of an inter-company pair. The
    link is set on both rows, so the side is read from routing's own
    ``invoice.intercompany_routed`` audit row (``details.role``), as migration
    0100 reads it — the append-only trail is the one record of which row
    routing created."""
    from app.models.workflow import AuditLog

    row = await db.execute(
        select(AuditLog.id)
        .where(
            AuditLog.entity_id == invoice_id,
            AuditLog.action == "invoice.intercompany_routed",
            AuditLog.details["role"].astext == "mirror",
        )
        .limit(1)
    )
    return row.first() is not None


async def _intercompany_recall_refusal(db: AsyncSession, invoice: Invoice) -> dict | None:
    """The inter-company leg of :func:`recall_refusal` (decisions §573): the
    paired invoice holds a copy of this one's approved figures, so the recall
    is refused while the pair is linked — with what to do instead, which
    depends on which side this is and how far the mirror has gone."""
    from app.models.invoice_status import PRE_APPROVAL_STATUSES, was_ever_approved
    from app.services.erp_export_gate import live_claims

    if invoice.intercompany_mirror_id is None:
        return None
    partner = await db.get(Invoice, invoice.intercompany_mirror_id)
    if partner is None:
        return None
    if await _is_intercompany_mirror(db, invoice.id):
        return coded_refusal(
            INVOICE_RECALL_IS_MIRROR,
            "This invoice is an inter-company mirror: its figures are copied from the "
            "originating invoice under the other entity. Delete this mirror and correct "
            "the original invoice, then route it again.",
        )
    unsigned = (
        partner.status in PRE_APPROVAL_STATUSES
        and not was_ever_approved(partner)
        and partner.id not in await live_claims(db, [partner.id])
    )
    if unsigned:
        return coded_refusal(
            INVOICE_RECALL_MIRROR_UNSIGNED,
            "This invoice has been routed inter-company, and its mirror under the other "
            "entity copied the approved figures. Delete the mirror (it hasn't been "
            "approved yet), then recall this approval, and route the invoice again once "
            "it is re-approved.",
        )
    return coded_refusal(
        INVOICE_RECALL_MIRROR_PROGRESSED,
        "This invoice has been routed inter-company, and its mirror under the other "
        "entity has already been approved or is being paid there. Correct the pair with "
        "a credit memo on each side; this approval can't be recalled.",
        mirror_status=partner.status.value,
    )


async def recall_approval_steps(db: AsyncSession, invoice_id: uuid.UUID) -> object:
    """The steps a recalled ``invoice_id`` would be approved under, as
    :func:`resolve_approval_config` picks them, read WITHOUT locking or loading
    the invoice or its instance: the recall door holds the accounts they name
    (``workflow_approvers.naming_approvers``) before it locks the invoice."""
    from app.models.workflow import WorkflowInstance
    from app.services.workflow_engine import resolve_active_workflow_definition

    row = (
        await db.execute(
            select(
                WorkflowInstance.steps_config_snapshot,
                Invoice.organization_id,
                Invoice.entity_id,
            )
            .select_from(Invoice)
            .outerjoin(WorkflowInstance, WorkflowInstance.invoice_id == Invoice.id)
            .where(Invoice.id == invoice_id)
        )
    ).one_or_none()
    if row is None:
        return None
    if row.steps_config_snapshot:
        return row.steps_config_snapshot
    defn = await resolve_active_workflow_definition(db, row.organization_id, row.entity_id)
    return defn.steps_config if defn else None


async def _recall_approver_refusal(
    db: AsyncSession, invoice: Invoice, instance, *, actor, org_settings: dict | None
) -> dict | None:
    """The refusal of a recall that would leave the invoice waiting for nobody:
    its approval step cannot be read, which the approval would refuse whoever
    asks (decisions §885), and no admin could replace it once back in review
    (§1006), or an approver it names is gone (§873)."""
    from app.services.approval_chain import refuse_unapprovable_step
    from app.services.approval_steps_repair import (
        recall_can_be_repaired,
        replaced_config_in_force,
    )
    from app.services.workflow_approvers import nobody_left_to_approve

    approval_config = await resolve_approval_config(db, invoice, instance)
    try:
        refuse_unapprovable_step(invoice, approval_config, org_settings=org_settings)
    except UnreadableApprovalStep as exc:
        if await recall_can_be_repaired(
            db, invoice, instance, recaller_id=actor.id, org_settings=org_settings
        ):
            return None
        refusal = await _unreadable_refusal(db, invoice, instance, exc, org_settings=org_settings)
        return refusal.detail
    # The next approval would put these back first (decisions §945).
    kept = replaced_config_in_force(invoice, instance, org_settings=org_settings)
    if kept is not None:
        approval_config = kept
    reason = await nobody_left_to_approve(
        db,
        invoice,
        instance,
        recaller_id=actor.id,
        approval_config=approval_config,
        org_settings=org_settings,
    )
    if reason is None:
        return None
    return coded_refusal(
        INVOICE_RECALL_NO_APPROVER, _RECALL_NO_APPROVER_MESSAGES[reason], reason=reason
    )


async def recall_refusal(
    db: AsyncSession, invoice: Invoice, *, actor, org_settings: dict | None = None
) -> dict | None:
    """What `POST /{id}/recall-approval` would answer ``actor`` for ``invoice``
    right now — the coded refusal, or None. The ONE rule: the door raises from
    it under the row lock, and ``GET /review-actions`` serves it as
    ``recall_approval``, so neither client restates it (decisions §374).

    In order:

    1. the permission the approve and reject doors require (`invoice.approve`)
       — taking an approval back is the approver's duty, not entry's;
    2. :func:`holds_recallable_approval` (``invoice_not_recallable``);
    3. the ERP may hold the bill (``invoice_recall_in_erp``): a confirmed push
       left ``erp_document_id``, or the push's own record says a bill may exist
       (``services/erp.possibly_posted`` — fail-closed: an attempt whose outcome
       is unknown counts). Named before a claim because nothing in FeohLedger
       clears it, so nobody cancels a run only to meet it next;
    4. the approved document already went out over PEPPOL
       (``invoice_recall_peppol_transmitted``) — a live outbound transmission;
       the network holds it and only a credit note corrects it (§573);
    5. the pair's mirror has been signed or is being paid
       (``invoice_recall_mirror_progressed``) — only a credit memo on each side
       corrects it, so, like 3 and 4, it is named before a claim (§573);
    6. a live payment or virtual card (``invoice_recall_claimed``), read by
       ``erp_export_gate.live_claims`` — the rails' own predicates, so "live"
       reads here as it does for the run builder, the card mint, the ERP push
       and closing. A payment run holds its invoices through exactly these
       payment rows, so this is also "the invoice is in a payment run". Named
       before the two pair refusals whose way out is a DELETE
       (``invoice_recall_is_mirror``: delete this mirror;
       ``invoice_recall_mirror_unsigned``: delete the mirror, then recall),
       because ``DELETE /invoices/{id}`` refuses a claimed invoice and the
       recall would refuse the claim next: the person is told to cancel the run
       or void the payment / card first (§578);
    7. the rest of the inter-company pair
       (:func:`_intercompany_recall_refusal`) — the other side holds a copy of
       the approved figures and segregation set (§573);
    8. nobody could approve it again: its approval step holds a value no
       approval can be decided on and no admin could replace its steps with the
       active workflow's afterwards (``workflow_approval_invalid``, §885,
       §1006), or
       (``invoice_recall_no_approver``)
       someone its frozen steps name can no longer approve here (§873). Last:
       its way out can be a delete, which 3 to 7 would refuse. The door holds
       the named accounts from before it locks the invoice, so nobody it
       counted on leaves before the recall commits.

    Call it on a row locked for update, as the door does: the run builder, the
    card mint and the ERP push each lock the invoice too, so no claim or push
    lands between this read and the transition.
    """
    from app.api.deps import holds_any_permission
    from app.api.permissions import PERM_INVOICE_APPROVE
    from app.api.refusals import role_not_permitted
    from app.services.erp import possibly_posted
    from app.services.erp_export_gate import live_claims

    if not holds_any_permission(actor, {PERM_INVOICE_APPROVE}):
        return role_not_permitted()
    if not holds_recallable_approval(invoice):
        return coded_refusal(
            INVOICE_NOT_RECALLABLE,
            "Only an approved invoice, or one whose ERP push failed after approval, "
            "can have its approval recalled.",
            status=invoice.status.value,
        )
    instance = await get_workflow_instance(db, invoice.id)
    state = getattr(instance, "state_data", None) if instance is not None else None
    if invoice.erp_document_id or possibly_posted(state):
        return coded_refusal(
            INVOICE_RECALL_IN_ERP,
            "The ERP may already hold a bill for this invoice, and a bill there can be "
            "paid there. Void that bill first, from this invoice or in the ERP; then its "
            "approval can be recalled.",
        )
    if await _peppol_transmitted(db, invoice.id):
        return coded_refusal(
            INVOICE_RECALL_PEPPOL_TRANSMITTED,
            "This invoice has already been sent over PEPPOL, and the receiver holds the "
            "approved document. Issue a credit note and send a corrected invoice; its "
            "approval can't be recalled.",
        )
    intercompany = await _intercompany_recall_refusal(db, invoice)
    if intercompany is not None and intercompany["code"] == INVOICE_RECALL_MIRROR_PROGRESSED:
        return intercompany
    claim = (await live_claims(db, [invoice.id])).get(invoice.id)
    if claim is not None:
        return coded_refusal(INVOICE_RECALL_CLAIMED, _RECALL_CLAIM_MESSAGES[claim], claim=claim)
    if intercompany is not None:
        return intercompany
    return await _recall_approver_refusal(
        db, invoice, instance, actor=actor, org_settings=org_settings
    )


async def recall_verdicts(
    db: AsyncSession, invoice: Invoice, *, actor, org_settings: dict | None
) -> dict:
    """:func:`recall_refusal` as ``recall_approval`` for ``GET
    /review-actions``. With it, only while the recall is allowed and leads to
    steps nobody can approve under, ``recall_needs_new_steps: True``: an admin
    has to replace them before anyone can approve again (decisions §1006)."""
    from app.services.approval_steps_repair import recall_leaves_it_stuck

    refusal = await recall_refusal(db, invoice, actor=actor, org_settings=org_settings)
    verdicts: dict = {"recall_approval": refusal}
    if refusal is None:
        instance = await get_workflow_instance(db, invoice.id)
        if recall_leaves_it_stuck(invoice, instance, org_settings=org_settings):
            verdicts["recall_needs_new_steps"] = True
    return verdicts


async def recall_approval(
    db: AsyncSession,
    invoice: Invoice,
    *,
    actor_id: uuid.UUID,
    reason: str,
    org_settings: dict | None = None,
) -> Invoice:
    """Take back ``invoice``'s approval and return it to `ready_for_review`
    (decisions §374). The caller has locked the row and asked
    :func:`recall_refusal`.

    * **Nothing is erased.** The `invoice.approved` audit row and its signature
      stay where they are; this writes its own append-only
      `invoice.approval_recalled` row naming the approval it recalls
      (``approved_by`` / ``approval_date``) and the reason. The row's
      ``approved_by`` / ``approval_date`` keep naming that approval until a new
      one overwrites them, so ``was_ever_approved`` stays true: an AP clerk's
      entry window stays shut and the document is not re-read.
    * **The recaller joins the segregation set.** Whoever reopens signed
      figures disputes them, and is usually the one who corrects them, so a
      second person signs the corrected version
      (``approval_chain.add_implicated_actor``).
    * **The chain re-runs from level 0.** The chain state is cleared, as a
      rejection clears it, so the next approval re-routes the chain against the
      invoice as it then stands and the max-amount and CFO gates are read
      again — none of the recalled approval's levels carry over.
    """
    from app.services.approval_chain import add_implicated_actor, clear_chain_state
    from app.services.workflow_engine import RECALL_ACTION, advance_workflow

    from_status = invoice.status.value
    recalled = {
        "approved_by": invoice.approved_by,
        "approval_date": invoice.approval_date.isoformat() if invoice.approval_date else None,
    }
    add_implicated_actor(invoice, actor_id)
    # The new review round is counted BEFORE the transition, on the row with
    # or without an instance (decisions §956): entering review tells the
    # approvers (decisions §667), and their Approve links bind the round they
    # are minted in.
    start_review_round(invoice)
    instance = await get_workflow_instance(db, invoice.id)
    if instance is not None:
        state_data = dict(instance.state_data or {})
        state_data["recall_count"] = state_data.get("recall_count", 0) + 1
        clear_chain_state(state_data)
        instance.state_data = state_data
    await transition_invoice(
        db,
        invoice,
        InvoiceStatus.ready_for_review,
        actor_id=actor_id,
        action_name=RECALL_ACTION,
        details={"reason": reason, "recalled_from": from_status, "recalled_approval": recalled},
    )

    if instance is not None:
        state_data = dict(instance.state_data or {})
        # A recall from a failed push starts the next push with a full budget,
        # as `/retry-erp` does: an exhausted counter would leave the
        # re-approved invoice at `sending_to_erp` with no attempt made. The
        # push's other keys (a queued job, an orphan document, attempt dates)
        # are kept — the recall gate has already refused one that names a bill.
        if "erp_retries" in state_data:
            state_data["erp_retries"] = 0
        instance.state_data = state_data
        # Back in review: an instance a failed push marked `failed` is active
        # again (the escalation sweep reads only active ones), the step the
        # approval opened (the ERP push) is closed, and a fresh approval step is
        # opened for the queue.
        instance.state = "active"
        await advance_workflow(db, instance, "review", action="approval_recalled")
        # The recaller is now implicated, and may hold a seat on an `all`
        # level of the chain the next approval re-runs (decisions §606).
        from app.services.approval_chain_conflict import surface_segregation_conflict

        await surface_segregation_conflict(db, invoice, instance, org_settings=org_settings)
    return invoice


async def resubmit_invoice(
    db: AsyncSession,
    invoice: Invoice,
    *,
    actor_id: uuid.UUID,
) -> Invoice:
    await transition_invoice(
        db,
        invoice,
        InvoiceStatus.ready_for_review,
        actor_id=actor_id,
        action_name="invoice.resubmitted",
    )

    instance = await get_workflow_instance(db, invoice.id)
    if instance:
        # Create a new review step
        await create_workflow_step(db, instance, "review")
        instance.current_step = 1  # review step index

    return invoice


async def delegate_refusal(
    db: AsyncSession,
    invoice: Invoice,
    delegate,
    *,
    org_settings: dict | None,
) -> dict | None:
    """What ``POST /approve`` would refuse ``delegate`` on ``invoice`` with, or
    ``None`` if they could approve it — :func:`review_refusals` run for the
    delegate, so routing reads the approval path's own gates (segregation:
    implicated actors, receivers, inspectors; the max-amount and CFO gates; a
    named-approver step or chain level) instead of restating them. A delegate
    who would be refused is not handed the invoice (decisions §511).

    ``delegate`` is a control-plane ``User`` bound to its membership in the
    invoice's workspace (``delegation.eligible_delegate_of`` loads it that way);
    its effective permissions are derived here from THAT membership's roles, as
    ``get_current_user`` would.
    """
    from app.api.permissions import effective_permissions

    delegate.effective_permissions = effective_permissions(delegate.roles)
    verdict = await review_refusals(db, invoice, actor=delegate, org_settings=org_settings)
    return verdict["approve"]


#: ``POST /invoices/{id}/assign`` naming someone segregation of duties refuses
#: as this invoice's approver (issue #804). Its own code, not
#: ``approval_segregation``: that sentence is addressed to the refused
#: approver, while this one is read by whoever tried to route the invoice.
REVIEW_ASSIGNEE_SEGREGATED = "review_assignee_segregated"


async def segregated_from_approving(db: AsyncSession, invoice: Invoice) -> frozenset[str]:
    """Every user id the approval door refuses on ``invoice`` for who they are.

    The approval path's own sets, read through their own helpers so routing
    cannot disagree with approving:

    * segregation of duties — the implicated actors (uploader ∪
      ``segregation_actor_ids``, ``approval_chain.implicated_actors``; with no
      workflow instance yet, also the audit trail's hand keyers the approval
      would stamp, decisions §955), whoever
      hand-recorded a live goods receipt on its PO, and whoever hand-recorded a
      manual quality inspection of those goods. Empty when the approval step
      opts out (``require_segregation: false``), as every segregation check
      honours;
    * chain level reuse — while a multi-level chain is in progress, everyone
      who already approved (``approval_chain.approver_ids``): one person may
      not clear two levels (``approval_level_reuse``), which no opt-out lifts.

    Assigning one of them routes the invoice to someone who can never approve
    it, which leaves it owned by nobody; :func:`assign_reviewer` refuses that
    and the reviewer picker never offers them. The money gates (limits, the CFO
    gate) are deliberately not here: they depend on figures that can still
    change in review (decisions §680).
    """
    from app.services.approval_chain import (
        approver_ids,
        implicated_actors,
        inspection_recorders,
        receipt_recorders,
        started_chain,
    )

    instance = await get_workflow_instance(db, invoice.id)
    refused: set[str] = set()
    try:
        levels, current = started_chain(instance)
        in_progress = current < len(levels)
    except UnreadableApprovalStep:
        in_progress = True
    if in_progress:
        refused |= approver_ids(invoice, instance)

    approval_config = await resolve_approval_config(db, invoice, instance)
    if approval_config.get("require_segregation", True) is not False:
        refused |= implicated_actors(invoice)
        if instance is None:
            # The trail's hand keyers, whom the approval stamps first (§955).
            from app.services.workflow_engine import recorded_keyers_by_invoice

            keyers = await recorded_keyers_by_invoice(db, [invoice])
            refused |= {str(x) for x in keyers.get(invoice.id, ())}
        refused |= {str(x) for x in await receipt_recorders(db, invoice)}
        refused |= {str(x) for x in await inspection_recorders(db, invoice)}
    return frozenset(refused)


def _assignee_refusal():
    from fastapi import HTTPException

    return HTTPException(
        status_code=409,
        detail=coded_refusal(
            REVIEW_ASSIGNEE_SEGREGATED,
            "This person created or changed this invoice, received or inspected the "
            "goods it bills, or already approved a level of its chain, so they cannot "
            "approve it and cannot be assigned to review it.",
        ),
    )


async def assign_reviewer(
    db: AsyncSession,
    invoice: Invoice,
    *,
    actor_id: uuid.UUID,
    reviewer_id: uuid.UUID,
    reviewer_name: str,
    control_db: AsyncSession | None = None,
    org_settings: dict | None = None,
) -> bool:
    """Assign ``invoice`` for review to ``reviewer_id`` — or, when that reviewer
    is out of office, to their delegate (decisions §511).

    Returns whether the reviewer was notified (``notify_event`` actioned an
    in-app row or an email for them); the ``invoice.assigned_for_review``
    audit row records the same fact as ``notified`` (decisions §702).

    Raises 409 ``review_assignee_segregated`` when ``reviewer_id`` is one
    :func:`segregated_from_approving` names.

    The delegate is followed only when ``delegation.eligible_delegate_of``
    passes them TODAY (an active member of the invoice's workspace holding
    ``invoice.approve`` there) AND
    :func:`delegate_refusal` finds nothing in this invoice's approval gates that
    would refuse them (segregation of duties, the money gates, a named-approver
    step). Otherwise the original reviewer keeps it and the audit row carries no
    ``delegated_from``: an invoice routed to someone who can never approve it
    sits owned by nobody. ``control_db`` is required for delegation to be
    honoured at all; every HTTP caller passes it, with the tenant's
    ``org_settings`` (the money gates read them).
    """
    from app.services.audit_dispatch import dispatch_audit

    # Never route the invoice to someone the approval door refuses for who they
    # are (issue #804): it would sit assigned to a person who can never approve
    # it. Checked here, in the one service every assigning door calls (the
    # manual `POST /{id}/assign` and adaptive routing's apply), and on the
    # person NAMED, before delegation: a refused person's delegate is not
    # silently substituted for them (decisions §680).
    if str(reviewer_id) in await segregated_from_approving(db, invoice):
        raise _assignee_refusal()

    original_id = None
    if control_db is not None:
        from app.services.delegation import eligible_delegate_of

        delegate = await eligible_delegate_of(reviewer_id, control_db, invoice.organization_id)
        if delegate is not None and (
            await delegate_refusal(db, invoice, delegate, org_settings=org_settings) is None
        ):
            original_id = reviewer_id
            reviewer_id = delegate.id
            reviewer_name = delegate.full_name

    invoice.assigned_to_id = reviewer_id
    invoice.assigned_to = reviewer_name

    # Mirror the assignment onto the open approval step, when there is one.
    #
    # A missing WorkflowInstance must NOT short-circuit the rest of this
    # function. It used to `return` here, so an invoice with no instance (an
    # older row, before decisions §891) had its assignee written with **no
    # `invoice.assigned_for_review` audit row and no notification**. The
    # reviewer was never told, and no email / Slack / Teams approval token was
    # ever minted (that happens inside `notify_event`), so the invoice sat
    # assigned-but-silent. The step row is a nice-to-have; the audit trail and
    # telling the human are not.
    instance = await get_workflow_instance(db, invoice.id)
    if instance is not None:
        from app.models.workflow import WorkflowStep

        # Steps are now persisted under the canonical "approval" type, but rows
        # written before that normalisation may still carry the legacy "review"
        # alias — match both so reassignment finds either.
        result = await db.execute(
            select(WorkflowStep)
            .where(
                WorkflowStep.instance_id == instance.id,
                WorkflowStep.step_type.in_(("approval", "review")),
                WorkflowStep.completed_at.is_(None),
            )
            .order_by(WorkflowStep.created_at.desc())
            .limit(1)
        )
        step = result.scalar_one_or_none()
        if step:
            step.assigned_to = reviewer_id
            if original_id:
                step.original_assigned_to = original_id

    # Best-effort notification to the (possibly delegated) reviewer, sent
    # BEFORE the audit row so the row can say whether anyone was told. Assignment
    # is the one notifiable event that does not flow through transition_invoice,
    # so it's dispatched explicitly here. Never breaks the assignment.
    from app.models.notification import EVENT_INVOICE_ASSIGNED
    from app.services.notification_dispatch import notify_event
    from app.services.notification_templates import InvoiceContext
    from app.services.payment_runs import payable_currency_code

    # `notify_event` swallows its own template/recipient/email failures, but its
    # per-recipient `db.add(...)` is unguarded; this outer guard is the final
    # backstop so a session error there can't abort an otherwise-valid
    # assignment — mirrors the guard in workflow_engine.transition_invoice.
    notified = 0
    try:
        notified = await notify_event(
            db,
            correlation_id=invoice.correlation_id,
            organization_id=invoice.organization_id,
            event_type=EVENT_INVOICE_ASSIGNED,
            entity_id=invoice.id,
            recipient_user_ids=[reviewer_id],
            invoice_ctx=InvoiceContext(
                invoice_number=invoice.invoice_number,
                vendor_name=invoice.vendor_name,
                amount=invoice.amount,
                currency=payable_currency_code(invoice.currency),
            ),
            # The round too (decisions §379): a recall or an in-app reject
            # later retires this message's Approve link.
            action_facts=await approval_message_facts(db, invoice),
            actor_id=actor_id,
        )
    except Exception:  # noqa: BLE001 — never let a notification bug break assignment
        _log.exception("assign_reviewer: notification dispatch failed for invoice=%s", invoice.id)

    await dispatch_audit(
        db,
        correlation_id=invoice.correlation_id,
        organization_id=invoice.organization_id,
        actor_id=actor_id,
        action="invoice.assigned_for_review",
        entity_type="invoice",
        entity_id=invoice.id,
        details={
            "reviewer_id": str(reviewer_id),
            # Whether a notification reached them (an in-app row added or an
            # email queued). False when their preferences turn it off, they
            # are inactive, or notifications are off: the assigner is told so
            # instead of assuming the reviewer knows (finding F08).
            "notified": bool(notified),
            **({"delegated_from": str(original_id)} if original_id else {}),
        },
    )

    return bool(notified)

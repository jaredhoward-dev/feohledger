"""Replace the frozen steps of one invoice whose approval step cannot be read
(``docs/decisions.md`` §945).

An invoice keeps the steps it was entered with
(``WorkflowInstance.steps_config_snapshot``), so correcting the workflow does
not reach one whose own copy holds a value no approval can be decided on
(§885). It could only be deleted and entered again. An admin can instead have
the copy replaced with the active workflow's steps.

**Only for an invoice nobody can approve.** Replacing steps that work would be a
way to choose an easier workflow, so :func:`approval_is_stuck` asks the
approve door's own questions: the stored step is unreadable, an approval of this
invoice is refused for it now, and one starting from the first level would be
too. A bad value on a level this invoice never meets offers nothing.

**The admin gains no approval by it.** Whoever replaces the steps decides, by the
workflow they switched on, who signs. They join the invoice's segregation set,
as they would by entering it again.

**The old steps come back when they apply again.** Whether the invoice meets the
bad level can depend on its amount or coding, which people can edit: raise it
into that level, replace the steps, lower it again, and an approver the old
steps named would be gone. So the replaced steps are kept on the instance, and
:func:`put_back_replaced_steps` puts them back as soon as an approval under them
is no longer refused, whoever edited and in whatever order.

**A recall may lead here.** :func:`recall_can_be_repaired` lets an approval be
recalled into steps that cannot be read when an admin could then replace them
(§1006).

**No signature carries over.** The chain is cleared and starts at the first
level; the signatures it held are listed on the audit row, and every Approve
link sent for it stops working.

``services/approval_handover`` is the only other writer of frozen steps.
"""

from __future__ import annotations

import copy
import uuid
from dataclasses import dataclass
from types import SimpleNamespace

from fastapi import HTTPException, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.refusals import ROLE_NOT_PERMITTED, coded_refusal, role_not_permitted
from app.models.invoice import Invoice
from app.models.workflow import WorkflowDefinition, WorkflowInstance

STEPS_REPLACED_ACTION = "invoice.approval_steps_replaced"

#: The old steps applied again after an edit, and are back in force.
STEPS_RESTORED_ACTION = "invoice.approval_steps_restored"
#: On ``WorkflowInstance.state_data``: the steps a replacement took off the
#: invoice, ``{"steps", "definition_id"}``. The audit row holds them too, but is
#: written by a queue where ``audit_mode`` is ``lambda`` and may not be there yet.
REPLACED_STEPS_KEY = "replaced_steps"

#: The invoice is not in review, or its steps can be read.
INVOICE_STEPS_NOT_REPLACEABLE = "invoice_steps_not_replaceable"
#: The active workflow cannot take over. ``params.reason`` says why.
INVOICE_STEPS_NO_REPLACEMENT = "invoice_steps_no_replacement"

_NO_REPLACEMENT_MESSAGES = {
    "missing": (
        "No workflow is switched on. Switch one on, then replace this invoice's approval steps."
    ),
    "no_approval": (
        "The active workflow has no approval step switched on. Switch it on, then replace "
        "this invoice's approval steps."
    ),
    "unreadable": (
        "The active workflow's approval step also holds a value that can't be read. Correct "
        "the workflow, then replace this invoice's approval steps."
    ),
    "no_approver": (
        "Under the active workflow, nobody could complete this invoice's approval once you "
        "replace its steps: you could no longer approve it yourself, and the people left "
        "can't complete it. Give someone else approval access, change the workflow's "
        "approvers, or ask another admin to do this."
    ),
}


def _refused_as_it_stands(
    invoice: Invoice, instance, approval_config: dict, *, org_settings: dict | None
) -> bool:
    """Whether the approve door refuses ``invoice`` now for a value in its steps
    or in the chain started from them. Asked on a copy: routing writes."""
    from app.services.approval_chain import (
        UnreadableApprovalStep,
        _refuse_unusable_cap,
        ensure_chain_routed,
        refuse_unreadable_chain,
        refuse_unreadable_step,
        specific_approver_ids,
    )

    scratch = SimpleNamespace(state_data=copy.deepcopy(instance.state_data or {}))
    try:
        refuse_unreadable_step(approval_config)
        _refuse_unusable_cap(approval_config)
        strategy = approval_config.get("approver_strategy")
        if strategy == "specific":
            specific_approver_ids(approval_config)
        elif strategy == "chain":
            refuse_unreadable_chain(scratch)
            ensure_chain_routed(scratch, invoice, approval_config, org_settings=org_settings)
            refuse_unreadable_chain(scratch)
    except UnreadableApprovalStep:
        return True
    return False


def approval_is_stuck(invoice: Invoice, instance, *, org_settings: dict | None) -> bool:
    """Whether ``invoice``'s own frozen steps are what stops every approval of
    it, now and after a rejection and a resubmit.

    ``steps_are_unreadable`` alone is not enough: it judges every level, and an
    invoice that never meets the bad one, or whose chain started before it was
    checked, can still be approved under the steps it has.
    """
    from app.services.approval_chain import (
        UnreadableApprovalStep,
        refuse_unapprovable_step,
        steps_are_unreadable,
    )
    from app.services.workflow_step_types import step_config

    snapshot = instance.steps_config_snapshot if instance is not None else None
    if not snapshot:
        return False
    approval_config = step_config(snapshot, "approval")
    if not steps_are_unreadable(approval_config):
        return False
    try:
        refuse_unapprovable_step(invoice, approval_config, org_settings=org_settings)
    except UnreadableApprovalStep:
        return _refused_as_it_stands(invoice, instance, approval_config, org_settings=org_settings)
    return False


def recall_leaves_it_stuck(invoice: Invoice, instance, *, org_settings: dict | None) -> bool:
    """Whether ``invoice``, its approval recalled, would be stuck in the sense
    of :func:`approval_is_stuck`: a recall clears the chain, so it is asked of
    the steps alone."""
    from app.services.approval_chain import clear_chain_state

    if instance is None:
        return False
    state = copy.deepcopy(instance.state_data or {})
    clear_chain_state(state)
    recalled = SimpleNamespace(
        steps_config_snapshot=instance.steps_config_snapshot, state_data=state
    )
    return approval_is_stuck(invoice, recalled, org_settings=org_settings)


async def recall_can_be_repaired(
    db: AsyncSession, invoice: Invoice, instance, *, recaller_id: uuid.UUID, org_settings
) -> bool:
    """Whether an approval of ``invoice`` recalled by ``recaller_id`` could be
    given again once an admin replaces its steps (decisions §1006).

    The recaller and the admin both join the segregation set, so the active
    workflow must be completable without either: by some admin's choice, the
    recaller's own first, since that takes out one person instead of two.

    Not asked under a lock on the workflow. Unlike the invoice's own steps it
    can be corrected afterwards, and the replacement judges it again.
    """
    from app.api.deps import ROLE_ADMIN, holds_any_role
    from app.database import control_session_factory
    from app.services.memberships import list_members
    from app.services.workflow_engine import resolve_active_workflow_definition
    from app.services.workflow_step_types import step_config

    if not recall_leaves_it_stuck(invoice, instance, org_settings=org_settings):
        return False
    definition = await resolve_active_workflow_definition(
        db, invoice.organization_id, invoice.entity_id
    )
    if _unusable_definition(definition) is not None:
        return False
    async with control_session_factory() as control:
        members = await list_members(control, invoice.organization_id)
    admins = [member.id for member in members if holds_any_role(member, (ROLE_ADMIN,))]
    for admin_id in sorted(admins, key=lambda uid: uid != recaller_id):
        if not await _nobody_could_approve(
            db,
            invoice,
            instance,
            actor_id=admin_id,
            recaller_id=recaller_id,
            approval_config=step_config(definition.steps_config, "approval"),
            org_settings=org_settings,
        ):
            return True
    return False


async def _open_seat_signers(organization_id: uuid.UUID, *, cfo_only: bool) -> set[str]:
    """Everyone who could sign a step or level that names nobody: the active
    members holding ``invoice.approve`` here, through a custom role too, or
    those of them the CFO gate takes."""
    from app.database import control_session_factory
    from app.services.delegation import can_approve
    from app.services.memberships import list_members

    async with control_session_factory() as control:
        members = await list_members(control, organization_id)
    return {
        str(member.id)
        for member in members
        if can_approve(member) and (not cfo_only or "cfo" in {r.name for r in member.roles})
    }


async def _nobody_could_approve(
    db: AsyncSession,
    invoice: Invoice,
    instance,
    *,
    actor_id: uuid.UUID,
    approval_config: dict,
    org_settings: dict | None,
    recaller_id: uuid.UUID | None = None,
) -> bool:
    """Whether the people left could not complete the new steps, with
    ``actor_id`` refused for having replaced the old ones, and ``recaller_id``
    for a recall that has not happened yet. Once replaced the
    steps can be read, so there is no second try: the invoice would wait for
    good. A step or level that names nobody takes any approver, so it needs
    one, and one person signs one level only."""
    from app.services.approval_chain import (
        _exact_count,
        _route_chain,
        _share_out,
        _TooManyChoices,
        _ways_to_clear,
        active_approvers,
        active_cfos,
        active_delegates,
        cfo_seat_signers,
        escalation_ineligible,
        inspection_recorders,
        receipt_recorders,
        specific_approver_ids,
        started_level,
    )
    from app.services.review import cfo_signature_required
    from app.services.workflow_approvers import nobody_left_to_approve

    organization_id = invoice.organization_id
    recaller = {str(recaller_id)} if recaller_id is not None else set()
    refused: set[str] = set()
    if approval_config.get("require_segregation", True) is not False:
        refused = escalation_ineligible(
            invoice,
            approval_config,
            await receipt_recorders(db, invoice),
            await inspection_recorders(db, invoice),
        ) | {str(actor_id), *recaller}
    cfo_only = await cfo_signature_required(db, invoice, approval_config, org_settings=org_settings)
    strategy = approval_config.get("approver_strategy")

    named = set(specific_approver_ids(approval_config)) if strategy == "specific" else set()
    if named:
        # The door takes any named approver's delegate.
        named |= set((await active_delegates(named, organization_id)).values())
        able = await (active_cfos if cfo_only else active_approvers)(named, organization_id)
        return not able - refused

    levels: list[dict] = []
    if strategy == "chain":
        applicable, _ = _route_chain(invoice, approval_config, org_settings=org_settings)
        levels = [started_level(level, i) for i, level in enumerate(applicable)]
    if not levels:
        return not await _open_seat_signers(organization_id, cfo_only=cfo_only) - refused

    if await nobody_left_to_approve(
        db,
        invoice,
        instance,
        recaller_id=actor_id,
        also_refused=recaller,
        approval_config=approval_config,
        org_settings=org_settings,
    ):
        return True
    signers = await cfo_seat_signers(levels, organization_id) if cfo_only else None
    if any(not level["approver_ids"] for level in levels):
        anyone = sorted(await _open_seat_signers(organization_id, cfo_only=cfo_only) - refused)
        if not anyone:
            # An empty list below would read as open to everyone.
            return True
        if signers is not None:
            signers |= {uid: uid for uid in anyone}
        for level in levels:
            if not level["approver_ids"]:
                # `all` of nobody is met by the first signature.
                count = 1 if level["parallel_mode"] == "all" else level["required"]
                level |= {"approver_ids": anyone, "parallel_mode": "any", "required": count}
    try:
        needs = [
            (i, _ways_to_clear(level, refused, _exact_count(level), signers))
            for i, level in enumerate(levels)
        ]
        return _share_out(needs) is None
    except _TooManyChoices:
        return True


async def _held_active_definition(db: AsyncSession, invoice: Invoice) -> WorkflowDefinition | None:
    """The workflow a new invoice would follow, under ``FOR SHARE`` like
    ``workflow_engine.definition_to_freeze`` and for its reason; ``None``
    rather than a new one when none is switched on."""
    from app.services.workflow_engine import resolve_active_workflow_definition

    for _ in range(3):
        found = await resolve_active_workflow_definition(
            db, invoice.organization_id, invoice.entity_id
        )
        if found is None:
            return None
        held = await db.scalar(
            select(WorkflowDefinition)
            .where(WorkflowDefinition.id == found.id, WorkflowDefinition.is_active.is_(True))
            .with_for_update(read=True)
            .execution_options(populate_existing=True)
        )
        if held is not None:
            return held
        # Switched off while its lock was awaited: another one governs now.
    return None


def _unusable_definition(definition: WorkflowDefinition | None) -> str | None:
    """Why ``definition`` cannot govern an invoice whose steps it replaces, as
    ``params.reason``, or ``None``; who could sign under it is not asked."""
    from app.services.approval_chain import steps_are_unreadable
    from app.services.workflow_step_types import step_config, step_enabled, steps_of

    if definition is None:
        return "missing"
    steps = definition.steps_config
    if not steps_of(steps, "approval") or not step_enabled(steps, "approval"):
        # Replacing broken controls with none would let anyone approve.
        return "no_approval"
    if steps_are_unreadable(step_config(steps, "approval")):
        return "unreadable"
    return None


async def _refusal(
    db: AsyncSession,
    invoice: Invoice,
    instance: WorkflowInstance | None,
    definition: WorkflowDefinition | None,
    *,
    actor,
    org_settings: dict | None,
) -> dict | None:
    """The one rule: what the door answers ``actor``, or ``None``."""
    from app.api.deps import ROLE_ADMIN, holds_any_role
    from app.services.review import awaiting_review
    from app.services.workflow_step_types import step_config

    if not holds_any_role(actor, (ROLE_ADMIN,)):
        return role_not_permitted()
    if not awaiting_review(invoice) or not approval_is_stuck(
        invoice, instance, org_settings=org_settings
    ):
        return coded_refusal(
            INVOICE_STEPS_NOT_REPLACEABLE,
            "An invoice's approval steps are replaced only while it is in review and its own "
            "steps can't be read.",
        )
    reason = _unusable_definition(definition)
    if reason is None:
        if not await _nobody_could_approve(
            db,
            invoice,
            instance,
            actor_id=actor.id,
            approval_config=step_config(definition.steps_config, "approval"),
            org_settings=org_settings,
        ):
            return None
        reason = "no_approver"
    return coded_refusal(
        INVOICE_STEPS_NO_REPLACEMENT, _NO_REPLACEMENT_MESSAGES[reason], reason=reason
    )


async def replace_steps_verdicts(
    db: AsyncSession, invoice: Invoice, *, actor, org_settings: dict | None
) -> dict:
    """``{"replace_steps": None | refusal}`` for ``GET /review-actions``, and
    ``{}`` for every invoice the action is not for. Reads only."""
    from app.services.review import awaiting_review
    from app.services.workflow_engine import (
        get_workflow_instance,
        resolve_active_workflow_definition,
    )

    if not awaiting_review(invoice):
        return {}
    instance = await get_workflow_instance(db, invoice.id)
    if not approval_is_stuck(invoice, instance, org_settings=org_settings):
        return {}
    definition = await resolve_active_workflow_definition(
        db, invoice.organization_id, invoice.entity_id
    )
    return {
        "replace_steps": await _refusal(
            db, invoice, instance, definition, actor=actor, org_settings=org_settings
        )
    }


async def replace_unreadable_steps(
    db: AsyncSession, invoice: Invoice, *, actor, org_settings: dict | None
) -> None:
    """Replace ``invoice``'s frozen steps with the active workflow's and start
    its approval from the first level, or raise the refusal.

    The caller holds the invoice's row lock. The instance and the workflow are
    locked here, in the order every door takes them, and the rule is asked on
    the locked rows.
    """
    from app.services.approval_chain import (
        add_implicated_actor,
        clear_chain_state,
        discard_signed_chain,
        init_chain_for_invoice,
    )
    from app.services.audit_dispatch import dispatch_audit
    from app.services.review import start_review_round
    from app.services.review_notifications import notify_awaiting_approvers
    from app.services.workflow_engine import advance_workflow
    from app.services.workflow_step_types import step_config

    instance = await db.scalar(
        select(WorkflowInstance)
        .where(WorkflowInstance.invoice_id == invoice.id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    definition = await _held_active_definition(db, invoice)
    refused = await _refusal(
        db, invoice, instance, definition, actor=actor, org_settings=org_settings
    )
    if refused is not None:
        code = (
            status.HTTP_403_FORBIDDEN
            if refused["code"] == ROLE_NOT_PERMITTED
            else status.HTTP_409_CONFLICT
        )
        raise HTTPException(status_code=code, detail=refused)

    previous_steps = instance.steps_config_snapshot
    previous_definition_id = instance.definition_id
    new_steps = copy.deepcopy(definition.steps_config)
    approval_config = step_config(new_steps, "approval")

    discarded = discard_signed_chain(instance)
    state = copy.deepcopy(instance.state_data or {})
    clear_chain_state(state)
    # A new review round: every Approve link sent for the old steps binds the
    # old one (`email_action_token.round_from_state_data`).
    state["chain_reset_count"] = int(state.get("chain_reset_count") or 0) + 1
    start_review_round(invoice)
    state[REPLACED_STEPS_KEY] = {
        "steps": previous_steps,
        "definition_id": str(previous_definition_id),
    }
    instance.state_data = state
    instance.steps_config_snapshot = new_steps
    instance.definition_id = definition.id
    add_implicated_actor(invoice, actor.id)
    # A fresh step, and a chain started now: the escalation sweep must not count
    # the time the invoice spent on steps nobody could sign.
    await advance_workflow(
        db,
        instance,
        "review",
        action="approval_steps_replaced",
        assigned_to=invoice.assigned_to_id,
    )
    if approval_config.get("approver_strategy") == "chain":
        init_chain_for_invoice(instance, invoice, approval_config, org_settings=org_settings)

    await dispatch_audit(
        db,
        correlation_id=invoice.correlation_id,
        organization_id=invoice.organization_id,
        actor_id=actor.id,
        action=STEPS_REPLACED_ACTION,
        entity_type="invoice",
        entity_id=invoice.id,
        details={
            "previous_steps": previous_steps,
            "new_steps": new_steps,
            "previous_definition_id": str(previous_definition_id),
            "definition_id": str(definition.id),
            "discarded_approvals": discarded,
        },
    )
    await notify_awaiting_approvers(
        db,
        invoice,
        actor_id=actor.id,
        instance=instance,
        approval_config=approval_config,
        org_settings=org_settings,
    )


def steps_were_replaced(instance) -> bool:
    """Whether ``instance`` runs on steps an admin replaced its own with."""
    state = getattr(instance, "state_data", None)
    return isinstance(state, dict) and isinstance(state.get(REPLACED_STEPS_KEY), dict)


def replaced_config_in_force(
    invoice: Invoice, instance, *, org_settings: dict | None
) -> dict | None:
    """The approval config of the steps a replacement took off ``invoice``, when
    an approval under them would no longer be refused; ``None`` otherwise."""
    from app.services.approval_chain import UnreadableApprovalStep, refuse_unapprovable_step
    from app.services.workflow_step_types import step_config

    if not steps_were_replaced(instance):
        return None
    approval_config = step_config(instance.state_data[REPLACED_STEPS_KEY]["steps"], "approval")
    try:
        refuse_unapprovable_step(invoice, approval_config, org_settings=org_settings)
    except UnreadableApprovalStep:
        return None
    return approval_config


@dataclass(frozen=True, slots=True)
class RestoredSteps:
    """Steps :func:`put_back_replaced_steps` put back, not yet on the trail."""

    approval_config: dict
    #: The ``details`` of the audit row :func:`audit_restored_steps` writes.
    audit_details: dict


async def restore_replaced_steps(
    db: AsyncSession,
    invoice: Invoice,
    instance,
    *,
    actor_id: uuid.UUID | None,
    org_settings: dict | None,
) -> bool:
    """:func:`put_back_replaced_steps`, audited and announced at once. True when
    steps were put back.

    For a door whose refusals and outside questions are behind it: every edit
    of the invoice, and an AI read before it moves the invoice on. The approve
    door and ``/complete`` still have both ahead of them, so they put the steps
    back for their gates and audit it last (decisions §1008).
    """
    from app.services.approval_chain_conflict import surface_segregation_conflict
    from app.services.review import awaiting_review
    from app.services.review_notifications import notify_awaiting_approvers

    restored = await put_back_replaced_steps(db, invoice, instance, org_settings=org_settings)
    if restored is None:
        return False
    await audit_restored_steps(db, invoice, restored, actor_id=actor_id)
    if awaiting_review(invoice):
        await surface_segregation_conflict(
            db,
            invoice,
            instance,
            approval_config=restored.approval_config,
            org_settings=org_settings,
        )
        await notify_awaiting_approvers(
            db,
            invoice,
            actor_id=actor_id,
            instance=instance,
            approval_config=restored.approval_config,
            org_settings=org_settings,
        )
    return True


async def audit_restored_steps(
    db: AsyncSession, invoice: Invoice, restored: RestoredSteps, *, actor_id: uuid.UUID | None
) -> None:
    """The one audit row of a restore. In ``lambda`` audit mode it is sent at
    once and no rollback recalls it, so it is written when nothing the caller
    decides can still undo the restore (decisions §1008)."""
    from app.services.audit_dispatch import dispatch_audit

    await dispatch_audit(
        db,
        correlation_id=invoice.correlation_id,
        organization_id=invoice.organization_id,
        actor_id=actor_id,
        action=STEPS_RESTORED_ACTION,
        entity_type="invoice",
        entity_id=invoice.id,
        details=restored.audit_details,
    )


async def put_back_replaced_steps(
    db: AsyncSession,
    invoice: Invoice,
    instance,
    *,
    org_settings: dict | None,
) -> RestoredSteps | None:
    """Put back the steps :func:`replace_unreadable_steps` took off ``invoice``
    when, as it now stands, an approval under them would no longer be refused;
    ``None`` when nothing was.

    **Writes the rows only: nothing is audited, and nobody is told.** The caller
    owes the :func:`audit_restored_steps` row before it commits.

    The caller holds the invoice's row lock, which a replacement takes too.
    Signatures given under the replacement do not carry over, and its Approve
    links stop working. An invoice approved under the replacement keeps it.
    """
    from app.models.invoice_status import PRE_APPROVAL_STATUSES
    from app.services.approval_chain import (
        clear_chain_state,
        discard_signed_chain,
        init_chain_for_invoice,
    )
    from app.services.review import awaiting_review, start_review_round
    from app.services.workflow_engine import advance_workflow

    if invoice.status not in PRE_APPROVAL_STATUSES:
        return None
    approval_config = replaced_config_in_force(invoice, instance, org_settings=org_settings)
    if approval_config is None:
        return None
    old = instance.state_data[REPLACED_STEPS_KEY]

    await db.execute(
        select(WorkflowInstance.id).where(WorkflowInstance.id == instance.id).with_for_update()
    )
    replaced, replaced_id = instance.steps_config_snapshot, instance.definition_id
    discarded = discard_signed_chain(instance)
    state = copy.deepcopy(instance.state_data)
    clear_chain_state(state)
    del state[REPLACED_STEPS_KEY]
    state["chain_reset_count"] = int(state.get("chain_reset_count") or 0) + 1
    start_review_round(invoice)
    instance.state_data = state
    instance.steps_config_snapshot = old["steps"]
    # The workflow they came from may have been deleted since: nothing held it.
    kept = await db.scalar(
        select(WorkflowDefinition.id)
        .where(WorkflowDefinition.id == uuid.UUID(old["definition_id"]))
        .with_for_update(read=True, key_share=True)
    )
    if kept is not None:
        instance.definition_id = kept
    if awaiting_review(invoice):
        await advance_workflow(
            db,
            instance,
            "review",
            action="approval_steps_restored",
            assigned_to=invoice.assigned_to_id,
        )
        if approval_config.get("approver_strategy") == "chain":
            init_chain_for_invoice(instance, invoice, approval_config, org_settings=org_settings)
    return RestoredSteps(
        approval_config=approval_config,
        audit_details={
            "previous_steps": replaced,
            "new_steps": old["steps"],
            "previous_definition_id": str(replaced_id),
            "definition_id": str(instance.definition_id),
            "discarded_approvals": discarded,
        },
    )

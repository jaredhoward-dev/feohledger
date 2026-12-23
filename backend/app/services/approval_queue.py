"""The "awaiting my decision" queue: the invoices whose review is the caller's
turn right now (decisions §673).

The invoices page's "My Approvals" view once filtered on ``assigned_to_id``
alone, so it listed approved and paid history the caller had once been
assigned, and missed every invoice routed to them by a ``specific`` step or a
chain seat (where nothing sets ``assigned_to_id``). An invoice is now in the
caller's queue when, all of:

* it is in ``ready_for_review``;
* it is the caller's turn: they are its assignee, or a seat the decision awaits
  (``review_notifications.awaiting_seats``: the ``specific`` step's approvers,
  the current chain level's unsigned approvers) names them or someone whose
  active delegate they are, or nothing names the seats (``auto``, an unnamed
  chain level) — the same people the review notification tells;
* the approve door would accept them on it now (``review.review_refusals``,
  the verdict the invoice modal reads), so segregation of duties, the CFO gate
  and the chain's own rules (one level per person, no seat a later level needs)
  hide what the caller could not sign.

Resolved as one id set that the list, its ``/counts`` chips and the ``/ids``
"select all" all narrow by, so the three describe one set; the list reuses the
verdicts it computed when it also serves ``include=review_actions``.

Cost is constant in the number of review rows: the ``ready_for_review`` rows
in the caller's entity scope, their workflow instances in one query, the
approval config of the instance-less rows (email intake, PEPPOL) through one
active-definition lookup per entity, one delegate lookup for every approver
any row names (a per-request ``approval_chain.ApproverLookup`` the verdicts
reuse), and the batched verdict (``review.review_refusals_by_invoice``) over
the rows that are the caller's turn. The control-plane reads grow with the
number of distinct named approvers, never with the rows.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.invoice import Invoice, InvoiceStatus


@dataclass
class AwaitingDecision:
    """The queue: its ids in row order, and each one's review verdict
    (``{"approve": None, "reject": ...}``) as ``review.review_refusals`` states
    it, so a list page of the queue need not compute them again."""

    ids: list[uuid.UUID] = field(default_factory=list)
    verdicts: dict[uuid.UUID, dict] = field(default_factory=dict)


async def awaiting_decision(
    db: AsyncSession,
    actor,
    *,
    org_settings: dict | None,
    entity_id: uuid.UUID | None,
) -> AwaitingDecision:
    """The invoices awaiting ``actor``'s decision (module docstring), within
    the selected entity (``None`` = every entity)."""
    from app.api.deps import holds_any_permission
    from app.api.permissions import PERM_INVOICE_APPROVE
    from app.models.workflow import WorkflowInstance
    from app.services.approval_chain import ApproverLookup, chain_levels_for
    from app.services.review import approval_configs_by_invoice, review_refusals_by_invoice
    from app.services.review_notifications import awaiting_seats
    from app.tenant import apply_entity_scope

    if not holds_any_permission(actor, {PERM_INVOICE_APPROVE}):
        return AwaitingDecision()
    invoices = list(
        (
            await db.execute(
                apply_entity_scope(
                    select(Invoice).where(Invoice.status == InvoiceStatus.ready_for_review),
                    Invoice,
                    entity_id,
                )
            )
        )
        .scalars()
        .all()
    )
    if not invoices:
        return AwaitingDecision()
    instances = {
        row.invoice_id: row
        for row in (
            await db.execute(
                select(WorkflowInstance).where(
                    WorkflowInstance.invoice_id.in_([inv.id for inv in invoices])
                )
            )
        )
        .scalars()
        .all()
    }
    configs = await approval_configs_by_invoice(db, invoices, instances)

    me = str(actor.id)
    seats: dict[uuid.UUID, list[str] | None] = {
        inv.id: awaiting_seats(instances.get(inv.id), inv, configs[inv.id], org_settings)
        for inv in invoices
        if inv.assigned_to_id != actor.id
    }
    # Every approver a row names, for whose-turn and for the gates' own
    # named-approver and chain-conflict checks, resolved in one lookup.
    named: set[str] = {uid for ids in seats.values() if ids for uid in ids}
    for inv in invoices:
        config = configs[inv.id]
        if config.get("approver_strategy") == "specific":
            named.update(str(x) for x in config.get("approver_ids") or [])
            if config.get("approver_id"):
                named.add(str(config["approver_id"]))
        levels, _ = chain_levels_for(instances.get(inv.id), inv, config, org_settings=org_settings)
        for level in levels:
            named.update(str(x) for x in level.get("approver_ids") or [])
    approvers = ApproverLookup()
    # Delegates in the workspace the actor acts in: the one these invoices are in.
    workspace_id = actor.workspace_id
    await approvers.prefetch_delegates(sorted(named), workspace_id)
    covered = {
        principal
        for principal, d in (await approvers.delegates(sorted(named), workspace_id)).items()
        if d == me
    }

    def my_turn(inv: Invoice) -> bool:
        if inv.assigned_to_id == actor.id:
            return True
        ids = seats.get(inv.id)
        if ids is None:
            return False
        if not ids:
            return True
        return me in ids or any(uid in covered for uid in ids)

    mine = [inv for inv in invoices if my_turn(inv)]
    if not mine:
        return AwaitingDecision()
    verdicts = await review_refusals_by_invoice(
        db,
        mine,
        actor=actor,
        org_settings=org_settings,
        instances=instances,
        approval_configs=configs,
        approvers=approvers,
    )
    accepted = [inv.id for inv in mine if verdicts[inv.id]["approve"] is None]
    return AwaitingDecision(ids=accepted, verdicts={i: verdicts[i] for i in accepted})


async def awaiting_decision_ids(
    db: AsyncSession,
    actor,
    *,
    org_settings: dict | None,
    entity_id: uuid.UUID | None,
) -> list[uuid.UUID]:
    """The ids of :func:`awaiting_decision`."""
    return (await awaiting_decision(db, actor, org_settings=org_settings, entity_id=entity_id)).ids

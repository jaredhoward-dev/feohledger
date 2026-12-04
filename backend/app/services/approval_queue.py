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
  and the chain's level-reuse rule hide what the caller could not sign.

Resolved as one id set that the list, its ``/counts`` chips and the ``/ids``
"select all" all narrow by, so the three describe one set. Cost: the
``ready_for_review`` rows in the caller's entity scope, their workflow
instances in one query, one delegate lookup for the union of named seats, and
the batched verdict (``review.review_refusals_by_invoice``) over the rows that
are the caller's turn.
"""

from __future__ import annotations

import uuid

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.invoice import Invoice, InvoiceStatus


async def awaiting_decision_ids(
    db: AsyncSession,
    actor,
    *,
    org_settings: dict | None,
    entity_id: uuid.UUID | None,
) -> list[uuid.UUID]:
    """The ids of the invoices awaiting ``actor``'s decision (module docstring),
    within the selected entity (``None`` = every entity)."""
    from app.api.deps import holds_any_permission
    from app.api.permissions import PERM_INVOICE_APPROVE
    from app.models.workflow import WorkflowInstance
    from app.services.approval_chain import active_delegates
    from app.services.review import resolve_approval_config, review_refusals_by_invoice
    from app.services.review_notifications import awaiting_seats
    from app.tenant import apply_entity_scope

    if not holds_any_permission(actor, {PERM_INVOICE_APPROVE}):
        return []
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
        return []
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

    me = str(actor.id)
    seats: dict[uuid.UUID, list[str] | None] = {}
    for inv in invoices:
        if inv.assigned_to_id == actor.id:
            continue
        instance = instances.get(inv.id)
        config = await resolve_approval_config(db, inv, instance)
        seats[inv.id] = awaiting_seats(instance, inv, config, org_settings)
    named = sorted({uid for ids in seats.values() if ids for uid in ids if uid != me})
    covered = {principal for principal, d in (await active_delegates(named)).items() if d == me}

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
        return []
    verdicts = await review_refusals_by_invoice(db, mine, actor=actor, org_settings=org_settings)
    return [inv.id for inv in mine if verdicts[inv.id]["approve"] is None]

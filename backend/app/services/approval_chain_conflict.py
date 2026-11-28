"""Surface an approval chain that segregation of duties has made unclearable.

An ``all``-mode chain level needs every named approver's signature, and
segregation of duties refuses anyone implicated in the payable. When a level
names such a person and no escalation can substitute them
(``approval_chain.segregation_conflicts``), the invoice can never be approved
as configured. The control still fails closed — nobody signs in their place and
their seat is never dropped from the requirement — but it used to fail
SILENTLY: the invoice sat in ``ready_for_review`` with nothing naming why.

This module is the "tell a human" half (decisions §608): it opens one
``approval_chain_conflict`` exception on the invoice, naming the level, so an
admin can route it — reject it for rework, or have the definition's escalation
substitute an eligible approver. It is not payment-blocking (an invoice in
review cannot be paid anyway) and it never changes who may approve.

Called wherever the chain's requirement or the implicated set can change while
the invoice is in review: an approval that leaves the chain incomplete
(``review.approve_invoice``), a recall, which implicates the recaller and
re-runs the chain (``review.recall_approval``), and the escalation sweep when
it cannot escalate an instance (``approval_escalation``). A chain whose FIRST
level is made only of refused people takes no approval at all; there the
refused approver's own ``approval_segregation`` refusal names the conflict
(``params.chain_conflict``, ``review._identity_gates``) and the sweep, when it
runs, opens the row.
"""

from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.exception import Exception as APException
from app.models.invoice import Invoice, InvoiceStatus

#: ``Exception.exception_type`` of the row this module opens.
APPROVAL_CHAIN_CONFLICT_EXCEPTION_TYPE = "approval_chain_conflict"


def conflict_description(conflicts: list[dict]) -> str:
    """The English sentence for a person. Names the level(s), never a user id
    or anything from the invoice."""
    names = ", ".join(f"“{c['name']}”" for c in conflicts)
    plural = len(conflicts) > 1
    return (
        f"Approval level{'s' if plural else ''} {names} require{'' if plural else 's'} "
        "every named approver, but at least one of them is involved in creating this "
        "invoice, so segregation of duties refuses their approval, and no escalation "
        "can substitute them. The invoice cannot be approved as configured: reject it "
        "for rework, or escalate the level to an eligible approver."
    )


async def find_conflicts(
    db: AsyncSession,
    invoice: Invoice,
    instance,
    *,
    approval_config: dict,
    org_settings: dict | None,
) -> list[dict]:
    """``approval_chain.segregation_conflicts`` for ``invoice`` as it stands.

    Ineligible is exactly who the approval path refuses
    (``approval_chain.escalation_ineligible``: implicated actors, receipt and
    inspection recorders), and nothing when the step opted out of segregation.
    """
    from app.services.approval_chain import (
        chain_levels_for,
        escalation_ineligible,
        inspection_recorders,
        receipt_recorders,
        segregation_conflicts,
    )

    if approval_config.get("require_segregation", True) is False:
        return []
    levels, start = chain_levels_for(instance, invoice, approval_config, org_settings=org_settings)
    if not levels:
        return []
    ineligible = escalation_ineligible(
        invoice,
        approval_config,
        await receipt_recorders(db, invoice),
        await inspection_recorders(db, invoice),
    )
    return segregation_conflicts(levels, ineligible, start=start)


async def surface_segregation_conflict(
    db: AsyncSession,
    invoice: Invoice,
    instance=None,
    *,
    approval_config: dict | None = None,
    org_settings: dict | None = None,
) -> APException | None:
    """Open the ``approval_chain_conflict`` exception when ``invoice``'s chain
    cannot clear. Returns the new row, or ``None`` when there is no conflict or
    a live (open / escalated) one already names this invoice.

    ``instance`` / ``approval_config`` are looked up when not handed in.
    """
    from app.services.exception_service import create_exception
    from app.services.review import resolve_approval_config
    from app.services.workflow_engine import get_workflow_instance

    if invoice.status != InvoiceStatus.ready_for_review:
        # Only an invoice awaiting review can be stranded in it.
        return None
    if instance is None:
        instance = await get_workflow_instance(db, invoice.id)
    if approval_config is None:
        approval_config = await resolve_approval_config(db, invoice, instance)
    if approval_config.get("approver_strategy") != "chain":
        return None
    conflicts = await find_conflicts(
        db, invoice, instance, approval_config=approval_config, org_settings=org_settings
    )
    if not conflicts:
        return None
    live = await db.scalar(
        select(APException.id)
        .where(
            APException.invoice_id == invoice.id,
            APException.exception_type == APPROVAL_CHAIN_CONFLICT_EXCEPTION_TYPE,
            APException.status.in_(("open", "escalated")),
        )
        .limit(1)
    )
    if live is not None:
        return None
    return await create_exception(
        db,
        exception_type=APPROVAL_CHAIN_CONFLICT_EXCEPTION_TYPE,
        description=conflict_description(conflicts),
        severity="error",
        status="open",
        organization_id=invoice.organization_id,
        invoice=invoice,
        # No person's own act is under review here: the conflict is between a
        # configured level and the invoice's implicated set. Naming the
        # implicated approver would be meaningless on a row that exists to
        # route around them, and naming anyone else would be invented.
        raised_by_user_id=None,
    )

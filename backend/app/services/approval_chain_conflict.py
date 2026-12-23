"""Surface an approval chain that segregation of duties has made unclearable.

An ``all``-mode chain level needs every named approver's signature, an
``any``-mode one ``required`` of them, and segregation of duties refuses anyone
implicated in the payable. When a level names such a person, the people left
cannot meet its requirement (§612 for ``any`` mode), and no escalation can
substitute them
(``approval_chain.segregation_conflicts``), the invoice can never be approved
as configured. The control still fails closed — nobody signs in their place and
their seat is never dropped from the requirement — but it used to fail
SILENTLY: the invoice sat in ``ready_for_review`` with nothing naming why.

This module is the "tell a human" half (decisions §606): it opens one
``approval_chain_conflict`` exception on the invoice, naming the level, so an
admin can route it. The level's escalation targets are frozen in the
invoice's chain snapshot, and a conflict is only reported when none of them can
substitute, so nothing an admin edits reaches this invoice's chain: the way out
is to reject it and have it entered again by someone who holds no seat on the
level, and to fix the level in the workflow definition for invoices to come.
It is not payment-blocking (an invoice in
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

import hashlib
import json

from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.exception import Exception as APException
from app.models.invoice import Invoice, InvoiceStatus

#: ``Exception.exception_type`` of the row this module opens.
APPROVAL_CHAIN_CONFLICT_EXCEPTION_TYPE = "approval_chain_conflict"

#: ``description_params`` key holding :func:`conflict_set_key` on the row. The
#: row has no ``description_code``, so the queue renders the English
#: ``description`` and never reads this; it exists for the dedupe.
CONFLICT_SET_PARAM = "conflict_set"


def conflict_set_key(conflicts: list[dict]) -> str:
    """An opaque digest of WHICH levels are stranded by WHOM: each conflict's
    level index and its sorted blocked ids. Opaque so the row carries no user
    id; stable so a sweep tick that finds the same strand recognises the row a
    person already closed (decisions §606)."""
    canonical = sorted(
        (int(c["level"]), sorted(str(u) for u in c.get("blocked_user_ids") or []))
        for c in conflicts
    )
    return hashlib.sha256(json.dumps(canonical).encode()).hexdigest()


def conflict_finding(conflicts: list[dict]) -> dict:
    """The catalogue description (``exception.approval_chain_conflict``):
    ``{code, params, message}``. Names the level(s), never a user id or
    anything from the invoice."""
    from app.services.invoice_warning_catalog import exception_finding

    # A list, not a pre-joined string: each client quotes and joins the names
    # in its reader's locale (the catalogue's `list` kind).
    return exception_finding("approval_chain_conflict", levels=[c["name"] for c in conflicts])


def conflict_description(conflicts: list[dict]) -> str:
    """The English sentence for a person (the finding's ``message``)."""
    return conflict_finding(conflicts)["message"]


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
        cfo_seat_signers,
        chain_levels_for,
        escalation_ineligible,
        inspection_recorders,
        receipt_recorders,
        segregation_conflicts,
    )
    from app.services.review import cfo_signature_required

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
    if not ineligible:
        return []
    # Past the CFO limit every signature is a CFO's (decisions §885).
    seat_signers = None
    if await cfo_signature_required(db, invoice, approval_config, org_settings=org_settings):
        seat_signers = await cfo_seat_signers(levels[start:], invoice.organization_id)
    return segregation_conflicts(levels, ineligible, start=start, seat_signers=seat_signers)


async def surface_segregation_conflict(
    db: AsyncSession,
    invoice: Invoice,
    instance=None,
    *,
    approval_config: dict | None = None,
    org_settings: dict | None = None,
) -> APException | None:
    """Open the ``approval_chain_conflict`` exception when ``invoice``'s chain
    cannot clear. Returns the new row, or ``None`` when there is no conflict,
    a live (open / escalated) one already names this invoice, or a row of ANY
    status already recorded this same conflict set (:func:`conflict_set_key`).

    A person who resolved or dismissed the row has seen it; the escalation
    sweep runs every tick, so re-opening it for an unchanged strand would add
    an audit row and an outbound ``exception.raised`` webhook each time while
    the invoice stays exactly as stranded. Only a changed set — another level,
    another blocked seat — is news worth a new row.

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
    # Check-then-insert under the invoice's row lock (decisions §806). Nothing
    # else makes the dedupe below hold: two transactions that both read "no
    # live row" both insert, each with its own audit row and `exception.raised`
    # webhook. The approval and recall doors already hold this lock
    # (`get_invoice_for_update`, taken before the instance by every door), so
    # for them this re-lock is a no-op; the escalation sweep, which released
    # its instance lock before calling here, waits for a concurrent caller to
    # commit, and the dedupe read that follows — a new statement, so a fresh
    # READ COMMITTED snapshot — then sees that caller's row. An id-only select
    # so a caller's unflushed edits on ``invoice`` are never overwritten.
    await db.execute(select(Invoice.id).where(Invoice.id == invoice.id).with_for_update())
    key = conflict_set_key(conflicts)
    seen = await db.scalar(
        select(APException.id)
        .where(
            APException.invoice_id == invoice.id,
            APException.exception_type == APPROVAL_CHAIN_CONFLICT_EXCEPTION_TYPE,
            or_(
                APException.status.in_(("open", "escalated")),
                APException.description_params[CONFLICT_SET_PARAM].astext == key,
            ),
        )
        .limit(1)
    )
    if seen is not None:
        return None
    finding = conflict_finding(conflicts)
    return await create_exception(
        db,
        exception_type=APPROVAL_CHAIN_CONFLICT_EXCEPTION_TYPE,
        description=finding["message"],
        description_code=finding["code"],
        # The dedupe key rides beside the sentence's own params; a reader
        # renders only the params the code declares.
        description_params={**finding["params"], CONFLICT_SET_PARAM: key},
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

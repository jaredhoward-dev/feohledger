"""Surface an approval chain that segregation of duties, or the CFO limit, has
made unclearable.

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

Past the CFO limit (``require_cfo_above``) a level can also be short of a CFO:
only a CFO's signature counts, and too few seats have a CFO to sign them. Each
manager is refused with ``approval_cfo_required``, which is true and says
nothing of the chain. Such a level opens the same exception type with a
sentence of its own (``approval_chain_cfo_shortfall``, decisions §922),
because the way out is another one: entering the invoice again does not help
unless the level names a CFO. A level that names nobody is open to the
workspace's active CFOs, and short when too few of them may sign it: none hold
the role (decisions §940), or those who do are refused on this invoice
(decisions §971). Each of the two has a sentence of its own, because no
approver is named there to appoint a delegate: the way out is the CFO role
given to somebody (:data:`OPEN_LEVEL_SENTENCES`).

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
from collections.abc import Collection

from sqlalchemy import and_, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.exception import Exception as APException
from app.models.invoice import Invoice, InvoiceStatus

#: ``Exception.exception_type`` of the row this module opens.
APPROVAL_CHAIN_CONFLICT_EXCEPTION_TYPE = "approval_chain_conflict"

#: ``description_params`` key holding :func:`conflict_set_key` on the row. The
#: sentence does not declare it, so no reader renders it; it exists for the
#: dedupe.
CONFLICT_SET_PARAM = "conflict_set"


#: Marks a conflict as a level short of a CFO (``approval_chain.cfo_shortfalls``)
#: rather than one segregation of duties strands.
CFO_SHORTFALL = "cfo_shortfall"


#: ``approval_chain.cfo_shortfalls``'s key saying why a level that names
#: nobody is short (its ``OPEN_LEVEL_*`` values).
OPEN_LEVEL = "open_level"

#: The sentence for a level that names nobody, by why it is short of a CFO
#: (decisions §971). Keyed by ``approval_chain.OPEN_LEVEL_NO_CFO`` /
#: ``OPEN_LEVEL_CFOS_REFUSED``; a value this does not know gets the general
#: CFO sentence, never none.
OPEN_LEVEL_SENTENCES = {
    "no_cfo": "approval_chain_open_level_no_cfo",
    "cfos_refused": "approval_chain_open_level_cfos_refused",
}

#: Every sentence a row of this type can carry, in the order the rows open.
SENTENCES = (
    "approval_chain_conflict",
    "approval_chain_cfo_shortfall",
    *OPEN_LEVEL_SENTENCES.values(),
)


def sentence_of(conflict: dict) -> str:
    """Which catalogue sentence (the code without its ``exception.`` prefix)
    describes ``conflict``: by what would mend it."""
    if not conflict.get(CFO_SHORTFALL):
        return "approval_chain_conflict"
    return OPEN_LEVEL_SENTENCES.get(conflict.get(OPEN_LEVEL), "approval_chain_cfo_shortfall")


def conflict_set_key(conflicts: list[dict]) -> str:
    """An opaque digest of WHICH levels are stranded by WHOM: each conflict's
    level index and its sorted blocked ids, and that it is short of a CFO when
    it is. Opaque so the row carries no user id; stable so a sweep tick that
    finds the same strand recognises the row a person already closed (decisions
    §606).

    An open level whose CFOs are refused is marked too, so that it is news
    after a row closed while the workspace had no CFO at all: the way out
    changed. The no-CFO case adds nothing, which keeps the key of every row
    written before decisions §971."""
    from app.services.approval_chain import OPEN_LEVEL_CFOS_REFUSED

    canonical = sorted(
        (
            int(c["level"]),
            sorted(str(u) for u in c.get("blocked_user_ids") or []),
            *([CFO_SHORTFALL] if c.get(CFO_SHORTFALL) else []),
            *(
                [OPEN_LEVEL_CFOS_REFUSED]
                if c.get(CFO_SHORTFALL) and c.get(OPEN_LEVEL) == OPEN_LEVEL_CFOS_REFUSED
                else []
            ),
        )
        for c in conflicts
    )
    return hashlib.sha256(json.dumps(canonical).encode()).hexdigest()


def conflict_finding(conflicts: list[dict]) -> dict:
    """The catalogue description of ``conflicts``, all of one kind
    (:func:`sentence_of`; the first's is used): ``{code, params, message}``.
    ``exception.approval_chain_conflict`` for levels segregation strands,
    ``exception.approval_chain_cfo_shortfall`` for named levels short of a CFO,
    and for levels naming nobody ``exception.approval_chain_open_level_no_cfo``
    or ``..._open_level_cfos_refused`` (decisions §971). Names the level(s),
    never a user id or anything from the invoice."""
    from app.services.invoice_warning_catalog import exception_finding

    # A list, not a pre-joined string: each client quotes and joins the names
    # in its reader's locale (the catalogue's `list` kind).
    return exception_finding(
        sentence_of(conflicts[0]) if conflicts else "approval_chain_conflict",
        levels=[c["name"] for c in conflicts],
    )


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
    """The levels of ``invoice``'s chain, as it stands, that nobody can clear:
    ``approval_chain.segregation_conflicts`` and, past the CFO limit,
    ``approval_chain.cfo_shortfalls`` (marked :data:`CFO_SHORTFALL`), each level
    at most once.

    Ineligible is exactly who the approval path refuses
    (``approval_chain.escalation_ineligible``: implicated actors, receipt and
    inspection recorders), and nobody when the step opted out of segregation.

    A level both rules strand is reported by what would mend it. When it would
    be short of a CFO whoever had entered the invoice, entering it again
    changes nothing, so the CFO sentence is the true one; otherwise segregation
    is what took the last CFO away.
    """
    from app.services.approval_chain import (
        cfo_seat_signers,
        cfo_shortfalls,
        chain_levels_for,
        escalation_ineligible,
        inspection_recorders,
        names_nobody,
        receipt_recorders,
        segregation_conflicts,
        workspace_active_cfos,
    )
    from app.services.review import cfo_signature_required

    levels, start = chain_levels_for(instance, invoice, approval_config, org_settings=org_settings)
    if not levels:
        return []
    ineligible: set[str] = set()
    if approval_config.get("require_segregation", True) is not False:
        ineligible = escalation_ineligible(
            invoice,
            approval_config,
            await receipt_recorders(db, invoice),
            await inspection_recorders(db, invoice),
        )
    # Past the CFO limit every signature is a CFO's (decisions §885).
    seat_signers = None
    workspace_cfos: set[str] | None = None
    if await cfo_signature_required(db, invoice, approval_config, org_settings=org_settings):
        seat_signers = await cfo_seat_signers(levels[start:], invoice.organization_id)
        # A level that names nobody is open to every approver, which past the
        # limit means to the workspace's CFOs: read only when the chain has one
        # (decisions §940, §971).
        if any(names_nobody(level) for level in levels[start:]):
            workspace_cfos = await workspace_active_cfos(invoice.organization_id)

    def short_of_a_cfo(refused: Collection[str]) -> list[dict]:
        found = cfo_shortfalls(
            levels, refused, seat_signers, start=start, workspace_cfos=workspace_cfos
        )
        return [{**conflict, CFO_SHORTFALL: True} for conflict in found]

    # Later entries give way to earlier ones on the same level.
    found = [
        *short_of_a_cfo(()),
        *segregation_conflicts(levels, ineligible, start=start, seat_signers=seat_signers),
        *short_of_a_cfo(ineligible),
    ]
    by_level: dict[int, dict] = {}
    for conflict in found:
        by_level.setdefault(conflict["level"], conflict)
    return [by_level[level] for level in sorted(by_level)]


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

    Levels segregation strands, levels short of a CFO and levels naming nobody
    that no CFO can sign have different ways out, so each kind
    (:func:`sentence_of`) is a row of its own, deduplicated against its own
    kind; when several open, the first is returned.

    A person who resolved or dismissed the row has seen it; the escalation
    sweep runs every tick, so re-opening it for an unchanged strand would add
    an audit row and an outbound ``exception.raised`` webhook each time while
    the invoice stays exactly as stranded. Only a changed set — another level,
    another blocked seat — is news worth a new row.

    ``instance`` / ``approval_config`` are looked up when not handed in.
    """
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
    opened: list[APException] = []
    for sentence in SENTENCES:
        kind = [c for c in conflicts if sentence_of(c) == sentence]
        if kind and (row := await _open_once(db, invoice, kind)) is not None:
            opened.append(row)
    return opened[0] if opened else None


async def _open_once(
    db: AsyncSession, invoice: Invoice, conflicts: list[dict]
) -> APException | None:
    """Open one row for ``conflicts``, all of one kind, unless a live one of
    that kind names the invoice or a row of any status recorded the same set.
    The caller holds the invoice's row lock."""
    from app.services.exception_service import create_exception

    key = conflict_set_key(conflicts)
    finding = conflict_finding(conflicts)
    seen = await db.scalar(
        select(APException.id)
        .where(
            APException.invoice_id == invoice.id,
            APException.exception_type == APPROVAL_CHAIN_CONFLICT_EXCEPTION_TYPE,
            or_(
                and_(
                    APException.status.in_(("open", "escalated")),
                    or_(
                        APException.description_code == finding["code"],
                        # A row from before the descriptions had codes.
                        APException.description_code.is_(None),
                    ),
                ),
                APException.description_params[CONFLICT_SET_PARAM].astext == key,
            ),
        )
        .limit(1)
    )
    if seen is not None:
        return None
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
        # configured level and the invoice's implicated set, or its CFO limit. Naming the
        # implicated approver would be meaningless on a row that exists to
        # route around them, and naming anyone else would be invented.
        raised_by_user_id=None,
    )

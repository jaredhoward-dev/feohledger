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
the role (decisions §940), those who do are refused on this invoice or sign
another level (decisions §971), or fewer people hold it than the level needs
signatures (decisions §997). Each has a sentence of its own, because no
approver is named there to appoint a delegate: the way out is the CFO role
given to somebody (:data:`OPEN_LEVEL_SENTENCES`). When the reason changes, the
live row for the old one is closed, since its advice no longer applies
(:func:`_close_answered`).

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
from collections.abc import Collection, Iterable
from dataclasses import dataclass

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
#: ``OPEN_LEVEL_CFOS_REFUSED`` / ``OPEN_LEVEL_TOO_FEW_CFOS``; a value this does
#: not know gets the general CFO sentence, never none.
OPEN_LEVEL_SENTENCES = {
    "no_cfo": "approval_chain_open_level_no_cfo",
    "cfos_refused": "approval_chain_open_level_cfos_refused",
    "too_few_cfos": "approval_chain_open_level_too_few_cfos",
}

#: Every sentence a row of this type can carry, in the order the rows open.
SENTENCES = (
    "approval_chain_conflict",
    "approval_chain_cfo_shortfall",
    *OPEN_LEVEL_SENTENCES.values(),
)

#: Which sentences a row stored before the kind was part of its key
#: (:func:`_key_without_kind`) can carry and still be about a conflict of this
#: one (decisions §997). Under §940 an open level had the named level's
#: sentence, and under §971 one with too few CFOs had the refused-CFOs one.
_OLDER_SENTENCES = {
    "approval_chain_open_level_no_cfo": ("approval_chain_cfo_shortfall",),
    "approval_chain_open_level_too_few_cfos": ("approval_chain_open_level_cfos_refused",),
}

#: Who and what the queue and the trail name as having closed a row whose
#: reason changed (:func:`_close_answered`).
ANSWERED_ACTOR = "Approval chain check"
ANSWERED_RESOLUTION = (
    "Closed automatically: the approval level is still stuck, but no longer for the "
    "reason given here."
)
VIA_CONFLICT_CHECK = "approval_chain_conflict"


def sentence_of(conflict: dict) -> str:
    """Which catalogue sentence (the code without its ``exception.`` prefix)
    describes ``conflict``: by what would mend it."""
    if not conflict.get(CFO_SHORTFALL):
        return "approval_chain_conflict"
    return OPEN_LEVEL_SENTENCES.get(conflict.get(OPEN_LEVEL), "approval_chain_cfo_shortfall")


def conflict_set_key(conflicts: list[dict]) -> str:
    """An opaque digest of WHICH levels are stranded by WHOM and for what
    reason: each conflict's sentence (:func:`sentence_of`), level index and
    sorted blocked ids. Opaque so the row carries no user id; stable so a sweep
    tick that finds the same strand recognises the row a person already closed
    (decisions §606).

    The sentence is part of it because the way out is: a level that named
    people and is now open to everyone strands nobody in particular either way,
    and a person who closed the first row was never told of the second
    (decisions §997). Rows stored before that are matched by
    :func:`_key_without_kind`."""
    return _digest(
        (sentence_of(c), int(c["level"]), sorted(str(u) for u in c.get("blocked_user_ids") or []))
        for c in conflicts
    )


def _key_without_kind(conflicts: list[dict]) -> str:
    """The key rows were stored with before decisions §997. Read, never
    written: changing it would reopen every row a person has closed."""
    refused = ("cfos_refused", "too_few_cfos")
    return _digest(
        (
            int(c["level"]),
            sorted(str(u) for u in c.get("blocked_user_ids") or []),
            *([CFO_SHORTFALL] if c.get(CFO_SHORTFALL) else []),
            *(["cfos_refused"] if c.get(CFO_SHORTFALL) and c.get(OPEN_LEVEL) in refused else []),
        )
        for c in conflicts
    )


def _digest(entries: Iterable[tuple]) -> str:
    return hashlib.sha256(json.dumps(sorted(entries)).encode()).hexdigest()


def conflict_finding(conflicts: list[dict]) -> dict:
    """The catalogue description of ``conflicts``, all of one kind
    (:func:`sentence_of`; the first's is used): ``{code, params, message}``.
    ``exception.approval_chain_conflict`` for levels segregation strands,
    ``exception.approval_chain_cfo_shortfall`` for named levels short of a CFO,
    and for levels naming nobody ``exception.approval_chain_open_level_no_cfo``,
    ``..._open_level_cfos_refused`` (decisions §971) or
    ``..._open_level_too_few_cfos`` (decisions §997). Names the level(s),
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


@dataclass(frozen=True)
class ConflictRows:
    """What one pass did to the queue: the row it opened (the first, of
    several), and whether it changed anything the caller has to commit."""

    opened: APException | None = None
    changed: bool = False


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
    kind; when several open, the first is returned. A live row whose reason for
    an open level no longer holds is closed, also when no row is opened
    (:func:`_close_answered`); a caller that commits only on a change asks
    :func:`refresh_conflict_rows`.

    A person who resolved or dismissed the row has seen it; the escalation
    sweep runs every tick, so re-opening it for an unchanged strand would add
    an audit row and an outbound ``exception.raised`` webhook each time while
    the invoice stays exactly as stranded. Only a changed set — another level,
    another blocked seat — is news worth a new row.

    ``instance`` / ``approval_config`` are looked up when not handed in.
    """
    rows = await refresh_conflict_rows(
        db, invoice, instance, approval_config=approval_config, org_settings=org_settings
    )
    return rows.opened


async def refresh_conflict_rows(
    db: AsyncSession,
    invoice: Invoice,
    instance=None,
    *,
    approval_config: dict | None = None,
    org_settings: dict | None = None,
) -> ConflictRows:
    """:func:`surface_segregation_conflict`, also saying whether anything was
    written: a row can be closed with none opened."""
    from app.services.review import resolve_approval_config
    from app.services.workflow_engine import get_workflow_instance

    if invoice.status != InvoiceStatus.ready_for_review:
        # Only an invoice awaiting review can be stranded in it.
        return ConflictRows()
    if instance is None:
        instance = await get_workflow_instance(db, invoice.id)
    if approval_config is None:
        approval_config = await resolve_approval_config(db, invoice, instance)
    if approval_config.get("approver_strategy") != "chain":
        return ConflictRows()
    conflicts = await find_conflicts(
        db, invoice, instance, approval_config=approval_config, org_settings=org_settings
    )
    if not conflicts:
        return ConflictRows()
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
    current = {sentence_of(c) for c in conflicts}
    for sentence in SENTENCES:
        kind = [c for c in conflicts if sentence_of(c) == sentence]
        if kind and (row := await _open_once(db, invoice, kind)) is not None:
            opened.append(row)
    closed = await _close_answered(db, invoice, current, opened=opened, org_settings=org_settings)
    return ConflictRows(opened[0] if opened else None, changed=bool(opened) or closed)


async def _close_answered(
    db: AsyncSession,
    invoice: Invoice,
    current: Collection[str],
    *,
    opened: Collection[APException],
    org_settings: dict | None,
) -> bool:
    """Close the live rows that give a reason for an open level that no longer
    holds (decisions §997): the "nobody has the CFO role" row, say, once
    somebody has it and this invoice refuses them. ``current`` is every sentence
    the invoice's conflicts have now; a row with one of those stays. Returns
    whether any was closed.

    Asked on every pass that finds an open level short, whether or not it opened
    a row (``opened``): the row for the present reason may be live already, or
    one a person has closed, and what the old row says is untrue either way.

    When the present reason has a live row, that row takes over what people did
    with the old one: its escalation and note, its assignee, its deadline (as
    ``invoice_warnings._ensure_exception`` does, §705), each on the trail. A
    row is resolved with no decider and its own ``exception.resolved`` audit
    row; and its key is dropped, because nobody has judged it: should the old
    reason come back, it is news again. The type blocks no payment, so no
    sign-off is given here.

    The caller holds the invoice's row lock, which every resolve door takes
    before the exception's."""
    from app.services.exception_lifecycle import (
        is_being_decided,
        record_assignment,
        record_decision,
    )

    present = {f"exception.{s}" for s in OPEN_LEVEL_SENTENCES.values() if s in current}
    if not present:
        return False
    rows = (
        await db.scalars(
            select(APException)
            .where(
                APException.invoice_id == invoice.id,
                APException.exception_type == APPROVAL_CHAIN_CONFLICT_EXCEPTION_TYPE,
                APException.status.in_(("open", "escalated")),
                APException.description_code.in_(
                    [f"exception.{s}" for s in OPEN_LEVEL_SENTENCES.values()]
                ),
            )
            .order_by(APException.id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
    ).all()
    gone = [r for r in rows if r.description_code not in present and not is_being_decided(r.id)]
    live = [r for r in rows if r.description_code in present and not is_being_decided(r.id)]
    # The row just opened, if one was, else one that was there.
    heir = next((r for r in live if r in opened), live[0] if live else None)
    for row in gone:
        if heir is not None:
            if row.status == "escalated" and heir.status != "escalated":
                await record_decision(
                    db,
                    exception=heir,
                    action="escalate",
                    resolution=row.resolution or "",
                    actor_id=None,
                    actor_name=ANSWERED_ACTOR,
                    invoice=invoice,
                    via=VIA_CONFLICT_CHECK,
                    org_settings=org_settings,
                )
            if heir.assigned_to_user_id is None and row.assigned_to_user_id is not None:
                heir.assigned_to_user_id = row.assigned_to_user_id
                heir.assigned_to = row.assigned_to
                await record_assignment(
                    db,
                    exception=heir,
                    assigned_to_user_id=row.assigned_to_user_id,
                    actor_id=None,
                    invoice=invoice,
                )
            if row.due_at is not None and (heir.due_at is None or row.due_at < heir.due_at):
                heir.due_at = row.due_at
        await record_decision(
            db,
            exception=row,
            action="resolve",
            resolution=ANSWERED_RESOLUTION,
            actor_id=None,
            actor_name=ANSWERED_ACTOR,
            invoice=invoice,
            via=VIA_CONFLICT_CHECK,
            org_settings=org_settings,
        )
        row.description_params = {
            k: v for k, v in (row.description_params or {}).items() if k != CONFLICT_SET_PARAM
        }
    return bool(gone)


async def _open_once(
    db: AsyncSession, invoice: Invoice, conflicts: list[dict]
) -> APException | None:
    """Open one row for ``conflicts``, all of one kind, unless a live one of
    that kind names the invoice or a row of any status recorded the same set.
    The caller holds the invoice's row lock."""
    from app.services.exception_service import create_exception

    key = conflict_set_key(conflicts)
    sentence = sentence_of(conflicts[0])
    older_codes = [f"exception.{s}" for s in (sentence, *_OLDER_SENTENCES.get(sentence, ()))]
    stored_key = APException.description_params[CONFLICT_SET_PARAM].astext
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
                stored_key == key,
                # A row from before the key carried the kind, whose sentence
                # says which kind it was.
                and_(
                    stored_key == _key_without_kind(conflicts),
                    or_(
                        APException.description_code.in_(older_codes),
                        APException.description_code.is_(None),
                    ),
                ),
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

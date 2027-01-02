"""Approval chain engine — multi-level routing, delegation, segregation.

Handles:
- Multi-level approval chains (amount-based level resolution, sequential advancement)
- Delegation / out-of-office proxy resolution
- Segregation of duties (uploader ≠ approver)
"""

from __future__ import annotations

import copy
import logging
import math
import uuid
from collections.abc import Collection, Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from decimal import Decimal, InvalidOperation
from types import SimpleNamespace
from typing import NoReturn

from fastapi import HTTPException, status
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.refusals import coded_refusal
from app.models.invoice import Invoice
from app.models.workflow import WorkflowInstance
from app.services.workflow_step_types import spellings_of, unreadable_field

logger = logging.getLogger(__name__)

# Stable codes for the approval path's refusals (`api/refusals.coded_refusal`):
# each identifies ONE sentence, which the web (`api/codedRefusals.ts`) and
# mobile (`l10n/coded_refusal_messages.dart`) state in the reader's language,
# falling back to the English `message` for a code a client predates.
APPROVAL_SEGREGATION = "approval_segregation"
APPROVAL_SEGREGATION_RECEIVER = "approval_segregation_receiver"
APPROVAL_SEGREGATION_INSPECTOR = "approval_segregation_inspector"
APPROVAL_LEVEL_REUSE = "approval_level_reuse"
#: The signature would use up a seat a later level cannot clear without
#: (:func:`later_level_needing`, decisions §885). ``params.level`` names it.
APPROVAL_SEAT_NEEDED_LATER = "approval_seat_needed_later"
#: The signature would leave its own level impossible to clear, and the level's
#: escalation needs the same person (:func:`refuse_before_escalation`,
#: decisions §922). ``params.level`` names the level.
APPROVAL_WAIT_FOR_ESCALATION = "approval_wait_for_escalation"
APPROVAL_NOT_NAMED_APPROVER = "approval_not_named_approver"
#: Not a refusal of its own: the ``params.chain_conflict`` an
#: ``approval_segregation`` refusal carries when the refused actor holds a seat
#: on a level segregation has stranded with no escalation able to fill it
#: (``all`` mode, decisions §606; ``any`` mode short of ``required``, §612),
#: and the code the ``approval_chain_conflict`` exception names.
APPROVAL_CHAIN_SEGREGATION_CONFLICT = "approval_chain_segregation_conflict"
#: ``approval_segregation``'s English ``message``: the same sentence as the web
#: (``refusal.approvalSegregation``) and mobile (``codedRefusalApprovalSegregation``)
#: English copy, addressed to the refused approver.
APPROVAL_SEGREGATION_MESSAGE = (
    "You created or changed this invoice, so someone else must approve it."
)

# ------------------------------------------------------------------
# Segregation of duties
# ------------------------------------------------------------------


class UnreadableApprovalStep(ValueError):
    """The stored approval step, or the chain started from it, holds a value no
    approval can be decided on. ``level`` counts from 1 as the workflow editor
    does, ``None`` for the step itself. The doors answer it as the coded 409
    ``workflow_approval_invalid`` (``review._unreadable_step_refusal``,
    decisions §885)."""

    def __init__(self, field: str, level: int | None = None) -> None:
        where = "approval step" if level is None else f"approval chain level {level}"
        super().__init__(f"{where} has an unreadable {field}")
        self.field = field
        self.level = level


def specific_approver_ids(config: Mapping) -> list[str]:
    """Who a ``specific`` approval step names. ``[]`` or a missing key names
    nobody (anyone who may approve can), unless the older single
    ``approver_id`` does, which also answers for an empty value of another
    kind. Anything else that is not a list raises
    :class:`UnreadableApprovalStep`: read as empty, it would open the step to
    everyone (decisions §885)."""
    ids = config.get("approver_ids", [])
    legacy = config.get("approver_id")
    if isinstance(ids, list | tuple):
        return [str(x) for x in ids] or ([str(legacy)] if legacy else [])
    if legacy and not ids:
        return [str(legacy)]
    raise UnreadableApprovalStep("approver_ids")


#: What decides who an approval step asks for (``ApprovalStepConfig``).
_STRATEGIES = ("manual", "specific", "auto", "chain")


def refuse_unreadable_step(config: Mapping) -> None:
    """Raise :class:`UnreadableApprovalStep` when an approval step does not say
    who decides: a config that is no object, two steps under different type
    names (``workflow_step_types.step_config`` marks both), a strategy that is
    none of the four, or a chain stored as something that is no list. Read as
    "manual", or as no chain, each would open the step to every approver
    (decisions §885). A missing key keeps its default, as at the doors that
    store steps, and an empty chain is a chain with no levels."""
    marked = unreadable_field(config)
    if marked is not None:
        raise UnreadableApprovalStep(marked)
    strategy = config.get("approver_strategy", "manual")
    if strategy not in _STRATEGIES:
        raise UnreadableApprovalStep("approver_strategy")
    if strategy == "chain" and not isinstance(config.get("approval_chain", []), list | tuple):
        raise UnreadableApprovalStep("approval_chain")


def implicated_actors(invoice: Invoice) -> set[str]:
    """Every control-plane user id segregation of duties refuses on this payable.

    ``Invoice.uploaded_by_id`` ∪ ``Invoice.segregation_actor_ids``, stringified —
    the single definition of "who is implicated in this payable".
    :func:`violates_segregation` refuses exactly this set, and the inter-company
    mirror inherits exactly this set from its source
    (``services/intercompany.route_intercompany_invoice``), so the approval gate
    and the mirror can never disagree about who shaped a payable. A third input
    added here reaches both at once.

    Stringified because ``segregation_actor_ids`` is JSONB (strings once
    round-tripped through Postgres) while an in-memory row may still hold UUID
    objects; the answer must not depend on which it is looking at. Read with
    ``getattr`` for the reason :func:`violates_segregation` gives.
    """
    ids = {str(x) for x in (getattr(invoice, "segregation_actor_ids", None) or [])}
    if invoice.uploaded_by_id is not None:
        ids.add(str(invoice.uploaded_by_id))
    return ids


def add_implicated_actor(invoice: Invoice, actor_id: uuid.UUID) -> None:
    """Add ``actor_id`` to ``invoice.segregation_actor_ids`` after construction.

    The callers are the acts that make someone a preparer of a payable's
    figures once it exists: an entry-only caller changing an invoice they did
    not upload (``api/invoice_entry.stamp_entry_editor``), a recall of its
    approval (``services/review.recall_approval``, decisions §374), an admin
    replacing its unreadable steps (``services/approval_steps_repair``, §945),
    and anyone
    keying a failed read while it is a draft, whatever their role
    (``workflow_engine.record_hand_keying``, §697). A no-op when
    :func:`implicated_actors` already names them.
    """
    if str(actor_id) in implicated_actors(invoice):
        return
    current = [str(x) for x in (invoice.segregation_actor_ids or [])]
    # A new list, not an in-place append: the JSONB column does not track
    # mutation, so an append would never be flushed.
    invoice.segregation_actor_ids = [*current, str(actor_id)]


class _WithImplicatedActors:
    """An invoice read through a segregation set of its own (see
    :func:`with_implicated_actors`). Every other read goes to the invoice."""

    def __init__(self, invoice: Invoice) -> None:
        object.__setattr__(self, "_invoice", invoice)
        self.segregation_actor_ids = invoice.segregation_actor_ids

    def __getattr__(self, name: str):
        return getattr(self._invoice, name)


def with_implicated_actors(invoice: Invoice, actor_ids: Collection[uuid.UUID]) -> Invoice:
    """``invoice`` as judged once :func:`add_implicated_actor` has added
    ``actor_ids``, without writing it: a view whose segregation set is its own,
    or the invoice itself when :func:`implicated_actors` already names them all.

    For a reader that must judge what a door will judge after stamping: the
    review verdict on an invoice with no workflow instance yet, whose approval
    first stamps the audit trail's hand keyers
    (``workflow_engine.ensure_workflow_instance``, decisions §891, §955). The
    invoice's own row is never dirtied, so no flush can carry the set."""
    if {str(a) for a in actor_ids} <= implicated_actors(invoice):
        return invoice
    view = _WithImplicatedActors(invoice)
    for actor_id in actor_ids:
        add_implicated_actor(view, actor_id)  # type: ignore[arg-type]
    return view  # type: ignore[return-value]


def violates_segregation(
    invoice: Invoice,
    actor_id: uuid.UUID,
    approval_config: dict,
) -> bool:
    """Return True if approving as ``actor_id`` would breach segregation of duties.

    SoD is the classic AP invariant and a SOC 2 baseline — default-on. Orgs
    that need to disable it (e.g. single-operator accounts) must set
    ``require_segregation: false`` explicitly on the approval step config.

    The rule is **approver ∉ the set of actors implicated in this payable**, not
    "approver ≠ one column". Two inputs make up that set:

    * ``Invoice.uploaded_by_id`` — the one actor who caused this row to exist.
    * ``Invoice.segregation_actor_ids`` — every *other* control-plane user whose
      act shaped the payable's terms. Two creation paths have such people to
      name. A recurring template has two roles: the employee who authored the
      standing instruction, and anyone who later made a **material** edit to it
      (vendor, amount, currency, GL coding, schedule —
      ``recurring_invoice.MATERIAL_EDIT_FIELDS``);
      ``recurring_invoices.implicated_actor_ids`` computes it and
      ``generate_one`` stamps it. And an inter-company mirror copies its terms
      verbatim from the source payable, so it inherits the source's whole
      implicated set (:func:`implicated_actors`) —
      ``intercompany.route_intercompany_invoice`` stamps it. Every other
      creation path has no second actor to name. After creation, an
      entry-only caller (an AP clerk) who changes an invoice they did not
      upload is added by ``api/invoice_entry.stamp_entry_editor``, and anyone
      who keys a failed read while it is a draft by
      ``workflow_engine.record_hand_keying`` (§697).

    A single column could only ever hold one of those. Stamping the editor
    *instead* of the author would have moved the exemption rather than closed
    it — which is why the set, and every path feeding it, changed together.

    Returns False (no breach) when:

    * ``require_segregation`` is explicitly ``False`` in the approval config;
    * the actor is neither the uploader nor in the implicated set — including
      the case where ``uploaded_by_id`` is NULL **and** the set is empty, which
      means the invoice has **no employee creator at all**.

    That last branch reads fail-open, and is only sound because of an invariant
    enforced elsewhere: every path under ``app/`` that constructs an ``Invoice``
    on behalf of a signed-in employee stamps ``uploaded_by_id`` with that user
    (manual create, file upload, CSV import, the inter-company mirror). The
    paths that leave it NULL have no control-plane user to record at all —
    email intake and inbound PEPPOL (system ingestion), and supplier-portal
    submit / PO flip (the actor is a tenant-scoped ``VendorUser``, who holds no
    employee JWT and can never reach an approval endpoint). So NULL provably
    means "not created by anyone who could approve it", and self-approval is
    impossible by construction rather than by this check. None of those three
    writes ``segregation_actor_ids`` either, so widening the rule to a set left
    their reading untouched.

    The recurring sweep used to be on that list and no longer is, because it
    never belonged there: nobody *ran* it, but an employee *authored* the
    template, and that is the person segregation has to exclude. Migration 0096
    added ``recurring_invoice_templates.created_by_user_id`` and
    ``recurring_invoices.generate_one`` falls back to it, so a sweep-generated
    invoice now names its author. Templates predating that column still
    generate NULL — deliberately not backfilled, since there is no honest
    author to recover — but a *material editor* of such a template still lands
    in the implicated set, so the legacy residue is an un-named author, not an
    un-named editor.

    Failing CLOSED on NULL instead was considered and rejected: it would make
    every email-intake, PEPPOL and portal-submitted invoice permanently
    unapprovable — an outage across three ingestion channels, not a
    control. The real defect was that the invariant was assumed rather than
    enforced (``services/csv_import`` quietly violated it and let an importer
    approve what they had just imported), so the fix is the enforcement:
    ``tests/test_invoice_uploader_stamping.py`` fails if a new ``Invoice(...)``
    site neither stamps the column nor is declared to have no employee actor.
    See ``docs/decisions.md``.

    ``segregation_actor_ids`` is read with ``getattr``, because the subject is
    not always an ``Invoice``: expense reports, requisitions and expense
    pre-approvals reuse this rule with a ``SimpleNamespace`` attribute shim, so
    the rule and the opt-out stay shared; each answers with its own code
    (``expense_report_approval_segregation``,
    ``requisition_approval_segregation``, ``expense_preapproval_segregation``),
    since ``approval_segregation``'s sentence names an invoice. Each shim passes
    the attribute explicitly. The requisition shim
    passes the draft's material editors
    (``purchase_requisitions.material_editor_ids``, migration 0102 —
    ``PATCH`` lets another user rewrite a draft's lines, vendor, currency and
    budget, then approve what they wrote). The expense-report shim passes the
    recorded creators of the report's lines other than its owner
    (``expense_controls.report_line_creators``, migration 0134 — empty once
    the attach gate holds, read anyway). The pre-approval shim passes
    ``None``: that table records no editor, so there is no second actor to
    name. The ``getattr`` default is what keeps a *future*
    subject that forgets from raising ``AttributeError`` on the approval path,
    where the cost of a 500 is an outage on the control rather than a bypass of
    it.

    The pure predicate is shared by ``check_segregation`` (which raises) and by
    the amount-floor auto-approve path (which degrades to human review rather
    than 403 a legitimate submission) so both honour one definition of the rule.
    """
    if approval_config.get("require_segregation", True) is False:
        return False
    # Not redundant: a ``None`` actor is nobody, and nobody is implicated in
    # anything — it must never read as a breach against a NULL uploader.
    if actor_id is None:
        return False
    return str(actor_id) in implicated_actors(invoice)


def check_segregation(
    invoice: Invoice,
    actor_id: uuid.UUID,
    approval_config: dict,
) -> None:
    """Raise 403 if the approver is implicated in the invoice they are approving.

    The raising half of :func:`violates_segregation`, for an invoice: its 403
    is ``approval_segregation``, whose sentence names an invoice. The other
    "decider ≠ requester" surfaces (expense reports, requisitions, expense
    pre-approvals) call :func:`violates_segregation` and refuse with their own
    code.
    """
    if violates_segregation(invoice, actor_id, approval_config):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=coded_refusal(
                APPROVAL_SEGREGATION,
                # The English fallback for a client predating the code, worded
                # as the web and mobile copy are: to the refused actor, the
                # only reader of the refusal (decisions §673). Clients key on
                # the code, never on this sentence.
                APPROVAL_SEGREGATION_MESSAGE,
            ),
        )


async def is_sole_active_user(actor_id: uuid.UUID, organization_id) -> bool:
    """Whether ``actor_id`` is the only active member of workspace
    ``organization_id`` (the one the refused approval is in).

    Read only once a segregation refusal has already fired, to add
    ``params.sole_user`` to it: in a one-person workspace that refusal has no
    one to hand the invoice to, so the client appends the way out (invite a
    second approver, or turn segregation off in the approval step) instead of
    a dead end (decisions §672). One control-plane query. Fails to ``False``
    on any lookup error, so the refusal itself is never lost to the hint.

    Members are counted by MEMBERSHIP in that workspace (#614 Phase 2,
    decisions §698): an active membership of an active account. ``False``
    when ``actor_id`` is not one of them.

    A caller refusing many invoices for one actor (a queue page's verdicts,
    bulk approve) goes through one :class:`SoleUserLookup` instead, so the
    page pays for this at most once."""
    from app.database import control_session_factory
    from app.models.membership import Membership
    from app.models.user import User

    try:
        async with control_session_factory() as ctrl_db:
            members, actor_is_member = (
                await ctrl_db.execute(
                    select(func.count(), func.count().filter(Membership.user_id == actor_id))
                    .select_from(Membership)
                    .join(User, User.id == Membership.user_id)
                    .where(
                        Membership.organization_id == organization_id,
                        Membership.is_active.is_(True),
                        User.is_active.is_(True),
                    )
                )
            ).one()
    except Exception:  # noqa: BLE001 — a hint must never replace the refusal
        logger.warning("sole-user lookup failed; refusal sent without the hint", exc_info=True)
        return False
    return members == 1 and actor_is_member == 1


class SoleUserLookup:
    """:func:`is_sole_active_user` for one actor, looked up at most once and
    only when first asked — so a page of N refusals costs one query, and a
    page with none costs nothing. Resolved per request and handed down, like
    :func:`receipt_recorders_by_invoice`."""

    def __init__(self, actor_id: uuid.UUID, organization_id) -> None:
        self.actor_id = actor_id
        self.organization_id = organization_id
        self._answer: bool | None = None

    async def __call__(self) -> bool:
        if self._answer is None:
            self._answer = await is_sole_active_user(self.actor_id, self.organization_id)
        return self._answer


# ------------------------------------------------------------------
# Receiving ≠ approving
# ------------------------------------------------------------------


def _linked_po_ids(invoice: object) -> set[uuid.UUID]:
    """The PO ids the invoice is linked to by id: the stored match's ``po_id``
    (a single match) and every PO a multi-PO split linked
    (``Invoice.split_po_ids``). The split's set is read from its own column,
    never from ``po_match``: a warning refresh rewrites ``po_match`` and the
    split's combined ``po_number`` resolves to no PO, so a set read from the
    snapshot vanished on the next edit (decisions §433). Malformed ids are
    ignored: the ``po_number`` lookup in :func:`_invoice_po_ids` still covers
    the invoice's own reference."""
    po_match = getattr(invoice, "po_match", None)
    split = getattr(invoice, "split_po_ids", None)
    raw = [
        po_match.get("po_id") if isinstance(po_match, dict) else None,
        *(split if isinstance(split, list) else []),
    ]
    ids: set[uuid.UUID] = set()
    for value in raw:
        if not value:
            continue
        try:
            ids.add(uuid.UUID(str(value)))
        except ValueError:
            continue
    return ids


async def receipt_recorders_by_invoice(
    db: AsyncSession, invoices: Sequence[Invoice]
) -> dict[uuid.UUID, frozenset[str]]:
    """Who hand-recorded a live goods receipt each invoice is billed against:
    the recorders of :func:`recorded_receipts_by_invoice`."""
    return {
        invoice_id: frozenset(by_recorder)
        for invoice_id, by_recorder in (await recorded_receipts_by_invoice(db, invoices)).items()
    }


async def recorded_receipts_by_invoice(
    db: AsyncSession, invoices: Sequence[Invoice]
) -> dict[uuid.UUID, dict[str, frozenset[uuid.UUID]]]:
    """Who hand-recorded a live goods receipt each invoice is billed against,
    and which receipts: ``{invoice id: {recorder: receipt ids}}``. The receipt
    ids are what ``segregation_holds`` lists for a refused removal
    (decisions §843); the recorders are :func:`receipt_recorders_by_invoice`.

    Receiving and approving are different duties: whoever counted the delivery
    in must not also sign off the invoice billed against it (decisions §267).
    This is the set of people that rule refuses, per invoice, stringified like
    :func:`implicated_actors`:

    * **The invoice's POs** — every PO its ``po_number`` names, under the
      matcher's own lookup (same entity, strictly; same vendor when the invoice
      has one), plus the stored match's ``po_id`` and every PO a multi-PO
      split linked (``Invoice.split_po_ids``: the split's combined
      ``po_number`` resolves to nothing, and a warning refresh rewrites
      ``po_match``, so the split's set lives in its own column, §433).
      Every same-numbered candidate counts, not only the newest the matcher
      reads: refusing a receiver of a sibling PO is the safe error.
    * **Live, hand-entered receipts on them** — ``source = manual``, a status
      outside ``po_matching.CANCELLED_GR_STATUSES``, booked in the invoice's
      own entity (the matcher's strict scope). A cancelled receipt counts
      nothing towards the 3-way leg, so its recorder vouched for nothing. A
      receipt with no ``source`` predates receipt entry and no app user typed
      it; a manual one with no recorder names nobody to refuse.

    Two queries for any number of invoices, so bulk approve resolves the whole
    batch up front rather than once per row.

    Deliberately NOT part of :func:`implicated_actors`. That set is who shaped
    the payable's *terms*, and it is also what ``invoice_warnings
    .receipts_clear_hold`` asks a receipt's recorder not to be in — folded in,
    every hand-entered receipt would implicate its own recorder and no receipt
    could ever lift a hold. Nor does a receiver shape what an inter-company
    mirror copies, or become barred from clearing an exception: a receiver
    who is not implicated may already lift a ``po_mismatch`` through the
    auto-close (§262), and a refusal the machine would not honour is not a
    control.

    The same set serves the reverse order (decisions §389): a receipt recorded
    by anyone in :func:`approver_ids` does not lift the invoice's hold
    (:func:`receiving_conflict_on`), so the two orders read one receipt set.
    """
    if not invoices:
        return {}
    from app.models.procurement import GR_SOURCE_MANUAL, GoodsReceipt
    from app.services.po_matching import CANCELLED_GR_STATUSES

    po_ids = await _invoice_po_ids(db, invoices)
    every_po = set().union(*po_ids.values())
    result: dict[uuid.UUID, dict[str, frozenset[uuid.UUID]]] = {inv.id: {} for inv in invoices}
    if not every_po:
        return result
    receipts = (
        await db.execute(
            select(
                GoodsReceipt.id,
                GoodsReceipt.po_id,
                GoodsReceipt.entity_id,
                GoodsReceipt.recorded_by_user_id,
            ).where(
                GoodsReceipt.po_id.in_(every_po),
                GoodsReceipt.source == GR_SOURCE_MANUAL,
                GoodsReceipt.recorded_by_user_id.is_not(None),
                func.lower(func.coalesce(GoodsReceipt.status, "")).notin_(CANCELLED_GR_STATUSES),
            )
        )
    ).all()
    for inv in invoices:
        entity_id = getattr(inv, "entity_id", None)
        by_recorder: dict[str, set[uuid.UUID]] = {}
        for gr_id, po_id, gr_entity, recorder in receipts:
            if po_id in po_ids[inv.id] and (entity_id is None or gr_entity == entity_id):
                by_recorder.setdefault(str(recorder), set()).add(gr_id)
        result[inv.id] = {who: frozenset(ids) for who, ids in by_recorder.items()}
    return result


async def _invoice_po_ids(
    db: AsyncSession, invoices: Sequence[Invoice]
) -> dict[uuid.UUID, set[uuid.UUID]]:
    """Every PO each invoice names, for the approval door's evidence sets
    (:func:`receipt_recorders_by_invoice`, :func:`inspection_recorders_by_invoice`):
    the POs its ``po_number`` names under the matcher's own lookup (same
    entity, strictly; same vendor when the invoice has one) plus every PO it
    is linked to by id (:func:`_linked_po_ids`). One query for the batch."""
    from app.models.procurement import PurchaseOrder

    po_ids: dict[uuid.UUID, set[uuid.UUID]] = {inv.id: _linked_po_ids(inv) for inv in invoices}
    # ``getattr`` throughout: a subject need not be a mapped ``Invoice`` (see
    # :func:`violates_segregation`), and one with no PO has nothing to read.
    numbers = {n for inv in invoices if (n := getattr(inv, "po_number", None))}
    if numbers:
        rows = (
            await db.execute(
                select(
                    PurchaseOrder.id,
                    PurchaseOrder.po_number,
                    PurchaseOrder.entity_id,
                    PurchaseOrder.vendor_id,
                ).where(PurchaseOrder.po_number.in_(numbers))
            )
        ).all()
        # Grouped by number, so a placeholder reference many invoices share
        # ("N/A") costs its own rows per invoice, not every row in the batch.
        by_number: dict[str, list] = {}
        for row in rows:
            by_number.setdefault(row[1], []).append(row)
        for inv in invoices:
            entity_id = getattr(inv, "entity_id", None)
            vendor_id = getattr(inv, "vendor_id", None)
            candidates = by_number.get(getattr(inv, "po_number", None), ())
            for po_id, _, po_entity, po_vendor in candidates:
                if entity_id is not None and po_entity != entity_id:
                    continue
                if vendor_id is not None and po_vendor != vendor_id:
                    continue
                po_ids[inv.id].add(po_id)
    return po_ids


async def receipt_recorders(db: AsyncSession, invoice: Invoice) -> frozenset[str]:
    """:func:`receipt_recorders_by_invoice` for one invoice."""
    return (await receipt_recorders_by_invoice(db, [invoice]))[invoice.id]


async def inspection_recorders_by_invoice(
    db: AsyncSession, invoices: Sequence[Invoice]
) -> dict[uuid.UUID, frozenset[str]]:
    """Who hand-recorded a quality inspection on the goods each invoice is
    billed against: the recorders of :func:`recorded_inspections_by_invoice`."""
    return {
        invoice_id: frozenset(by_recorder)
        for invoice_id, by_recorder in (await recorded_inspections_by_invoice(db, invoices)).items()
    }


async def recorded_inspections_by_invoice(
    db: AsyncSession, invoices: Sequence[Invoice]
) -> dict[uuid.UUID, dict[str, frozenset[uuid.UUID]]]:
    """Who hand-recorded a quality inspection on the goods each invoice is
    billed against — the fourth leg's counterpart of
    :func:`receipt_recorders_by_invoice` (decisions §404).

    Inspecting and approving are different duties, as receiving and approving
    are (§267): a ``pass`` lifts the invoice's ``quality_hold``, so whoever
    typed it in must not also sign the invoice off. §401 refuses the order
    approval-then-inspection (``invoice_warnings._inspection_clears_hold``);
    this set is what the approval door refuses in the other order.

    * **The invoice's POs** — exactly :func:`receipt_recorders_by_invoice`'s
      (:func:`_invoice_po_ids`), so the two sets name the same goods.
    * **Inspections the matcher could read for them** — a PO-level row
      (``po_id`` one of those POs, no ``gr_id``) or a receipt's own row
      (``gr_id`` a live receipt on one of them, whatever its source). One on a
      cancelled receipt is never read by the 4-way leg and vouches for nothing,
      as a cancelled receipt's recorder vouches for nothing.
    * **Hand-entered, with a named recorder** — ``source = manual``. A QMS
      verdict was typed by nobody in this app; a row predating the column
      names nobody to refuse.
    * **In the invoice's own entity** (the matcher's strict scope), every
      verdict alike: the rule is about the duty, not its outcome — a receipt's
      recorder is refused whatever quantity they counted.

    Three queries for any number of invoices, so bulk approve resolves the
    batch up front. Kept out of :func:`implicated_actors` for the reason the
    receipt set is. Returned as ``{invoice id: {recorder: inspection ids}}``,
    the ids being what ``segregation_holds`` lists for a refused removal
    (decisions §843).
    """
    if not invoices:
        return {}
    from sqlalchemy import and_, or_

    from app.models.procurement import GoodsReceipt
    from app.models.quality_inspection import INSPECTION_SOURCE_MANUAL, QualityInspection
    from app.services.po_matching import CANCELLED_GR_STATUSES

    po_ids = await _invoice_po_ids(db, invoices)
    every_po = set().union(*po_ids.values())
    result: dict[uuid.UUID, dict[str, frozenset[uuid.UUID]]] = {inv.id: {} for inv in invoices}
    if not every_po:
        return result
    receipt_po: dict[uuid.UUID, uuid.UUID] = dict(
        (
            await db.execute(
                select(GoodsReceipt.id, GoodsReceipt.po_id).where(
                    GoodsReceipt.po_id.in_(every_po),
                    func.lower(func.coalesce(GoodsReceipt.status, "")).notin_(
                        CANCELLED_GR_STATUSES
                    ),
                )
            )
        ).all()
    )
    on_goods = and_(QualityInspection.po_id.in_(every_po), QualityInspection.gr_id.is_(None))
    if receipt_po:
        on_goods = or_(on_goods, QualityInspection.gr_id.in_(set(receipt_po)))
    rows = (
        await db.execute(
            select(
                QualityInspection.id,
                QualityInspection.po_id,
                QualityInspection.gr_id,
                QualityInspection.entity_id,
                QualityInspection.recorded_by_user_id,
            ).where(
                on_goods,
                QualityInspection.source == INSPECTION_SOURCE_MANUAL,
                QualityInspection.recorded_by_user_id.is_not(None),
            )
        )
    ).all()
    for inv in invoices:
        entity_id = getattr(inv, "entity_id", None)
        by_recorder: dict[str, set[uuid.UUID]] = {}
        for qi_id, qi_po, qi_gr, qi_entity, recorder in rows:
            if (receipt_po.get(qi_gr) if qi_gr is not None else qi_po) in po_ids[inv.id] and (
                entity_id is None or qi_entity == entity_id
            ):
                by_recorder.setdefault(str(recorder), set()).add(qi_id)
        result[inv.id] = {who: frozenset(ids) for who, ids in by_recorder.items()}
    return result


async def inspection_recorders(db: AsyncSession, invoice: Invoice) -> frozenset[str]:
    """:func:`inspection_recorders_by_invoice` for one invoice."""
    return (await inspection_recorders_by_invoice(db, [invoice]))[invoice.id]


def violates_inspection_segregation(
    actor_id: uuid.UUID | None,
    inspection_recorders: Collection[str],
    approval_config: dict,
) -> bool:
    """True if ``actor_id`` hand-recorded an inspection of the goods the
    invoice is billed against and the approval step enforces segregation — the
    one ``require_segregation`` opt-out every segregation check honours."""
    if approval_config.get("require_segregation", True) is False:
        return False
    if actor_id is None:
        return False
    return str(actor_id) in {str(x) for x in inspection_recorders}


def check_inspection_segregation(
    actor_id: uuid.UUID,
    inspection_recorders: Collection[str],
    approval_config: dict,
) -> None:
    """Raise 403 ``approval_segregation_inspector`` if the approver recorded a
    quality inspection of the goods this invoice is billed against. Its own
    code, for the reason :func:`check_receiving_segregation` has one: the
    refusal names the duty that collides."""
    if violates_inspection_segregation(actor_id, inspection_recorders, approval_config):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=coded_refusal(
                APPROVAL_SEGREGATION_INSPECTOR,
                "Segregation of duties: a user who recorded a quality inspection "
                "of the goods this invoice is billed against cannot also approve it.",
            ),
        )


def violates_receiving_segregation(
    actor_id: uuid.UUID | None,
    receipt_recorders: Collection[str],
    approval_config: dict,
) -> bool:
    """True if ``actor_id`` recorded a receipt the invoice is billed against
    and the approval step enforces segregation — the same
    ``require_segregation`` opt-out :func:`violates_segregation` honours, so an
    org runs one segregation policy, not two."""
    if approval_config.get("require_segregation", True) is False:
        return False
    if actor_id is None:
        return False
    return bool(receiving_conflicts(receipt_recorders, {str(actor_id)}))


def receiving_conflicts(
    receipt_recorders: Collection[str], approvers: Collection[str]
) -> frozenset[str]:
    """The people who both recorded a receipt the invoice is billed against and
    approved it — the ONE statement of the receiving rule (decisions §267,
    §389), read in both orders:

    * **receipt first, approval second** — the approval door passes the
      would-be approver as ``approvers`` (:func:`violates_receiving_segregation`)
      and refuses with ``approval_segregation_receiver``;
    * **approval first, receipt second** — the PO-match auto-close passes the
      invoice's recorded approvers (:func:`approver_ids`) and, while anyone is
      in both sets, the receipt does not lift the invoice's payment hold
      (:func:`receiving_conflict_on`, ``invoice_warnings.receipts_clear_hold``).

    Both sides are stringified ids; ``receipt_recorders`` is always
    :func:`receipt_recorders_by_invoice`'s set, so the two orders cannot
    disagree about which receipts count."""
    return frozenset(str(x) for x in receipt_recorders) & frozenset(str(x) for x in approvers)


def stamp_approver(invoice: Invoice, actor_id: uuid.UUID | None) -> None:
    """Record on ``invoice`` who gave the approval being written now, beside
    ``approved_by`` / ``approval_date``. Every site that finally approves calls
    it: ``review.approve_invoice`` (the person), ``/complete``'s amount floor
    (its caller, the effective approver — §267), and extraction's auto-approve
    (the reader who asked for the read). ``None`` and the nil-UUID system actor
    that email intake and inbound PEPPOL dispatch under name nobody, so they
    stamp NULL rather than a sentinel a later comparison could match."""
    # Coerced: a queued job's payload can carry the id as a string.
    person = uuid.UUID(str(actor_id)) if actor_id is not None else None
    invoice.approved_by_user_id = None if person == uuid.UUID(int=0) else person


def record_final_approval(
    invoice: Invoice, *, approved_by: str | None, actor_id: uuid.UUID | None
) -> None:
    """Write the approval-of-record fields on ``invoice``: the date, the display
    name, and who gave it by id (:func:`stamp_approver`). The ONE writer of
    ``Invoice.approval_date`` / ``approved_by`` under ``app/``, so no approval
    site can set the display fields and forget the id the receiving rule's
    reverse order reads (decisions §389); ``tests/test_approval_receiver_
    segregation.py`` fails on a write anywhere else."""
    from app.utils.dates import utc_today

    invoice.approval_date = utc_today()
    invoice.approved_by = approved_by
    stamp_approver(invoice, actor_id)


def approver_ids(invoice: Invoice, instance: WorkflowInstance | None) -> frozenset[str]:
    """Everyone who has approved ``invoice``, by id, stringified.

    * ``Invoice.approved_by_user_id`` — the approval of record
      (:func:`stamp_approver`). NULL on an invoice approved before migration
      0129 whose approval audit row names nobody, and on a system approval.
    * Every approval recorded on its multi-level chain
      (``state_data.approval_levels.levels[].approvals[].user_id``), including a level
      signed while later levels are still open: a level approver is in the
      approval chain of the invoice, and the chain records them by id. A
      delegate's signature on an ``all`` level also names the delegator whose
      seat it filled (``on_behalf_of``, decisions §858), who counts here too.

    Both are reset only where an approval stops being in force — a reject or a
    recall clears the chain, and the next approval overwrites the column — so
    nothing here is read from the audit log, which under
    ``FEOH_AUDIT_MODE=lambda`` is not local when a refresh runs."""
    ids: set[str] = set()
    stamped = getattr(invoice, "approved_by_user_id", None)
    if stamped is not None:
        ids.add(str(stamped))
    chain = chain_state_of(getattr(instance, "state_data", None)) if instance else {}
    levels = chain.get("levels") if isinstance(chain, dict) else None
    for level in levels if isinstance(levels, list) else ():
        if not isinstance(level, dict):
            continue
        approvals = level.get("approvals")
        for approval in approvals if isinstance(approvals, list) else ():
            if isinstance(approval, dict) and approval.get("user_id"):
                ids.add(str(approval["user_id"]))
            # A delegate's signature fills the delegator's seat, on either level mode
            # (decisions §858): the delegator's authority approved too.
            if isinstance(approval, dict) and approval.get("on_behalf_of"):
                ids.add(str(approval["on_behalf_of"]))
    return frozenset(ids)


async def receiving_conflict_on(
    db: AsyncSession,
    invoice: Invoice,
    approval_config: dict,
    *,
    instance: WorkflowInstance | None = None,
) -> frozenset[str]:
    """Who both approved ``invoice`` and hand-recorded a live goods receipt it is
    billed against — :func:`receiving_conflicts` over the invoice's recorded
    approvers and :func:`receipt_recorders`. Empty when the approval step opted
    out of segregation (the opt-out §267 honours at approval, so an org still
    runs one policy) or when nobody has approved it. ``instance`` is the
    invoice's workflow instance when the caller already holds it; ``None``
    looks it up."""
    approvers = await approvers_in_force(db, invoice, approval_config, instance=instance)
    if not approvers:
        return frozenset()
    return receiving_conflicts(await receipt_recorders(db, invoice), approvers)


async def approvers_in_force(
    db: AsyncSession,
    invoice: Invoice,
    approval_config: dict,
    *,
    instance: WorkflowInstance | None = None,
) -> frozenset[str]:
    """:func:`approver_ids` as the reverse-order rules read it: empty when the
    approval step opted out of segregation (``require_segregation: false``,
    the opt-out §267 honours at approval). Shared by the receipt rule
    (:func:`receiving_conflict_on`, decisions §389) and the inspection rule
    (``invoice_warnings._inspection_clears_hold``, decisions §401), so the two
    kinds of evidence an approver can type in afterwards are measured against
    one set of approvers. ``instance`` is the invoice's workflow instance when
    the caller already holds it; ``None`` looks it up."""
    if approval_config.get("require_segregation", True) is False:
        return frozenset()
    if instance is None:
        instance = (
            await db.execute(
                select(WorkflowInstance).where(WorkflowInstance.invoice_id == invoice.id)
            )
        ).scalar_one_or_none()
    return approver_ids(invoice, instance)


def check_receiving_segregation(
    actor_id: uuid.UUID,
    receipt_recorders: Collection[str],
    approval_config: dict,
) -> None:
    """Raise 403 ``approval_segregation_receiver`` if the approver recorded a
    goods receipt this invoice is billed against. Its own code, not
    ``approval_segregation``: that sentence says the approver helped *create*
    the invoice, which a receiver did not, and a refusal has to name the duty
    that collides or the reader cannot tell who should approve instead."""
    if violates_receiving_segregation(actor_id, receipt_recorders, approval_config):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=coded_refusal(
                APPROVAL_SEGREGATION_RECEIVER,
                "Segregation of duties: a user who recorded a goods receipt this "
                "invoice is billed against cannot also approve it.",
            ),
        )


# ------------------------------------------------------------------
# Delegation / out-of-office
# ------------------------------------------------------------------


async def resolve_assignee(
    user_id: uuid.UUID,
    control_db: AsyncSession,
    organization_id: uuid.UUID,
) -> tuple[uuid.UUID, uuid.UUID | None]:
    """Check if the target user is OOO and resolve to their delegate IN
    ``organization_id`` (the workspace the assignment is in: a delegate who is
    not an active member there, or cannot approve there, is not followed).

    Returns (effective_assignee_id, original_id_or_none). If no delegation is in
    force — or the stored delegate fails ``delegation.is_eligible_delegate``
    today (deactivated, moved org, lost ``invoice.approve``, or saved before
    that was checked) — returns (user_id, None): the original keeps it rather
    than it being stranded with someone who can never act (decisions §511).
    """
    from app.services.delegation import eligible_delegate_of

    delegate = await eligible_delegate_of(user_id, control_db, organization_id)
    if delegate is None:
        return user_id, None
    return delegate.id, user_id


# ------------------------------------------------------------------
# Multi-level chain helpers
# ------------------------------------------------------------------


def _evaluate_routing_rule(rule: dict, attrs: dict) -> bool:
    """Evaluate a single RoutingRule against an attrs dict (extracted from
    the invoice). Unknown fields and unknown operators short-circuit to
    True so a stale UI config cannot harden into a 403 / approval block."""
    field = rule.get("field")
    op = rule.get("operator")
    value = rule.get("value")
    actual = attrs.get(field) if field else None

    if op == "eq":
        return actual == value
    if op == "ne":
        return actual != value
    if op == "in":
        return actual in (value or []) if isinstance(value, list) else False
    if op == "not_in":
        return actual not in (value or []) if isinstance(value, list) else True
    if op == "starts_with":
        return bool(actual) and isinstance(value, str) and str(actual).startswith(value)
    # Unknown operator — fail open so the level still applies.
    return True


def _level_routing_matches(level: dict, attrs: dict) -> bool:
    """All routing_rules on a level AND-compose. An empty rules list always
    matches."""
    rules = level.get("routing_rules") or []
    return all(_evaluate_routing_rule(rule, attrs) for rule in rules)


def _to_decimal(value) -> Decimal | None:
    """Coerce a money-ish value (Decimal / int / numeric str / float) to Decimal
    for exact comparison. Returns None for None / unparseable. Floats go through
    str() so a config literal like 5000.0 lands as Decimal('5000.0'), not the
    binary-float artefact Decimal(float) would produce."""
    if value is None:
        return None
    if isinstance(value, Decimal):
        return value
    try:
        return Decimal(str(value))
    except (InvalidOperation, ValueError, TypeError):
        return None


# ------------------------------------------------------------------
# What a money threshold is measured against
# ------------------------------------------------------------------


@dataclass(frozen=True)
class GateAmount:
    """An amount as a money GATE must see it — in the currency the thresholds
    are denominated in, or an explicit declaration that it could not be.

    Every approval money control in this codebase (``max_invoice_amount``,
    ``require_cfo_above``, ``auto_approve_below``, and the approval chain's
    per-level ``min_amount`` / ``max_amount`` bands) is a **bare number** on a
    JSONB config with no currency of its own. It is denominated in the org's
    **reporting currency** — the same convention
    ``payments.cfo_approval_above`` follows (see
    ``services/payment_controls.cfo_approval_decision``) and
    ``settings.expense_approval.cfo_threshold`` follows. Comparing one against
    a raw ``Invoice.amount`` billed in another currency is not a comparison at
    all: a GBP 9,000 invoice reads as under a 10,000 gate it is USD 11,400
    above.

    ``expressible=False`` says the amount could NOT be put into that currency
    (no FX rate locked on the invoice row, or a lock that provably describes a
    different currency pair). Every consumer treats it as **fail closed** — the
    gate fires, the chain level applies, the auto-approve floor does not — never
    as a licence to compare bare numbers. It exists as a value rather than a
    convention because there are five of these comparisons and a convention is
    what the sixth one forgets.

    Build it with ``reporting_gate_amount``; a plain ``Decimal`` is still
    accepted everywhere and means "already in the gate currency", which is what
    a single-currency tenant and a pre-converted total (the expense-report
    path) both are.
    """

    amount: Decimal
    currency: str = ""
    expressible: bool = True


def _coerce_gate_amount(value) -> GateAmount:
    """Normalise a gate operand to ``GateAmount``.

    A bare number is taken at face value in the gate currency — the correct and
    unchanged reading for a single-currency tenant, and for a caller that has
    already converted. ``None`` / unparseable reads as 0, matching
    ``resolve_applicable_levels``'s long-standing behaviour."""
    if isinstance(value, GateAmount):
        return value
    return GateAmount(amount=_to_decimal(value) or Decimal(0))


def reporting_gate_amount(invoice, *, amount=None, org_settings: dict | None) -> GateAmount:
    """Express ``amount`` (default: ``invoice.amount``) in the org's reporting
    currency, at the rate already **locked on the invoice row**.

    ``amount`` is whatever figure the gate is really about — the bare invoice
    amount, the structuring aggregate (``structuring.vendor_recent_spend`` is
    scoped to the invoice's own currency, so the sum is single-currency and one
    rate prices all of it), or a reconciled PO total. It must be denominated in
    the INVOICE's currency; this converts it once.

    No FX call is made. The rate comes from
    ``invoice_warnings._refresh_reporting_amount``, which every write path runs
    through ``refresh_warnings``. Fetching a rate here instead would make the
    same invoice pass or fail a control depending on the minute it was
    evaluated, and would let a market move retroactively change a decision
    already recorded on the audit trail.

    Never raises: an invoice with no usable lock comes back
    ``expressible=False``, which every gate reads as fail-closed.
    """
    from app.services.currency_conversion import (
        reporting_amount_at_locked_rate,
        resolve_reporting_currency,
    )

    reporting_currency = resolve_reporting_currency(org_settings)
    raw = _to_decimal(getattr(invoice, "amount", None) if amount is None else amount) or Decimal(0)
    converted, unconverted = reporting_amount_at_locked_rate(
        amount=raw,
        currency=getattr(invoice, "currency", None),
        reporting_currency=reporting_currency,
        persisted_reporting_currency=getattr(invoice, "reporting_currency", None),
        persisted_reporting_source_currency=getattr(invoice, "reporting_source_currency", None),
        persisted_fx_rate=getattr(invoice, "reporting_fx_rate", None),
    )
    return GateAmount(amount=converted, currency=reporting_currency, expressible=not unconverted)


def finite_money_threshold(value) -> Decimal | None:
    """The usable Decimal a configured money threshold denotes, or ``None``.

    ``None`` means "there is no threshold here to compare against" — the value
    was unset, unparseable (a settings typo, a hand-edited / imported
    ``steps_config``), or non-finite. A caller that gates on the result must
    decide what "no usable threshold" means for ITS control and fail in the safe
    direction; this helper never raises and never guesses.

    `NaN` and `Infinity` are lumped in with unparseable deliberately: `NaN`
    raises on an ordering comparison (a 500 out of whatever gate touched it) and
    `Infinity` makes ``amount > threshold`` silently False — a control that
    quietly stops existing. Neither is a threshold anyone meant to configure.
    """
    threshold = _to_decimal(value)
    if threshold is None or not threshold.is_finite():
        return None
    return threshold


def _money_gate_applies(threshold_raw, amount, *, gate: str, consequence: str) -> bool:
    """Shared fail-CLOSED body behind ``cfo_gate_applies`` / ``max_amount_gate_applies``.

    - threshold explicitly unset (``None``) → ``False`` (no gate configured).
    - threshold present but unusable (see ``finite_money_threshold``) → ``True``.
      A configured-but-malformed money control must fire, never silently skip
      itself — the only safe direction. The malformed value is logged PII-free
      (it is a money threshold, not a secret) so an admin can fix it, and we
      never raise, so one bad settings write can't brick the approval queue with
      a 500.
    - amount not expressible in the gate's currency (see ``GateAmount``) →
      ``True``. There is no comparison to make, and the two ways of having no
      comparison — a broken threshold and an unpriceable amount — must fail the
      same direction. Comparing the raw figures instead is how a JPY 1,000,000
      invoice clears a 10,000 gate.
    - otherwise ``amount > threshold``.

    ``amount`` is a ``GateAmount`` or a bare number meaning "already in the gate
    currency". Comparison is exact-Decimal (money is never float).
    """
    if threshold_raw is None:
        return False
    threshold = finite_money_threshold(threshold_raw)
    if threshold is None:
        logger.error(
            "%s money threshold is unparseable (%r); %s (fail-closed)",
            gate,
            threshold_raw,
            consequence,
        )
        return True
    gate_amount = _coerce_gate_amount(amount)
    if not gate_amount.expressible:
        logger.warning(
            "%s money threshold cannot be compared — the amount is not expressible in %s "
            "(no locked FX rate for this row); %s (fail-closed)",
            gate,
            gate_amount.currency or "the reporting currency",
            consequence,
        )
        return True
    return gate_amount.amount > threshold


def cfo_gate_applies(threshold_raw, amount: Decimal) -> bool:
    """Does the CFO-approval money gate apply to an invoice/report of ``amount``?

    Returns ``True`` when the amount must carry CFO sign-off. The single
    fail-CLOSED decision shared by every CFO-threshold site (human approval, the
    expense-report approval gate, the auto-approve revoke check, and the
    exception-agent resolvers). See ``_money_gate_applies`` for the contract.
    """
    return _money_gate_applies(
        threshold_raw,
        amount,
        gate="auto-approval",
        consequence="requiring human (CFO) approval",
    )


def max_amount_gate_applies(threshold_raw, amount: Decimal) -> bool:
    """Does the hard ``max_invoice_amount`` cap reject an amount of ``amount``?

    The cap's sibling of ``cfo_gate_applies``, with the identical fail-CLOSED
    contract — and it exists because the two call sites that enforce this cap
    (``review._enforce_approval_thresholds`` and
    ``extraction.decide_auto_approve``) coerced the raw config value with a bare
    ``Decimal(str(...))``. A non-numeric ``max_invoice_amount`` — which
    ``POST /api/workflows/import`` accepts, since it takes ``steps_config`` as a
    free-form dict that no Pydantic ``Decimal`` field constrains — therefore
    raised ``InvalidOperation`` out of the gate: a 500 on EVERY approval for that
    workflow (the queue bricked), and invoices dropped to ``failed`` on the
    extraction path. A misconfigured control must refuse loudly, not crash.
    """
    return _money_gate_applies(
        threshold_raw,
        amount,
        gate="max-invoice-amount",
        consequence="refusing the approval",
    )


def resolve_applicable_levels(
    chain: list[dict],
    amount: GateAmount | Decimal | int | float | str,
    *,
    invoice_attrs: dict | None = None,
) -> list[dict]:
    """Filter chain levels to those that apply to this invoice.

    A level applies when:
    - min_amount is None OR amount >= min_amount
    - max_amount is None OR amount <= max_amount
    - every routing_rule evaluates True against `invoice_attrs`

    Amount comparison is exact-Decimal (invariant: money is never float). The
    invoice amount and the configured min/max thresholds are both coerced to
    Decimal, so a boundary invoice never mis-routes to the wrong approver tier
    on binary-float drift.

    The band bounds are bare numbers denominated in the org's **reporting
    currency**, like every other approval money threshold — so ``amount`` should
    be a ``GateAmount`` from ``reporting_gate_amount``. When it reports
    ``expressible=False`` the bands are **not applied at all** and every
    routing-rule-matching level is returned: fail closed for a chain means MORE
    approvers, since an empty result means no chain requirement. Filtering on
    unpriceable figures could instead drop the senior level a large foreign
    invoice was supposed to route to — the silent version of skipping the CFO.

    `invoice_attrs` keys map onto RoutingField (gl_account, cost_center,
    department, vendor_id). Callers should populate it from the Invoice
    row; missing keys behave like None and only match `ne` / `not_in`
    rules.
    """
    attrs = invoice_attrs or {}
    gate_amount = _coerce_gate_amount(amount)
    amt = gate_amount.amount
    if not gate_amount.expressible:
        logger.warning(
            "approval-chain amount bands cannot be applied — the amount is not expressible "
            "in %s (no locked FX rate for this row); every routing-matched level applies "
            "(fail-closed)",
            gate_amount.currency or "the reporting currency",
        )
    applicable = []
    for level in chain:
        if gate_amount.expressible:
            min_amt = _to_decimal(level.get("min_amount"))
            max_amt = _to_decimal(level.get("max_amount"))
            if min_amt is not None and amt < min_amt:
                continue
            if max_amt is not None and amt > max_amt:
                continue
        if not _level_routing_matches(level, attrs):
            continue
        applicable.append(level)
    return applicable


def invoice_routing_attrs(invoice) -> dict:
    """Extract routing-relevant attributes off an Invoice row. `department`
    falls back to the GL-account prefix if no explicit column exists yet."""
    return {
        "gl_account": getattr(invoice, "gl_account", None),
        "cost_center": getattr(invoice, "cost_center", None),
        "department": getattr(invoice, "department", None),
        "vendor_id": str(invoice.vendor_id) if getattr(invoice, "vendor_id", None) else None,
    }


#: The one JSONB key the multi-level approval chain lives under on
#: ``WorkflowInstance.state_data``. Nothing else under ``app/`` spells the
#: string: every read, write, clear and SQL predicate goes through this module,
#: and ``tests/test_approval_chain_state_owner.py`` is the drift guard that
#: keeps it that way.
CHAIN_STATE_KEY = "approval_levels"


def chain_state_of(state_data: dict | None) -> dict:
    """The approval-chain state inside a raw ``state_data`` mapping.

    ``{}`` means "this instance has no approval chain", and a missing key, a
    stored JSON ``null`` and an empty object all mean exactly that. **A stored
    ``null`` is not a third state.** Nothing in the app writes one —
    ``init_chain_state`` writes an object and ``clear_chain_state`` removes the
    key outright — so a ``null`` can only arrive from a hand-edited row, a
    restore, or an importer that serialises absence as JSON ``null``. Every one
    of those means "no chain here"; the next approval re-initialises one.

    That is why the coercion is ``or {}`` and **not** ``.get(key, {})``. The
    two differ only when the key is present holding ``null``, and there the
    second hands back ``None`` — which every caller immediately calls
    ``.get("levels", ...)`` on. So the difference between the two spellings is
    not a routing decision, it is an ``AttributeError`` raised on the approval
    path. Both spellings were live in this codebase; the ``.get(key, {})`` one
    survived only because its callers happened to test the result for
    truthiness before subscripting it.

    A *truthy* value of the wrong shape (a list, a string) is deliberately
    passed through untouched rather than coerced to ``{}``. That is corrupt
    state, not absent state: the sweeper that meets it is built to count the
    instance as a failure and carry on
    (``approval_escalation._escalate_tenant``), whereas reading it as "no
    chain" would silently drop a real chain's requirement out of an invoice's
    approval path.

    When a chain IS present the returned dict is the same object nested inside
    ``state_data``, so ``advance_approval_chain`` / ``apply_escalation`` can
    mutate it in place and then reassign the outer mapping. Mutating the empty
    dict returned for a chainless instance persists nothing — every caller
    bails out on a falsy result instead.
    """
    return (state_data or {}).get(CHAIN_STATE_KEY) or {}


def get_chain_progress(instance: WorkflowInstance) -> dict:
    """The approval-chain state on ``instance``, or ``{}`` when it has none.

    The instance-shaped front door to :func:`chain_state_of` — see there for
    what ``{}`` covers and why the coercion is spelled the way it is.
    """
    return chain_state_of(instance.state_data)


def clear_chain_state(state_data: dict) -> None:
    """Drop the chain state from a ``state_data`` mapping, in place.

    Removes the key rather than nulling it, so no row is left carrying the
    ambiguous ``null`` :func:`chain_state_of` has to absorb. Used by
    ``review.reject_invoice``: a reworked invoice must re-run the whole chain
    from level 0, never resume at the level it was rejected on.
    """
    state_data.pop(CHAIN_STATE_KEY, None)


#: Invoice attributes (DB column names) whose change voids every sign-off a
#: multi-level chain has already recorded. Two kinds, and either is enough:
#:
#: * **What the earlier levels signed** — the figures and the payee: the same
#:   set ``api/invoices._FINANCIAL_FIELDS`` freezes once the invoice is approved
#:   (``vendor`` is the wire spelling there; ``vendor_name`` / ``vendor_id`` are
#:   the columns), so a level-0 signature on $500 is never carried onto $50,000.
#:   ``invoice_number`` is among them: it is the duplicate-check key, the ERP
#:   bill reference and the remittance number, so a sign-off given to one
#:   number is not carried onto another (decisions §621). ``po_number`` and
#:   ``payment_method`` are among them too: the PO an invoice matches against
#:   and the rail it states are part of what a level signed, so a sign-off
#:   given against one PO or rail is not carried onto another.
#: * **What the chain was routed on** — the reporting gate amount
#:   (``amount`` / ``currency``) and :func:`invoice_routing_attrs`
#:   (``gl_account`` / ``cost_center`` / ``department`` / ``vendor_id``), so a
#:   change that moves the invoice into a band or a department with another
#:   level picks that level up instead of completing on the stale routing.
CHAIN_RESET_FIELDS = frozenset(
    {
        "amount",
        "currency",
        "subtotal",
        "tax_amount",
        "discount_amount",
        "shipping_amount",
        "tax_rate",
        "vendor_name",
        "vendor_id",
        "remit_to_address",
        "invoice_number",
        "po_number",
        "payment_method",
        "gl_account",
        "cost_center",
        "department",
    }
)


def discard_signed_chain(instance: WorkflowInstance | None) -> list[dict]:
    """Clear ``instance``'s chain if any level of it has an approval recorded,
    returning what was discarded (``[{"level", "name", "user_id", "at"}]``).

    A chain nobody has signed is left alone and ``[]`` returned:
    :func:`ensure_chain_routed` re-routes such a chain at the next approval,
    keeping the escalation state it carries. A signed chain is different —
    its sign-offs were given on figures (or a routing) that no longer stand,
    so none of them may count toward the invoice as it is now (decisions §374
    is the same rule for a recall). The caller re-routes and writes the
    ``invoice.approval_chain_reset`` audit row
    (``review.reset_signed_chain_on_change``)."""
    if instance is None:
        return []
    chain = get_chain_progress(instance)
    discarded: list[dict] = []
    levels = chain.get("levels") if isinstance(chain, dict) else None
    for level in levels if isinstance(levels, list) else ():
        if not isinstance(level, dict):
            continue
        approvals = level.get("approvals")
        for approval in approvals if isinstance(approvals, list) else ():
            if isinstance(approval, dict) and approval.get("user_id"):
                discarded.append(
                    {
                        "level": level.get("level"),
                        "name": level.get("name"),
                        "user_id": str(approval["user_id"]),
                        **(
                            {"on_behalf_of": str(approval["on_behalf_of"])}
                            if approval.get("on_behalf_of")
                            else {}
                        ),
                        "at": approval.get("at"),
                    }
                )
    if not discarded:
        return []
    state = copy.deepcopy(instance.state_data or {})
    clear_chain_state(state)
    instance.state_data = state
    return discarded


def _stored_ids(value: object) -> list:
    """A stored list of ids; empty for anything that is not a list."""
    return [str(x) for x in value] if isinstance(value, list | tuple) else []


def _mode_is_readable(level: Mapping) -> bool:
    """Whether ``level`` says how its approvers count: ``any`` (also when the
    key is missing) or ``all``. Anything else, null included, is refused as the
    doors that store steps refuse it, never taken for ``any`` (decisions §885)."""
    return level.get("parallel_mode", "any") in ("any", "all")


def started_level(config: Mapping, index: int) -> dict:
    """The configured chain level ``config`` in the shape a started chain
    stores and every level reader here expects, as entry ``index`` of the
    chain. The one place the two are related: a configured level counts
    ``required_approvals``, a started one ``required`` (decisions §878).

    Nothing is written and nothing is shared with ``config``, which is part of
    the invoice's frozen snapshot. ``entered_at`` is left unset; only
    :func:`init_chain_state` starts a clock. The count is copied as stored, so
    an odd one (a definition import takes any JSON) reads the same before and
    after the chain starts. A list that is null, or no list, names nobody: enough
    to report on, never to start from (:func:`init_chain_state` refuses it).
    """
    return {
        "level": index,
        "name": config.get("name", f"Level {index + 1}"),
        "required": config.get("required_approvals", 1),
        "approver_ids": _stored_ids(config.get("approver_ids")),
        "approvals": [],
        "parallel_mode": config.get("parallel_mode", "any"),
        "escalation_hours": config.get("escalation_hours"),
        "escalation_to_user_ids": _stored_ids(config.get("escalation_to_user_ids")),
        # Stamped on level entry; the escalation sweeper compares this to
        # wall-clock now to decide if the level is stale. Only the level whose
        # `level == current_level` carries an `entered_at` worth acting on.
        "entered_at": None,
        "escalations": [],
    }


def init_chain_state(
    instance: WorkflowInstance,
    applicable_levels: list[dict],
    *,
    entered_at: datetime | None = None,
    routing: list[int] | None = None,
) -> None:
    """Initialize the approval chain state on a workflow instance.

    Called when an invoice enters the approval phase with strategy="chain".

    ``entered_at`` is level 0's escalation clock. It defaults to now, which is
    right for the first approval initialising the chain; the escalation sweep
    passes the time the invoice actually entered review, because that is how
    long level 0 has really been waiting.

    ``routing`` records which entries of the configured ``approval_chain`` the
    levels came from (see :func:`ensure_chain_routed`). A chain built without it
    (by hand, or before it existed) is never re-routed.

    Raises :class:`UnreadableApprovalStep`, writing nothing, for a level whose ``approver_ids``
    is there but is not a list (null, ``0``, ``false``): started, its empty list
    would let anyone approve, and that is not how a definition says so.
    """
    now_iso = (entered_at or datetime.now(UTC)).isoformat()
    for i, level in enumerate(applicable_levels):
        if not isinstance(level.get("approver_ids", []), list | tuple):
            raise UnreadableApprovalStep("approver_ids", (routing[i] if routing else i) + 1)
    levels_state = [started_level(level, i) for i, level in enumerate(applicable_levels)]
    if levels_state:
        levels_state[0]["entered_at"] = now_iso

    state = dict(instance.state_data or {})
    chain_state: dict = {
        "levels": levels_state,
        "current_level": 0,
    }
    if routing is not None:
        chain_state["routing"] = list(routing)
    state[CHAIN_STATE_KEY] = chain_state
    instance.state_data = state


#: JSONB containment markers for "this snapshot's approval step is a chain", one
#: per name the step can be stored under (decisions §883). The escalation sweep
#: uses them (``@>``) to find instances whose chain nobody has approved yet, and
#: so has no state to read.
CHAIN_SNAPSHOT_MARKERS: tuple[dict, ...] = tuple(
    {"steps": [{"type": name, "config": {"approver_strategy": "chain"}}]}
    for name in spellings_of("approval")
)


def init_chain_for_invoice(
    instance: WorkflowInstance,
    invoice,
    approval_config: dict,
    *,
    org_settings: dict | None,
    entered_at: datetime | None = None,
) -> bool:
    """Resolve the levels that apply to ``invoice`` and initialise the chain.

    The one routing decision for a chain, shared by the first approval
    (``review.approve_invoice``) and the escalation sweep, so a chain the sweep
    initialises is exactly the chain the first approver would have met. The
    bands are compared against a ``GateAmount`` in the org's REPORTING currency
    (``reporting_gate_amount``) — the per-level ``min_amount`` / ``max_amount``
    are bare numbers denominated there, like ``require_cfo_above`` — and an
    invoice with no locked rate reports ``expressible=False``, under which every
    routing-matched level applies (fail closed = more approvers).

    Returns False, writing nothing, when no level applies.
    """
    applicable, routing = _route_chain(invoice, approval_config, org_settings=org_settings)
    if not applicable:
        return False
    init_chain_state(instance, applicable, entered_at=entered_at, routing=routing)
    return True


def _refuse_unroutable(configured: object) -> None:
    """Raise for a configured chain :func:`resolve_applicable_levels` cannot
    read: no list, a level that is no object, rules that are no list of
    objects, a bound that is not a finite number: an infinite one would leave
    the level out of every invoice's chain, or in it, whatever was meant."""
    if not isinstance(configured, list | tuple):
        raise UnreadableApprovalStep("approval_chain")
    for number, level in enumerate(configured, start=1):
        if not isinstance(level, Mapping):
            raise UnreadableApprovalStep("approval_chain", number)
        rules = level.get("routing_rules") or []
        if not isinstance(rules, list | tuple) or not all(isinstance(r, Mapping) for r in rules):
            raise UnreadableApprovalStep("routing_rules", number)
        for bound in ("min_amount", "max_amount"):
            value = _to_decimal(level.get(bound))
            if value is not None and not value.is_finite():
                raise UnreadableApprovalStep(bound, number)


def started_chain(instance) -> tuple[list[dict], int]:
    """The levels and current index of the chain started on ``instance``,
    ``([], 0)`` when there is none. Raises :class:`UnreadableApprovalStep` for
    state of another shape: corrupt, never read as "no chain"; and for a level
    still to clear that does not say how its approvers count."""
    chain = get_chain_progress(instance) if instance is not None else {}
    if not chain:
        return [], 0
    levels = chain.get("levels") or [] if isinstance(chain, Mapping) else None
    current = chain.get("current_level", 0) or 0 if isinstance(chain, Mapping) else 0
    routing = chain.get("routing") if isinstance(chain, Mapping) else None
    if (
        not isinstance(levels, list)
        or not isinstance(current, int)
        or current < 0
        or not isinstance(routing, list | None)
    ):
        raise UnreadableApprovalStep("approval_chain")
    for idx, level in enumerate(levels):
        if not isinstance(level, dict) or not isinstance(level.get("approvals", []), list):
            raise UnreadableApprovalStep("approval_chain", _configured_number(chain, idx))
        if idx >= current and not _mode_is_readable(level):
            raise UnreadableApprovalStep("parallel_mode", _configured_number(chain, idx))
    return levels, current


def _configured_number(chain: Mapping, idx: int) -> int:
    """Which configured level, from 1, the chain's level ``idx`` came from."""
    routing = chain.get("routing")
    if isinstance(routing, list) and idx < len(routing) and isinstance(routing[idx], int):
        return routing[idx] + 1
    return idx + 1


def refuse_unreadable_chain(instance) -> None:
    """Raise :class:`UnreadableApprovalStep` when a level ``instance``'s chain
    still has to clear names its approvers in something that is no list, or
    counts them in something that is no number. Such a level never clears, so
    no signature is taken on the way to it."""
    levels, current = started_chain(instance)
    for idx in range(current, len(levels)):
        level = levels[idx]
        number = _configured_number(get_chain_progress(instance), idx)
        _refuse_undecidable_level(level, level.get("approver_ids", []), number)


def _refuse_undecidable_level(level: Mapping, approver_ids: object, number: int) -> None:
    """Raise for a level, in the shape a started chain stores, that never
    clears: ``approver_ids`` (as stored) is no list, or its count no number."""
    if not isinstance(approver_ids, list | tuple):
        raise UnreadableApprovalStep("approver_ids", number)
    if level.get("parallel_mode") != "all" and _exact_count(level) is None:
        raise UnreadableApprovalStep("required_approvals", number)


def _refuse_unusable_cap(approval_config: Mapping) -> None:
    """Raise for a ``max_invoice_amount`` that is no amount: the cap then
    refuses every approval, whatever the figure (:func:`max_amount_gate_applies`)."""
    cap = approval_config.get("max_invoice_amount")
    if cap is not None and finite_money_threshold(cap) is None:
        raise UnreadableApprovalStep("max_invoice_amount")


def refuse_unapprovable_step(invoice, approval_config: dict, *, org_settings: dict | None) -> None:
    """Raise :class:`UnreadableApprovalStep` when an approval of ``invoice``
    that starts from its steps, with no chain begun, would be refused for a
    value in them (decisions §885): what a recall leads to. A level that does
    not apply to the invoice as it stands is not judged."""
    refuse_unreadable_step(approval_config)
    _refuse_unusable_cap(approval_config)
    strategy = approval_config.get("approver_strategy")
    if strategy == "specific":
        specific_approver_ids(approval_config)
    elif strategy == "chain":
        applicable, routing = _route_chain(invoice, approval_config, org_settings=org_settings)
        for i, level in zip(routing, applicable, strict=True):
            _refuse_undecidable_level(started_level(level, i), level.get("approver_ids", []), i + 1)


def steps_are_unreadable(approval_config: dict) -> bool:
    """Whether the stored step itself holds a value no approval can be decided
    on, in any of its levels, whatever the invoice: so starting its chain again
    does not help."""
    try:
        refuse_unreadable_step(approval_config)
        _refuse_unusable_cap(approval_config)
        strategy = approval_config.get("approver_strategy")
        if strategy == "specific":
            specific_approver_ids(approval_config)
        elif strategy == "chain":
            configured = approval_config.get("approval_chain", [])
            _refuse_unroutable(configured)
            for i, level in enumerate(configured):
                if not _mode_is_readable(level):
                    return True
                _refuse_undecidable_level(
                    started_level(level, i), level.get("approver_ids", []), i + 1
                )
    except UnreadableApprovalStep:
        return True
    return False


def _route_chain(
    invoice, approval_config: dict, *, org_settings: dict | None
) -> tuple[list[dict], list[int]]:
    """The applicable level configs for ``invoice`` and their indices in the
    configured ``approval_chain``. Raises :class:`UnreadableApprovalStep` for a
    chain that cannot be routed at all, or an applicable level that does not say
    how its approvers count."""
    configured = approval_config.get("approval_chain", [])
    _refuse_unroutable(configured)
    applicable = resolve_applicable_levels(
        configured,
        reporting_gate_amount(invoice, org_settings=org_settings),
        invoice_attrs=invoice_routing_attrs(invoice),
    )
    # Identity, not equality: two configured levels can be equal dicts.
    # `resolve_applicable_levels` returns the very objects it was given (pinned
    # by `test_route_chain_indices_track_the_configured_levels`).
    routing = [i for i, cfg in enumerate(configured) if any(cfg is a for a in applicable)]
    for i, level in zip(routing, applicable, strict=True):
        if not _mode_is_readable(level):
            raise UnreadableApprovalStep("parallel_mode", i + 1)
    return applicable, routing


def ensure_chain_routed(
    instance: WorkflowInstance,
    invoice,
    approval_config: dict,
    *,
    org_settings: dict | None,
) -> None:
    """Make the chain on ``instance`` the one ``invoice`` routes to right now.

    Called by ``review.approve_invoice`` after the reviewer's corrections are
    applied and before the approval is recorded.

    * **No chain yet** — initialise it (:func:`init_chain_for_invoice`).
    * **A chain nobody has approved** — re-route it against the invoice as it
      now stands. Such a chain exists only because the escalation sweep
      initialised it to escalate level 0, from the invoice as it was THEN. The
      first approval is where routing has always been decided — on the
      post-correction amount and coding — so an amount corrected up into a
      higher band must still pick up that band's level rather than clear on
      the sweep's stale routing. Levels present in both routings keep their
      state (escalated approvers, escalation history); level 0 keeps the clock
      it has been running since the invoice entered review. If no level applies
      any more, the chain is dropped and the approval proceeds single-level, as
      it would have without the sweep.
    * **A chain with any approval recorded** — left alone here. Such a chain
      only reaches this point on unchanged figures: every change to a
      :data:`CHAIN_RESET_FIELDS` field (``PATCH /invoices/{id}``, an approver's
      corrections) first discards the signed chain
      (``review.reset_signed_chain_on_change``), so the next approval routes
      afresh rather than completing on sign-offs given to other figures.

    Only a chain carrying ``routing`` (one :func:`init_chain_for_invoice` built)
    is re-routed; anything else is left exactly as found.
    """
    chain = get_chain_progress(instance)
    if not chain:
        init_chain_for_invoice(instance, invoice, approval_config, org_settings=org_settings)
        return
    old_routing = chain.get("routing")
    old_levels = chain.get("levels") or []
    if old_routing is None or any(lvl.get("approvals") for lvl in old_levels):
        return

    applicable, routing = _route_chain(invoice, approval_config, org_settings=org_settings)
    if routing == old_routing:
        return

    # Level 0's clock carries over only when level 0 is still the same
    # configured level. A level that becomes the head because the old head was
    # routed away has not been waiting at all — inheriting the old clock would
    # let the next sweep escalate it at once — so it starts fresh.
    entered_at = None
    if old_levels and old_routing and routing and old_routing[0] == routing[0]:
        entered_raw = old_levels[0].get("entered_at")
        try:
            entered_at = datetime.fromisoformat(entered_raw) if entered_raw else None
        except ValueError:
            entered_at = None

    state = copy.deepcopy(instance.state_data or {})
    clear_chain_state(state)
    instance.state_data = state
    if not applicable:
        # The chain goes, escalated approvers and history with it: the invoice
        # is single-level, exactly as it would have been had the sweep never
        # run. The sweep's `invoice.approval_escalated` audit row is separate
        # and immutable, so the trail of what happened survives.
        return
    init_chain_state(instance, applicable, entered_at=entered_at, routing=routing)

    carried = dict(zip(old_routing, old_levels, strict=False))
    state = copy.deepcopy(instance.state_data)
    for idx, level in zip(routing, chain_state_of(state)["levels"], strict=True):
        previous = carried.get(idx)
        if previous is not None:
            level["approver_ids"] = list(previous.get("approver_ids") or [])
            level["escalations"] = list(previous.get("escalations") or [])
    instance.state_data = state


def escalation_ineligible(
    invoice,
    approval_config: dict,
    receipt_recorders: Collection[str] = (),
    inspection_recorders: Collection[str] = (),
) -> set[str]:
    """User ids an escalation must never make a level's approver on ``invoice``.

    Exactly the people the approval path's segregation checks would refuse —
    the payable's implicated actors (:func:`check_segregation`), whoever
    recorded a goods receipt it is billed against
    (:func:`check_receiving_segregation`) and whoever recorded an inspection of
    those goods (:func:`check_inspection_segregation`), unless the approval
    step opted out of segregation — so the sweep and the approval path read
    one rule. (The
    other approval-time refusal, the cross-level guard, needs no input from
    here: :func:`apply_escalation` reads it off the chain itself.)
    """
    if approval_config.get("require_segregation", True) is False:
        return set()
    return (
        implicated_actors(invoice)
        | {str(x) for x in receipt_recorders}
        | {str(x) for x in inspection_recorders}
    )


async def active_delegates(approver_ids: Iterable[str], organization_id) -> dict[str, str]:
    """Each named approver's active delegate in workspace ``organization_id``
    (the invoice's), ``{approver_id: delegate_id}`` as strings, for the ids
    that have one. Through :func:`resolve_assignee`,
    so only a delegate who passes ``delegation.is_eligible_delegate`` today is
    included (decisions §511). The one lookup both the approval gate
    (:func:`check_level_approver`) and the conflict rule
    (:func:`segregation_conflicts`) read, so they agree on who may sign."""
    from app.database import control_session_factory

    delegates: dict[str, str] = {}
    async with control_session_factory() as ctrl_db:
        for approver_id in approver_ids:
            try:
                approver_uuid = uuid.UUID(approver_id)
            except (ValueError, TypeError, AttributeError):
                continue
            effective_id, original_id = await resolve_assignee(
                approver_uuid, ctrl_db, organization_id
            )
            if original_id is not None:
                delegates[str(approver_id)] = str(effective_id)
    return delegates


async def active_approvers(user_ids: Iterable[str], organization_id) -> set[str]:
    """The ids among ``user_ids`` (strings) of active members of
    ``organization_id`` who hold ``invoice.approve`` THERE — by that
    workspace's membership roles, never the account's roles in another
    workspace (#614 Phase 2, decisions §698): the people who could actually
    sign if asked. One control-plane query, whatever the count. Malformed ids
    are ignored."""
    return {str(u.id) for u in await _active_signers(user_ids, organization_id)}


async def active_cfos(user_ids: Iterable[str], organization_id) -> set[str]:
    """The :func:`active_approvers` among ``user_ids`` who hold the ``cfo`` role
    there: the people whose signature the CFO gate accepts
    (``review._enforce_approval_thresholds``). One query."""
    users = await _active_signers(user_ids, organization_id)
    return {str(u.id) for u in users if "cfo" in {r.name for r in u.roles}}


async def workspace_active_cfos(organization_id) -> set[str]:
    """Everybody in the workspace who could sign past the CFO limit: the active
    members who may approve and hold the ``cfo`` role, as :func:`active_cfos`
    reads one. A level that names nobody is open to these people there and to
    nobody else (decisions §940, §971). One query."""
    users = await _active_signers(None, organization_id)
    return {str(u.id) for u in users if "cfo" in {r.name for r in u.roles}}


async def workspace_has_active_cfo(organization_id) -> bool:
    """Whether anybody in the workspace could sign past the CFO limit
    (:func:`workspace_active_cfos`). With nobody, a level that names nobody is
    open to nobody there (decisions §940). One query."""
    return bool(await workspace_active_cfos(organization_id))


async def _active_signers(user_ids: Iterable[str] | None, organization_id) -> list:
    """The active members of the workspace who may approve, among ``user_ids``;
    ``None`` asks about every member."""
    from app.database import control_session_factory
    from app.models.user import User
    from app.services.delegation import can_approve
    from app.services.memberships import bound_members, members_query

    stmt = members_query(organization_id)
    if user_ids is not None:
        wanted: list[uuid.UUID] = []
        for raw in user_ids:
            try:
                wanted.append(uuid.UUID(str(raw)))
            except (ValueError, TypeError, AttributeError):
                continue
        if not wanted:
            return []
        stmt = stmt.where(User.id.in_(wanted))
    async with control_session_factory() as ctrl_db:
        users = await bound_members(ctrl_db, stmt)
    return [u for u in users if can_approve(u)]


class ApproverLookup:
    """Per-request memo of the control-plane facts the approval gates read
    about named approvers: each one's active delegate (:func:`active_delegates`),
    whether they could sign at all (:func:`active_approvers`) and whether the
    CFO gate would take their signature (:func:`active_cfos`).

    A page of verdicts or the "awaiting my decision" queue asks the same
    questions about the same few people once per row; through one lookup each
    id is resolved once per request, and :meth:`prefetch_delegates` lets a
    caller that knows every id up front resolve them in one call. Like
    :class:`SoleUserLookup`, resolved per request and handed down; ``None``
    where a gate takes one means "look it up for this call alone"."""

    def __init__(self) -> None:
        # Both keyed by (workspace, user id): a delegation and the standing to
        # sign are facts about a person IN one workspace (#614 Phase 2).
        self._delegates: dict[tuple[str, str], str | None] = {}
        self._approvers: dict[tuple[str, str], bool] = {}
        self._cfos: dict[tuple[str, str], bool] = {}

    async def prefetch_delegates(self, approver_ids: Iterable[str], organization_id) -> None:
        org = str(organization_id)
        missing = [
            i
            for i in dict.fromkeys(str(x) for x in approver_ids)
            if (org, i) not in self._delegates
        ]
        if not missing:
            return
        found = await active_delegates(missing, organization_id)
        for i in missing:
            self._delegates[(org, i)] = found.get(i)

    async def delegates(self, approver_ids: Iterable[str], organization_id) -> dict[str, str]:
        """:func:`active_delegates`, memoized."""
        org = str(organization_id)
        ids = [str(x) for x in approver_ids]
        await self.prefetch_delegates(ids, organization_id)
        return {i: d for i in dict.fromkeys(ids) if (d := self._delegates.get((org, i)))}

    async def approvers(self, user_ids: Iterable[str], organization_id) -> set[str]:
        """:func:`active_approvers`, memoized."""
        return await self._those(self._approvers, active_approvers, user_ids, organization_id)

    async def cfos(self, user_ids: Iterable[str], organization_id) -> set[str]:
        """:func:`active_cfos`, memoized."""
        return await self._those(self._cfos, active_cfos, user_ids, organization_id)

    @staticmethod
    async def _those(memo: dict, ask, user_ids: Iterable[str], organization_id) -> set[str]:
        org = str(organization_id)
        ids = list(dict.fromkeys(str(x) for x in user_ids))
        missing = [i for i in ids if (org, i) not in memo]
        if missing:
            found = await ask(missing, organization_id)
            for i in missing:
                memo[(org, i)] = i in found
        return {i for i in ids if memo[(org, i)]}


async def cfo_seat_signers(
    levels: Iterable[Mapping], organization_id, approvers: ApproverLookup | None = None
) -> dict[str, str]:
    """Who would sign each seat on ``levels``, escalation targets included, on
    an invoice the CFO gate applies to: ``{seat holder: signer}``. The gate
    reads the signer's own roles, so a holder with the ``cfo`` role signs their
    own seat, and any other seat only their active delegate can fill, when the
    delegate has the role (decisions §858, §885). A holder left out has nobody:
    unknown, departed and roleless ids included. A few batched lookups,
    memoized in ``approvers``."""
    lookup = approvers if approvers is not None else ApproverLookup()
    holders = sorted(
        {str(x) for level in levels for x in _stored_ids(level.get("approver_ids"))}
        | {str(x) for level in levels for x in _stored_ids(level.get("escalation_to_user_ids"))}
    )
    if not holders:
        return {}
    cfos = await lookup.cfos(holders, organization_id)
    others = [uid for uid in holders if uid not in cfos]
    stand_ins = await lookup.delegates(others, organization_id) if others else {}
    accepted = await lookup.cfos(stand_ins.values(), organization_id) if stand_ins else set()
    return {uid: uid for uid in cfos} | {
        uid: stand_in for uid, stand_in in stand_ins.items() if stand_in in accepted
    }


async def seat_signers_today(
    level: Mapping, organization_id, approvers: ApproverLookup | None = None
) -> dict[str, str]:
    """:func:`cfo_seat_signers` for one ``level`` the CFO gate does not reach:
    a holder who can still approve in the workspace signs their own seat, and
    the seat of one who cannot is their active delegate's to sign. Left out,
    a holder has nobody."""
    lookup = approvers if approvers is not None else ApproverLookup()
    holders = sorted(
        {str(x) for x in _stored_ids(level.get("approver_ids"))} | set(_escalation_targets(level))
    )
    able = await lookup.approvers(holders, organization_id)
    gone = [uid for uid in holders if uid not in able]
    stand_ins = await lookup.delegates(gone, organization_id) if gone else {}
    return {uid: uid for uid in able} | stand_ins


async def targets_who_cannot_sign(
    instance: WorkflowInstance, organization_id, approvers: ApproverLookup | None = None
) -> set[str]:
    """The escalation targets on ``instance``'s chain who can no longer approve
    in the workspace and have nobody standing in for them (decisions §873). On
    an ``all`` level the targets take the unsigned seats, each of them then
    required: one who has left, beside one who is here, would leave the level
    waiting for good, and the escalation, already made, would not run again."""
    lookup = approvers if approvers is not None else ApproverLookup()
    targets = {
        uid
        for level in started_chain(instance)[0]
        for uid in _stored_ids(level.get("escalation_to_user_ids"))
    }
    gone = targets - await lookup.approvers(targets, organization_id)
    return gone - set(await lookup.delegates(gone, organization_id))


async def later_seat_signers(
    instance, invoice, *, cfo_required: bool, approvers: ApproverLookup | None = None
) -> dict[str, str] | None:
    """:func:`cfo_seat_signers` for the current level and those after it, when
    the CFO gate applies (``cfo_required``); ``None`` when it does not, and
    holders sign for themselves."""
    if not cfo_required:
        return None
    levels, current = started_chain(instance)
    organization_id = getattr(invoice, "organization_id", None)
    return await cfo_seat_signers(levels[current:], organization_id, approvers)


async def _resolve_authorized_approvers(
    approver_ids: list[str], organization_id, approvers: ApproverLookup | None = None
) -> set[str]:
    """Expand a level's named `approver_ids` to include each id's active
    delegate in workspace ``organization_id``, so a delegate can act in the
    delegator's place. Returns the original ids plus every resolved delegate,
    all as strings."""
    delegates = (
        await approvers.delegates(approver_ids, organization_id)
        if approvers is not None
        else await active_delegates(approver_ids, organization_id)
    )
    return set(approver_ids) | set(delegates.values())


async def check_level_approver(
    approver_ids: list[str],
    actor_id: uuid.UUID,
    *,
    organization_id,
    approvers: ApproverLookup | None = None,
) -> None:
    """Raise 403 unless `actor_id` is a named approver (or their active
    delegate in workspace `organization_id`, the invoice's) for a step/level
    carrying a non-empty `approver_ids` allow-list.

    A named-approver chain exists specifically to restrict a level to
    particular people — holding a coarse role (ap_manager/cfo/admin) that
    passes the endpoint's RBAC gate is not sufficient on its own. An empty
    `approver_ids` list means unrestricted: any actor who cleared the RBAC gate
    may approve, matching legacy behaviour.
    """
    if not approver_ids:
        return
    actor_str = str(actor_id)
    if actor_str in approver_ids:
        return
    authorized = await _resolve_authorized_approvers(approver_ids, organization_id, approvers)
    if actor_str not in authorized:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=coded_refusal(
                APPROVAL_NOT_NAMED_APPROVER, "You are not an authorized approver for this step."
            ),
        )


def chain_levels_for(
    instance, invoice, approval_config: dict, *, org_settings: dict | None
) -> tuple[list[dict], int]:
    """The chain levels ``invoice`` must still clear and the index to start at.

    The chain state on ``instance`` when it has one (its ``current_level``),
    otherwise the levels the first approval WOULD initialise
    (:func:`_route_chain`), from 0, in the same shape (:func:`started_level`)
    and written nowhere — so a conflict is visible before anyone has
    approved, which is exactly when an ``all`` level naming only implicated
    people would otherwise strand the invoice with nothing to say why. ``([],
    0)`` for a step that is not a chain, and for one that cannot be read: this
    only reports, and the approval refuses that chain
    (:func:`refuse_unreadable_chain`).
    """
    if approval_config.get("approver_strategy") != "chain":
        return [], 0
    try:
        levels, current = started_chain(instance)
        if levels:
            return list(levels), current
        applicable, _ = _route_chain(invoice, approval_config, org_settings=org_settings)
    except UnreadableApprovalStep:
        return [], 0
    return [started_level(level, i) for i, level in enumerate(applicable)], 0


def _required_count(level: dict) -> int | None:
    """How many seats an ``any`` level needs, at least one; ``None`` when what
    is stored cannot be read as a count. More lenient than
    :func:`_exact_count`, which is what clears a level (:func:`_level_satisfied`)
    and never reads null or text, ``"2"`` included: for reports only."""
    try:
        return max(int(level.get("required", 1) or 1), 1)
    except (TypeError, ValueError, OverflowError):
        return None


def _exact_count(level: dict) -> int | None:
    """How many seats an ``any`` level needs, at least one, as
    :func:`_level_satisfied` counts it; ``None`` for a stored count that is no
    finite number (null, text, ``"2"`` included), under which the level never
    clears."""
    value = level.get("required", 1)
    if not isinstance(value, int | float):
        return None
    try:
        return max(math.ceil(value), 1)
    except (ValueError, OverflowError):
        return None


def _escalation_targets(level: dict) -> list[str]:
    """Who an escalation could bring onto ``level``; none without both the
    hours and the targets."""
    if not level.get("escalation_hours"):
        return []
    return [str(x) for x in _stored_ids(level.get("escalation_to_user_ids"))]


def _signer_of(
    holder: str, unavailable: Collection[str], signers: Mapping[str, str] | None
) -> str | None:
    """Who would sign ``holder``'s seat: the holder, or whoever
    :func:`cfo_seat_signers` says when the CFO gate applies (``signers``).
    ``None`` when nobody can: a delegate fills only a seat its holder could
    (§858), so both have to be available."""
    signer = holder if signers is None else signers.get(holder)
    if signer is None or holder in unavailable or signer in unavailable:
        return None
    return signer


def _ways_to_clear(
    level: dict,
    unavailable: Collection[str],
    required: int | None,
    signers: Mapping[str, str] | None = None,
) -> list[list[frozenset[str]]]:
    """Each way ``level`` could still clear, as the signatures it takes: one
    entry per signature, the set of people any one of whom could give it. Empty
    when it cannot clear.

    ``unavailable`` is everyone the approval path would refuse on the level
    (segregation of duties, or a signature on another level); whoever has signed
    this one, or was signed for, is added here, since a level counts each person
    once. ``signers`` is
    :func:`_signer_of`'s. ``required`` is an ``any`` level's count as the caller
    reads it, ``None`` for one it cannot read. The one statement of who can
    still fill a level, read by :func:`segregation_conflicts` (each level alone)
    and :func:`later_level_needing` (the levels together); the rules are in the
    first's docstring. A level that names nobody is open to every approver and
    asks for nobody in particular.
    """
    named = list(dict.fromkeys(str(x) for x in _stored_ids(level.get("approver_ids"))))
    if not named:
        return [[]]
    filled = filled_seats(level)
    unavailable = {*unavailable, *signed_seats(level)}

    def able(holders: Iterable[str]) -> frozenset[str]:
        found = (_signer_of(uid, unavailable, signers) for uid in holders)
        return frozenset(uid for uid in found if uid is not None)

    substitutes = able(t for t in _escalation_targets(level) if t not in named)
    if level.get("parallel_mode") == "all":
        # Every unsigned seat by its own holder, or an escalation target in
        # their place.
        ways = []
        unsigned = [able([uid]) for uid in named if uid not in filled]
        if all(unsigned):
            ways.append(unsigned)
        if substitutes:
            ways.append([substitutes])
        return ways
    if required is None or not _mode_is_readable(level):
        return []
    # `any`: escalation adds its targets to the pool.
    pool = able(uid for uid in named if uid not in filled) | substitutes
    missing = max(required - len(filled), 0)
    return [[pool] * missing] if missing <= len(pool) else []


#: How many choices :func:`_share_out` may try for one question. Only ``all``
#: levels with an escalation offer a choice, so only a chain with many of them
#: competing for the same people gets near it. Past it the question has no
#: answer and the signature is refused (:func:`later_level_needing`).
_MAX_CHOICES = 2000


class _TooManyChoices(Exception):
    pass


def _share_out(
    needs: Sequence[tuple[int, list[list[frozenset[str]]]]], tried: list[int] | None = None
) -> dict[str, int] | None:
    """Who signs which level so that every level in ``needs`` (``(index, its
    ways to clear)``) clears with each person signing at most once,
    ``{person: index}``; ``None`` when that cannot be done. ``tried`` counts
    the choices across calls; raises :class:`_TooManyChoices` past the limit."""
    count = tried if tried is not None else [0]

    def fill(at: int, seats: list, signs: dict[str, int]) -> dict[str, int] | None:
        if at == len(needs):
            return {person: seats[pos][0] for person, pos in signs.items()}
        idx, ways = needs[at]
        for way in ways:
            if len(ways) > 1:
                count[0] += 1
                if count[0] > _MAX_CHOICES:
                    raise _TooManyChoices
            more, held = [*seats, *((idx, people) for people in way)], dict(signs)
            if all(_seat_someone(more, pos, held) for pos in range(len(seats), len(more))):
                found = fill(at + 1, more, held)
                if found is not None:
                    return found
        return None

    return fill(0, [], {})


def _seat_someone(
    seats: Sequence[tuple[int, frozenset[str]]], pos: int, signs: dict[str, int]
) -> bool:
    """Fill seat ``pos``, moving people between seats when that is what it
    takes (an augmenting path). Changes ``signs`` only on success."""
    came_from: dict[str, int] = {}  # person -> the seat that would take them
    queue = [pos]
    for seat in queue:
        for person in sorted(seats[seat][1]):
            if person in came_from:
                continue
            came_from[person] = seat
            if person in signs:
                queue.append(signs[person])
                continue
            # Free: hand each seat along the path its new signer.
            holds = {taken: who for who, taken in signs.items()}
            while True:
                taking = came_from[person]
                displaced = holds.get(taking)
                signs[person] = taking
                if taking == pos:
                    return True
                person = displaced
    return False


def later_level_needing(
    levels: Sequence[dict],
    current: int,
    signers: Collection[str],
    ineligible: Collection[str] = (),
    seat_signers: Mapping[str, str] | None = None,
    *,
    fills: str | None = None,
) -> int | None:
    """The index of a level after ``current`` that could clear now and could
    not once ``signers`` have signed ``current``; ``None`` when there is none
    (decisions §885).

    ``fills`` is the seat on ``current`` the signature fills. With it, what
    ``current`` itself still needs is counted too: when it and the later levels
    could all clear now, and the signature leaves too few people for them
    together, the first later level that goes short is returned.

    One person's authority signs one level of a chain, so a signature given
    here is not there later. ``signers`` is everyone it uses up: the actor and
    the delegator they sign for (§858). ``ineligible`` is
    :func:`escalation_ineligible`, who can fill no later seat either.
    ``seat_signers`` is :func:`cfo_seat_signers` when the CFO gate applies to
    the invoice, under which a seat whose signer lacks the role is nobody's.

    Who can still fill a level is :func:`_ways_to_clear`, as for
    :func:`segregation_conflicts`, but over the later levels TOGETHER: two
    levels that each have someone left are not both clearable when it is the
    same someone. As there, a later seat's delegate is nobody extra, and an
    unsigned level that names nobody asks for no one in particular. A level
    that could not clear anyway is not the signature's doing and is left out.

    What cannot be read is refused rather than guessed at: a later level whose
    approver list is not a list (whoever signs), and one whose count is not a
    number (when a signer holds a seat on it). Likewise a chain with too many
    ways to share its people out to try them all (:data:`_MAX_CHOICES`) is
    refused to whoever holds a later seat.
    """
    spent = {uid for level in levels[: current + 1] for uid in signed_seats(level)}
    using = {str(x) for x in signers} - spent
    if not using:
        return None
    unavailable = {str(x) for x in ineligible} | spent
    later: list[tuple[int, dict, int | None]] = []
    held: int | None = None
    for idx in range(current + 1, len(levels)):
        level = levels[idx]
        if not isinstance(level.get("approver_ids", []), list | tuple):
            return idx
        count = _exact_count(level)
        named = {str(x) for x in level.get("approver_ids", [])}
        if named:
            named.update(_escalation_targets(level))
            named.update(signer for uid in list(named) if (signer := (seat_signers or {}).get(uid)))
        if using & named:
            if held is None:
                held = idx
            if count is None and level.get("parallel_mode") != "all":
                return idx
        later.append((idx, level, count))
    if not any(level.get("approver_ids") for _, level, _ in later):
        return None

    def ways(entry: tuple[int, dict, int | None], refused: set[str]) -> tuple[int, list]:
        return entry[0], _ways_to_clear(entry[1], refused, entry[2], seat_signers)

    here = (current, levels[current], _exact_count(levels[current]))
    here_after = (current, _with_seat_filled(levels[current], fills), here[2])
    tried = [0]
    try:
        clearable: list[tuple[int, dict, int | None]] = []
        shared: dict[str, int] = {}
        for entry in _sharing_people(later, using, lambda e: ways(e, unavailable)[1]):
            found = _share_out([ways(e, unavailable) for e in [*clearable, entry]], tried)
            if found is not None:
                clearable.append(entry)
                shared = found
        if _share_out([ways(e, unavailable | using) for e in clearable], tried) is None:
            # Sharing the levels out took one of the signers, or it would still do.
            return min((idx for person, idx in shared.items() if person in using), default=held)
        if fills is None:
            return None
        together = _sharing_people([here, *later], using, lambda e: ways(e, unavailable)[1])
        if here not in together:
            return None
        if _share_out([ways(e, unavailable) for e in together], tried) is None:
            return None
        left = [ways(here_after, unavailable | using)]
        for entry in together:
            if entry is here:
                continue
            if _share_out(left, tried) is None:
                return None
            left.append(ways(entry, unavailable | using))
            if _share_out(left, tried) is None:
                return entry[0]
        return None
    except _TooManyChoices:
        named_later = (idx for idx, level, _ in later if level.get("approver_ids"))
        return held if held is not None else next(named_later)


def _with_seat_filled(level: dict, seat: str | None) -> dict:
    """``level`` as a signature filling ``seat`` would leave it."""
    return {**level, "approvals": [*(level.get("approvals") or []), {"user_id": seat}]}


def _clears_after(
    level: dict,
    seat: str,
    unavailable: Collection[str],
    seat_signers: Mapping[str, str] | None,
) -> bool:
    """Whether ``level`` alone could still clear once ``seat`` is filled."""
    after = _with_seat_filled(level, seat)
    ways = _ways_to_clear(after, unavailable, _exact_count(level), seat_signers)
    return _share_out([(0, ways)]) is not None


def _sharing_people(entries: list, using: Collection[str], ways_of) -> list:
    """The entries whose clearing could depend on ``using``: those they could
    sign, and those competing with these for the same people, however far
    removed. A signature changes nothing for the rest."""
    left = [(e, frozenset().union(*(p for way in ways_of(e) for p in way))) for e in entries]
    reach = set(using)
    kept: list = []
    while touched := [(e, people) for e, people in left if people & reach]:
        left = [(e, people) for e, people in left if not people & reach]
        for entry, people in touched:
            kept.append(entry)
            reach |= people
    return sorted(kept, key=lambda e: e[0])


def _seat_it_would_fill(level: dict, uid: str) -> str | None:
    """The seat ``uid`` would sign on ``level`` as themselves. ``None`` for a
    target an ``all`` level has not taken on: escalating replaces the seats
    still open, so what the level needs after it is not what it needs now."""
    named = {str(x) for x in _stored_ids(level.get("approver_ids"))}
    return uid if uid in named or level.get("parallel_mode") != "all" else None


def segregation_conflicts(
    levels: Sequence[dict],
    ineligible: Collection[str],
    *,
    start: int = 0,
    seat_signers: Mapping[str, str] | None = None,
) -> list[dict]:
    """The chain levels (from ``start`` on) segregation of duties has made
    unclearable.

    A not-yet-approved seat held by someone the approval path refuses on this
    invoice (``ineligible`` — :func:`escalation_ineligible`) can never be
    filled by that person. Whether that strands the level depends on its mode
    (:func:`_level_satisfied`):

    - ``all`` — every id in ``approver_ids`` must approve, so one such seat
      strands the level (decisions §606).
    - ``any`` — ``required`` seats must be filled (:func:`filled_seats`), so
      the level is stranded when the seats that could still be filled number
      fewer than ``required`` (decisions §612). Those are the seats already
      filled, plus every named approver's seat whose holder ``ineligible`` does
      not refuse, whose authority has not signed another level of the chain
      and whom no later level needs (``advance_approval_chain`` refuses both,
      ``approval_level_reuse`` and ``approval_seat_needed_later``).
      A delegate adds no seat: they fill only the seat of a delegator who
      could fill it themselves (:func:`delegated_seat`, decisions §858), so
      who is out of office never changes the report and nobody's delegation
      is looked up. A level whose named approvers are too few with nobody
      refused is a configuration gap, not a segregation conflict, and is not
      reported.

    Either way an escalation can rescue it, so a level is reported only when
    no escalation could: no ``escalation_hours`` / ``escalation_to_user_ids``,
    or every target is ineligible, already holds a seat on the level, already
    approved another level, or is needed at a later one — the same filter :func:`apply_escalation`
    applies. (``all`` mode substitutes the targets for the unsigned seats;
    ``any`` mode adds them to the pool, so they count toward ``required``.)

    ``seat_signers`` (:func:`cfo_seat_signers`) takes out of those counts the
    seats the CFO gate leaves without a signer. A level short for that reason
    alone is not a segregation conflict: :func:`cfo_shortfalls` reports it.

    Each entry is ``{"level", "name", "blocked_user_ids"}``. The seat is never
    dropped from the requirement here or anywhere: that would weaken a
    two-signature control to one (decisions §606).
    """
    refused = {str(x) for x in ineligible}
    if not refused:
        return []
    conflicts: list[dict] = []
    for idx in range(max(start, 0), len(levels)):
        level = levels[idx]
        approved = filled_seats(level)
        blocked = [
            uid
            for uid in (str(x) for x in _stored_ids(level.get("approver_ids")))
            if uid not in approved and uid in refused
        ]
        if not blocked:
            continue
        if _can_clear(levels, idx, refused, seat_signers):
            continue
        conflicts.append(
            {
                "level": idx,
                "name": level.get("name") or f"Level {idx + 1}",
                "blocked_user_ids": blocked,
            }
        )
    return conflicts


def _can_clear(
    levels: Sequence[dict],
    idx: int,
    refused: Collection[str],
    seat_signers: Mapping[str, str] | None,
) -> bool:
    """Whether the people left could still clear level ``idx``, by themselves
    or through its escalation (:func:`_ways_to_clear`): nobody in ``refused``,
    nobody who signed another level, and nobody a later level cannot do without
    (decisions §885)."""
    level = levels[idx]
    cross_level = {uid for j, other in enumerate(levels) if j != idx for uid in signed_seats(other)}
    needed_later = {
        uid
        for uid in {str(x) for x in _stored_ids(level.get("approver_ids"))}
        | set(_escalation_targets(level))
        if later_level_needing(
            levels, idx, {uid}, refused, seat_signers, fills=_seat_it_would_fill(level, uid)
        )
        is not None
    }
    unavailable = {*refused, *cross_level, *needed_later}
    return bool(_ways_to_clear(level, unavailable, _required_count(level), seat_signers))


#: Why a level that names nobody is short of a CFO (``cfo_shortfalls``'s
#: ``open_level``): the workspace has no active CFO at all; it has, and enough,
#: and too few of them may sign this invoice's level (decisions §971); or fewer
#: people hold the role than the level needs signatures, whoever is involved in
#: the invoice (decisions §997).
OPEN_LEVEL_NO_CFO = "no_cfo"
OPEN_LEVEL_CFOS_REFUSED = "cfos_refused"
OPEN_LEVEL_TOO_FEW_CFOS = "too_few_cfos"


def cfo_shortfalls(
    levels: Sequence[dict],
    ineligible: Collection[str],
    seat_signers: Mapping[str, str] | None,
    *,
    start: int = 0,
    workspace_cfos: Collection[str] | None = None,
) -> list[dict]:
    """The chain levels (from ``start`` on) the CFO gate leaves unclearable
    (decisions §922): counted as :func:`segregation_conflicts` counts, the
    level cannot clear with ``seat_signers`` (:func:`cfo_seat_signers`) and
    could if any approver's signature counted. ``None``, no gate, reports
    nothing. A level short of approvers even then is not short of a CFO, and
    is not reported.

    A level that names nobody is open to every approver, which under the gate
    means to the workspace's active CFOs (``workspace_cfos``,
    :func:`workspace_active_cfos`). Not handed in (``None``), such a level
    counts as open to one. Handed in, the level, while it still waits for a
    signature, is counted against those of them the approval path would take
    there: not anyone in ``ineligible``, nobody who has signed, or been signed
    for, on any level of the chain (``approval_level_reuse``), and nobody a
    later level cannot do without (``approval_seat_needed_later``,
    :func:`later_level_needing`). With fewer of them than the signatures the
    level still needs, it is short (decisions §940, §971), and the entry says
    why under ``open_level``:
    :data:`OPEN_LEVEL_NO_CFO` when the workspace has none at all,
    :data:`OPEN_LEVEL_TOO_FEW_CFOS` when it has fewer than those signatures, and
    :data:`OPEN_LEVEL_CFOS_REFUSED` when it has enough and they cannot sign here.

    An open level with enough of them by itself is then counted together with
    the rest of the chain (:func:`_open_levels_short_together`, decisions §997):
    one person signs one level, so one CFO is not enough for two of them. The
    one that goes short is reported as ``OPEN_LEVEL_CFOS_REFUSED``: whoever
    could sign it signs another level.

    ``ineligible`` is who segregation refuses. With nobody in it the answer is
    whether the level is short of a CFO whoever entered the invoice.

    Each entry is ``{"level", "name", "blocked_user_ids"}``, the last being the
    unsigned named approvers whose seat no CFO can sign: nobody, for a level
    that names nobody."""
    if seat_signers is None:
        return []
    refused = {str(x) for x in ineligible}
    short: list[dict] = []
    first = max(start, 0)
    together: set[int] = set()
    if workspace_cfos is not None:
        together = _open_levels_short_together(levels, first, refused, workspace_cfos, seat_signers)
    for idx in range(first, len(levels)):
        level = levels[idx]
        if workspace_cfos is not None and names_nobody(level):
            reason = _open_level_shortfall(levels, idx, refused, workspace_cfos, seat_signers)
            if reason is None and idx in together:
                reason = OPEN_LEVEL_CFOS_REFUSED
            if reason is not None:
                short.append(
                    {
                        "level": idx,
                        "name": level.get("name") or f"Level {idx + 1}",
                        "blocked_user_ids": [],
                        "open_level": reason,
                    }
                )
            continue
        if _can_clear(levels, idx, refused, seat_signers) or not _can_clear(
            levels, idx, refused, None
        ):
            continue
        filled = filled_seats(level)
        named = dict.fromkeys(str(x) for x in _stored_ids(level.get("approver_ids")))
        short.append(
            {
                "level": idx,
                "name": level.get("name") or f"Level {idx + 1}",
                "blocked_user_ids": [
                    uid for uid in named if uid not in filled and uid not in seat_signers
                ],
            }
        )
    return short


def _open_level_need(
    levels: Sequence[dict],
    idx: int,
    refused: Collection[str],
    workspace_cfos: Collection[str],
    seat_signers: Mapping[str, str] | None,
) -> tuple[frozenset[str], int] | None:
    """The CFOs who could sign level ``idx``, which names nobody, and how many
    signatures it still waits for; ``None`` when it waits for none.

    An ``all`` level with nobody named waits for its one signature
    (:func:`advance_approval_chain` counts after it); an ``any`` level for
    ``required`` less the seats filled, read as :func:`_required_count` reads
    it, and for one when the count cannot be read: such a level never clears,
    and is reported only while nobody is left to sign it at all."""
    level = levels[idx]
    filled = filled_seats(level)
    waits = not filled or not _level_satisfied(level)
    if not _mode_is_readable(level) or not waits:
        return None
    signed = {uid for other in levels for uid in signed_seats(other)}
    free = frozenset(
        uid
        for uid in {str(x) for x in workspace_cfos} - set(refused) - signed
        if later_level_needing(
            levels, idx, {uid}, refused, seat_signers, fills=_seat_it_would_fill(level, uid)
        )
        is None
    )
    if level.get("parallel_mode") == "all":
        return free, 1
    return free, max((_required_count(level) or 1) - len(filled), 1)


def _open_level_shortfall(
    levels: Sequence[dict],
    idx: int,
    refused: Collection[str],
    workspace_cfos: Collection[str],
    seat_signers: Mapping[str, str] | None,
) -> str | None:
    """Why level ``idx``, which names nobody, cannot by itself get the CFO
    signatures it still waits for (:func:`_open_level_need`); ``None`` when it
    can, or waits for none (decisions §971).

    Too few CFOs is said only when it would be so with nobody refused: fewer
    people hold the role, leaving out who has signed this level, than it still
    needs (decisions §997)."""
    need = _open_level_need(levels, idx, refused, workspace_cfos, seat_signers)
    if need is None or len(need[0]) >= need[1]:
        return None
    cfos = {str(x) for x in workspace_cfos}
    if not cfos:
        return OPEN_LEVEL_NO_CFO
    if len(cfos - signed_seats(levels[idx])) < need[1]:
        return OPEN_LEVEL_TOO_FEW_CFOS
    return OPEN_LEVEL_CFOS_REFUSED


def _open_levels_short_together(
    levels: Sequence[dict],
    start: int,
    refused: Collection[str],
    workspace_cfos: Collection[str],
    seat_signers: Mapping[str, str] | None,
) -> set[int]:
    """The levels from ``start`` on that name nobody and that, although each has
    enough CFOs by itself, cannot get them once every other level has its own
    (:func:`_share_out`, decisions §997).

    The named levels are seated first, since they have fewer people to choose
    from, then the open ones in the chain's order, so the later of two open
    levels is the one reported. A level that cannot clear anyway, or whose
    count cannot be read, takes nobody from the others: only a shortage that is
    certain is reported. Past :data:`_MAX_CHOICES` what is still open is left to
    the count of each level by itself."""
    signed = {uid for level in levels for uid in signed_seats(level)}
    unavailable = {*refused, *signed}
    seated: list[tuple[int, list]] = []
    short: set[int] = set()
    tried = [0]
    indices = range(start, len(levels))
    try:
        for idx in indices:
            level = levels[idx]
            if names_nobody(level):
                continue
            ways = _ways_to_clear(level, unavailable, _exact_count(level), seat_signers)
            if _share_out([*seated, (idx, ways)], tried) is not None:
                seated.append((idx, ways))
        for idx in indices:
            level = levels[idx]
            if not names_nobody(level):
                continue
            if level.get("parallel_mode") != "all" and _exact_count(level) is None:
                continue
            need = _open_level_need(levels, idx, refused, workspace_cfos, seat_signers)
            if need is None or len(need[0]) < need[1]:
                continue
            entry = (idx, [[need[0]] * need[1]])
            if _share_out([*seated, entry], tried) is None:
                short.add(idx)
            else:
                seated.append(entry)
    except _TooManyChoices:
        pass
    return short


def names_nobody(level: Mapping) -> bool:
    """Whether ``level`` names no approver, and so is open to everyone who may
    approve (:func:`_ways_to_clear`)."""
    return not _stored_ids(level.get("approver_ids"))


def filled_seats(level: dict) -> set[str]:
    """The seats a level's recorded approvals fill, one per approval: the
    delegator a delegate signed for (``on_behalf_of``, decisions §858), else
    the signer. What a level counts, in both modes (:func:`_level_satisfied`),
    and what escalation keeps and the awaited seats leave out. A delegate's
    signature fills their delegator's seat, never their own beside it."""
    seats: set[str] = set()
    for a in level.get("approvals") or []:
        if not isinstance(a, dict):
            continue
        authority = a.get("on_behalf_of") or a.get("user_id")
        if authority:
            seats.add(str(authority))
    return seats


def signed_seats(level: dict) -> set[str]:
    """Everyone a level's recorded approvals implicate: each signer, plus the
    delegator a delegate signed for (``on_behalf_of``, decisions §858). Read
    for the cross-level rule — one person's authority signs one level of a
    chain, whether they sign or a delegate signs for them, and a delegate who
    signed here has signed here — and wherever "who has acted on this chain"
    is asked. Seat counting reads :func:`filled_seats`."""
    seats: set[str] = set()
    for a in level.get("approvals") or []:
        if not isinstance(a, dict):
            continue
        if a.get("user_id"):
            seats.add(str(a["user_id"]))
        if a.get("on_behalf_of"):
            seats.add(str(a["on_behalf_of"]))
    return seats


def _level_satisfied(level: dict) -> bool:
    """Counted in seats filled (:func:`filled_seats`): a seat is filled by its
    holder, or by their active delegate on their behalf (decisions §858), and
    a person and their delegate fill one seat between them. `any` mode:
    filled seats >= required. `all` mode: every listed approver's seat is
    filled. A level that says neither, or whose count is no number
    (:func:`_exact_count`), is never satisfied (decisions §997)."""
    if not _mode_is_readable(level):
        return False
    filled = filled_seats(level)
    if level.get("parallel_mode") == "all":
        return all(str(uid) in filled for uid in level.get("approver_ids", []))
    required = _exact_count(level)
    return required is not None and len(filled) >= required


def refuse_repeat_signature(level: dict, people: Collection[str]) -> None:
    """403 ``approval_level_reuse`` when a signature on ``level`` already holds
    the authority of one of ``people``, theirs or given for them: a level counts
    each person once, whatever seat they would fill next (decisions §858)."""
    if signed_seats(level) & set(people):
        _refuse_level_reuse()


def _refuse_level_reuse() -> NoReturn:
    raise HTTPException(
        status_code=status.HTTP_403_FORBIDDEN,
        detail=coded_refusal(
            APPROVAL_LEVEL_REUSE,
            "You already approved a level of this chain; a different approver is required.",
        ),
    )


def _refuse_seatless_delegate() -> NoReturn:
    """A stand-in with no seat left to fill (:func:`delegated_seat`)."""
    raise HTTPException(
        status_code=status.HTTP_403_FORBIDDEN,
        detail=coded_refusal(
            APPROVAL_NOT_NAMED_APPROVER, "You are not an authorized approver for this step."
        ),
    )


async def _refused_on(
    db: AsyncSession,
    invoice,
    approval_config: dict,
    receipt_recorder_ids: Collection[str] | None,
    inspection_recorder_ids: Collection[str] | None,
) -> set[str]:
    """:func:`escalation_ineligible` for ``invoice``, looking up a recorder set
    the caller does not hold (``None``)."""
    if approval_config.get("require_segregation", True) is not False:
        if receipt_recorder_ids is None:
            receipt_recorder_ids = await receipt_recorders(db, invoice)
        if inspection_recorder_ids is None:
            inspection_recorder_ids = await inspection_recorders(db, invoice)
    return escalation_ineligible(
        invoice, approval_config, receipt_recorder_ids or (), inspection_recorder_ids or ()
    )


async def refused_at_later_levels(
    db: AsyncSession,
    instance,
    invoice,
    approval_config: dict,
    *,
    receipt_recorder_ids: Collection[str] | None = None,
    inspection_recorder_ids: Collection[str] | None = None,
) -> set[str]:
    """The ``ineligible`` :func:`advance_approval_chain` takes: who segregation
    of duties refuses on ``invoice``. Looks nothing up when no level after the
    current one names anybody, since then nobody's seat can be needed there."""
    chain = get_chain_progress(instance) if instance is not None else {}
    levels = chain.get("levels") or []
    current = int(chain.get("current_level", 0) or 0)
    if not any(level.get("approver_ids") for level in levels[current + 1 :]):
        return set()
    return await _refused_on(
        db, invoice, approval_config, receipt_recorder_ids, inspection_recorder_ids
    )


async def delegated_seat(
    db: AsyncSession,
    instance,
    invoice,
    actor_id: uuid.UUID,
    approval_config: dict,
    *,
    receipt_recorder_ids: Collection[str] | None = None,
    inspection_recorder_ids: Collection[str] | None = None,
    approvers: ApproverLookup | None = None,
    seat_signers: Mapping[str, str] | None = None,
) -> str | None:
    """The named approver whose seat on the current chain level — ``all`` or
    ``any`` — ``actor_id``'s approval fills as their out-of-office delegate
    (decisions §858). ``None`` when the actor signs as themselves: the level
    names nobody, or names the actor. An actor who is on a level only as a
    stand-in and has no seat to fill is refused, 403
    ``approval_not_named_approver``: a signature that fills nothing would still
    make them an approver of the invoice (receiving and inspecting rules, the
    cross-level rule) while clearing no seat, and on an ``any`` level it would
    let a refused delegator's chosen stand-in, or a person and their own
    delegate, count twice. Read at the moment of approval, so the
    delegation must be in force now, in the invoice's workspace
    (:func:`active_delegates`, ``delegation.is_eligible_delegate``).

    One person, one signature per level:

    * an actor who holds their own seat on the level fills that seat only,
      never a delegator's beside it;
    * an actor who has already signed the level, or was signed for on it, fills
      nothing more, however they came by a second seat, and the seat of someone
      who has signed for another is not filled for them: a level counts each
      person once (:func:`refuse_repeat_signature`);
    * a delegator whose authority already signed another level of the chain
      (themselves or through a delegate) is not filled — the cross-level rule
      ``advance_approval_chain`` applies to the actor applies to the seat;
    * a delegator the approval path would refuse on this invoice
      (:func:`escalation_ineligible`: implicated, or a receipt or inspection
      recorder) is not filled: the delegator chose the delegate, so standing
      in would let a refused person route their own seat to someone of their
      choosing (decisions §606 keeps that seat for an escalation).

    When the actor stands in for several unsigned seats, the first in the
    level's configured order is filled, passing over a holder a later level
    needs (:func:`later_level_needing`), and one who could sign for themselves
    where another seat has nobody but the actor (the CFO gate), while there is
    another. The delegate's OWN segregation and limits are judged by the
    approval path as for any approver.

    ``receipt_recorder_ids`` / ``inspection_recorder_ids`` are the invoice's
    recorder sets when the caller already holds them; ``None`` looks them up,
    and only when there is a seat to judge.
    """
    chain = get_chain_progress(instance) if instance is not None else {}
    levels = chain.get("levels") or []
    current = int(chain.get("current_level", 0) or 0)
    if current >= len(levels):
        return None
    level = levels[current]
    approver_ids = [str(x) for x in (level.get("approver_ids") or [])]
    actor_str = str(actor_id)
    if not approver_ids or actor_str in approver_ids:
        refuse_repeat_signature(level, {actor_str})
        return None
    signed_here = signed_seats(level)
    if actor_str in signed_here:
        _refuse_seatless_delegate()
    cross_level = {
        uid for j, other in enumerate(levels) if j != current for uid in signed_seats(other)
    }
    refused = await _refused_on(
        db, invoice, approval_config, receipt_recorder_ids, inspection_recorder_ids
    )
    open_seats = [
        uid
        for uid in approver_ids
        if uid not in signed_here and uid not in cross_level and uid not in refused
    ]
    if not open_seats:
        _refuse_seatless_delegate()
    org = getattr(invoice, "organization_id", None)
    found = (
        await approvers.delegates(open_seats, org)
        if approvers is not None
        else await active_delegates(open_seats, org)
    )
    stands_in_for = [uid for uid in open_seats if found.get(uid) == actor_str]
    spare = [
        uid
        for uid in stands_in_for
        # Prefer a seat whose holder no later level needs (decisions §885)...
        if later_level_needing(levels, current, {actor_str, uid}, refused, seat_signers, fills=uid)
        is None
    ]
    # ... and that leaves this level able to clear.
    unavailable = refused | cross_level | {actor_str}
    for uid in spare:
        if _clears_after(level, uid, unavailable, seat_signers):
            return uid
    if stands_in_for:
        return (spare or stands_in_for)[0]
    _refuse_seatless_delegate()


def advance_approval_chain(
    instance: WorkflowInstance,
    actor_id: uuid.UUID,
    *,
    on_behalf_of: str | None = None,
    ineligible: Collection[str] = (),
    seat_signers: Mapping[str, str] | None = None,
) -> bool:
    """Record an approval and advance the chain.

    Refuses, writing nothing, an actor whose authority already signed any level
    (``approval_level_reuse``) and a signature that would use up a seat a later
    level cannot clear without (``approval_seat_needed_later``,
    :func:`later_level_needing`). ``ineligible`` is who segregation refuses on
    the invoice (:func:`refused_at_later_levels`): they can fill no later seat.
    ``seat_signers`` is :func:`later_seat_signers`.

    ``on_behalf_of`` is the delegator whose seat this approval fills
    (:func:`delegated_seat`, decisions §858); it is recorded beside the
    signer's own id, never in place of it.

    Returns True if the chain is fully complete (all levels satisfied).
    Returns False if more approvals are needed.
    """
    # Deep-copy so the nested approval/level mutations below reassign a value
    # that genuinely differs from SQLAlchemy's dirty-check baseline — see the
    # note in apply_escalation. Recording an approval mutates nested JSONB, and
    # this must persist even when nothing else on the instance changed.
    state = copy.deepcopy(instance.state_data or {})
    chain_state = chain_state_of(state)
    if not chain_state:
        return True  # no chain configured, treat as complete

    levels = chain_state.get("levels", [])
    current_idx = chain_state.get("current_level", 0)

    if current_idx >= len(levels):
        return True  # already past all levels

    current_level = levels[current_idx]
    now_iso = datetime.now(UTC).isoformat()

    # Segregation across levels. A multi-level chain exists precisely to require
    # DISTINCT sign-offs at each tier (e.g. manager -> director -> CFO). Without
    # this guard, one approver who satisfied an earlier level could keep
    # approving and single-handedly clear every remaining level — collapsing the
    # whole chain to one person and defeating the control. (`check_segregation`
    # only blocks the uploader; it says nothing about reuse across levels.) An
    # approver who already acted on a different level is refused here.
    actor_str = str(actor_id)
    for idx, lvl in enumerate(levels):
        if idx == current_idx:
            continue
        # `signed_seats`: a seat a delegate filled for this actor counts as
        # their signature on that level (decisions §858).
        if actor_str in signed_seats(lvl):
            _refuse_level_reuse()

    # Nor twice on this level: it counts each person once.
    signers = {actor_str, *([str(on_behalf_of)] if on_behalf_of else [])}
    refuse_repeat_signature(current_level, signers)

    # A signature here cannot be given again at a later level, and only a recall
    # takes it back: refuse it while someone else can still sign this level,
    # rather than let the later one wait for nobody (decisions §885).
    needed_at = later_level_needing(
        levels,
        current_idx,
        signers,
        ineligible,
        seat_signers,
        fills=str(on_behalf_of) if on_behalf_of else actor_str,
    )
    if needed_at is not None:
        name = str(levels[needed_at].get("name") or f"Level {needed_at + 1}")
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=coded_refusal(
                APPROVAL_SEAT_NEEDED_LATER,
                f"Approving here would leave the later level \u201c{name}\u201d without enough "
                "approvers, because one person can approve only one level of this chain. "
                "Someone else has to approve this level. If nobody else can, reject the "
                "invoice and have it entered again after the levels are changed in the "
                "workflow definition.",
                level=name,
            ),
        )

    # Record this approval
    approval = {"user_id": str(actor_id), "at": now_iso}
    if on_behalf_of:
        approval["on_behalf_of"] = str(on_behalf_of)
    current_level["approvals"].append(approval)

    # Check if current level is satisfied
    if _level_satisfied(current_level):
        chain_state["current_level"] = current_idx + 1

        if chain_state["current_level"] >= len(levels):
            instance.state_data = state
            return True

        # Stamp entry time on the newly-active level so the sweeper has a
        # clock to read.
        next_level = levels[chain_state["current_level"]]
        next_level["entered_at"] = now_iso

    instance.state_data = state
    return False


async def refuse_before_escalation(
    db: AsyncSession,
    instance,
    invoice,
    actor_id: uuid.UUID,
    approval_config: dict,
    *,
    on_behalf_of: str | None,
    seat_signers: Mapping[str, str] | None,
    receipt_recorder_ids: Collection[str] | None = None,
    inspection_recorder_ids: Collection[str] | None = None,
    approvers: ApproverLookup | None = None,
) -> None:
    """403 ``approval_wait_for_escalation`` when signing the current level now
    would leave it impossible to clear, and waiting for its escalation would
    not (decisions §922).

    It happens when a seat on the level has nobody left to sign it, and the
    escalation that would replace the seat rests on this same person: as its
    target, or as whoever signs for the target. A level counts each person once,
    so a signature on another seat leaves the escalation nobody to bring in.

    Refused only when both halves are certain. The level cannot clear after the
    signature even counting every escalation target (:func:`_clears_after`); and
    the sweep's own step (:func:`apply_escalation`), run on a copy, takes
    somebody on, after which this level and every later one can clear with each
    person signing once. Anything short of that leaves the signature to
    :func:`advance_approval_chain`, whose own refusals also come first. The
    caller answers for the sweep itself: that it runs, and that it will find
    this chain (``review._escalation_will_come``). Writes nothing.
    """
    levels, current = started_chain(instance)
    if current >= len(levels):
        return
    level = levels[current]
    if not _stored_ids(level.get("approver_ids")) or not _escalation_targets(level):
        return
    signers = {str(actor_id), *([str(on_behalf_of)] if on_behalf_of else [])}
    if any(signers & signed_seats(other) for other in levels):
        return
    organization_id = getattr(invoice, "organization_id", None)
    lookup = approvers if approvers is not None else ApproverLookup()
    here = seat_signers
    if here is None:
        here = await seat_signers_today(level, organization_id, lookup)
    refused = await _refused_on(
        db, invoice, approval_config, receipt_recorder_ids, inspection_recorder_ids
    )
    seat = str(on_behalf_of) if on_behalf_of else str(actor_id)
    spent = refused | {uid for other in levels for uid in signed_seats(other)}
    if _clears_after(level, seat, spent | signers, here):
        return
    if later_level_needing(levels, current, signers, refused, seat_signers, fills=seat) is not None:
        return

    waited = SimpleNamespace(state_data=instance.state_data)
    gone = await targets_who_cannot_sign(instance, organization_id, lookup)
    try:
        if not apply_escalation(
            waited,
            now=datetime.max.replace(tzinfo=UTC),
            ineligible=refused | gone,
            seat_signers=seat_signers,
        ):
            return
        after, _ = started_chain(waited)
        needs = [
            (
                idx,
                _ways_to_clear(
                    after[idx],
                    spent,
                    _exact_count(after[idx]),
                    here if idx == current else seat_signers,
                ),
            )
            for idx in range(current, len(after))
        ]
        if _share_out(needs) is None:
            return
    except (TypeError, ValueError, OverflowError, _TooManyChoices):
        # Hours or a start time the sweep cannot read either, or too many
        # choices to try them all: not certain, so not refused.
        return
    name = str(level.get("name") or f"Level {current + 1}")
    raise HTTPException(
        status_code=status.HTTP_403_FORBIDDEN,
        detail=coded_refusal(
            APPROVAL_WAIT_FOR_ESCALATION,
            f"Do not approve \u201c{name}\u201d yet. Another approver's place on this level "
            "can only be filled once the level escalates, and the escalation will need your "
            "approval. One person can approve a level only once, so approving now would leave "
            "it with too few approvers. Wait until the level has escalated, then approve.",
            level=name,
        ),
    )


# ------------------------------------------------------------------
# Escalation
# ------------------------------------------------------------------


def apply_escalation(
    instance: WorkflowInstance,
    *,
    now: datetime | None = None,
    ineligible: Collection[str] = (),
    seat_signers: Mapping[str, str] | None = None,
) -> bool:
    """If the current level has been stale longer than its escalation_hours,
    unblock it with `escalation_to_user_ids` and record an escalation event.
    Returns True if the instance was mutated.

    `any` mode: the escalation targets are ADDED to `approver_ids` — a new
    eligible approver who can independently clear the level's `required`
    count, unaffected by whether the original approvers ever act.

    `all` mode: every id in `approver_ids` must approve, so simply appending
    would make an already-stuck level need MORE sign-offs than before —
    the opposite of "unblock" (issue #128). Instead, every approver who
    hasn't yet approved is SUBSTITUTED with the escalation targets (approvers
    who already signed off are kept — their approval still counts); the
    level's requirement shrinks to "already-approved + escalation targets"
    rather than growing to "everyone, plus the escalation targets too".

    An **unrestricted** level (empty `approver_ids`) is a no-op in BOTH modes.
    `check_level_approver` treats an empty allow-list as "any actor who cleared
    the endpoint's RBAC gate may approve", so the escalation targets are
    already eligible and there is nothing to add. Writing them in would turn
    `[]` into `[target…]` — *narrowing* an open level to those users alone and
    403-ing the entire AP team that could approve it a moment earlier. That is
    the same inversion issue #128 fixed for `all` mode, arriving through the
    empty-list case instead; an escalation must never shrink who may approve.
    (Such a level is never eligibility-blocked in the first place: `any` mode
    counts distinct approvals without consulting `approver_ids`, and `all` mode
    over an empty list is satisfied by the first approval.)

    **A target who could not approve is never added.** Three refusals apply at
    approval time: segregation of duties (``check_segregation`` — the caller
    passes the payable's implicated actors as ``ineligible``, see
    :func:`escalation_ineligible`) and the two cross-level guards in
    :func:`advance_approval_chain` (anyone who already approved a *different*
    level, and anyone a later level cannot clear without,
    :func:`later_level_needing`; both read here off the chain itself). Nor is
    anyone who has signed this level or was signed for on it, since it counts
    each person once (:func:`refuse_repeat_signature`). Nor is
    one whose signature the CFO gate would refuse (``seat_signers``,
    :func:`cfo_seat_signers`). In `all` mode every target taken on must then
    sign, so each is judged together with those already taken on, in the
    configured order: a later level that can spare either of two people, but
    not both, gets one of them back. Adding such a person widened
    nothing in `any` mode — and notified them to approve something they would
    be refused — while in `all` mode it SUBSTITUTED them in as a required
    approver, turning a stuck level into one nobody could ever clear; the
    idempotency below then meant the sweep never tried again. When every
    target is ineligible the escalation is a no-op.

    Idempotent — once a level is escalated to a given user set, re-running
    is a no-op."""
    now = now or datetime.now(UTC)
    # Deep-copy, not shallow: the escalation mutates objects *nested* inside
    # the JSONB (a level's approver_ids / escalations). A shallow copy shares
    # those nested objects with the value SQLAlchemy loaded, so the in-place
    # mutation also changes its dirty-check baseline — the reassignment then
    # looks value-equal and the UPDATE is skipped. The sweeper changes nothing
    # else on the instance to drag the column along, so the escalation would
    # silently never persist. A deep copy keeps the baseline pristine so the
    # commit actually writes the change.
    state = copy.deepcopy(instance.state_data or {})
    chain_state = chain_state_of(state)
    if not chain_state:
        return False
    levels = chain_state.get("levels", [])
    current_idx = chain_state.get("current_level", 0)
    if current_idx >= len(levels):
        return False
    level = levels[current_idx]
    if not _mode_is_readable(level):
        # Nobody can approve it, whoever is added (decisions §885).
        return False
    hours = level.get("escalation_hours")
    targets = level.get("escalation_to_user_ids") or []
    entered_at = level.get("entered_at")
    if not hours or not targets or not entered_at:
        return False
    try:
        entered_dt = datetime.fromisoformat(entered_at)
    except ValueError:
        return False
    age = now - entered_dt
    if age < timedelta(hours=hours):
        return False

    approver_ids = level.get("approver_ids") or []
    if not approver_ids:
        # Unrestricted level — see the docstring. Everyone the RBAC gate admits
        # can already approve it, so escalating can only take eligibility away.
        return False

    existing = set(approver_ids)
    refused = {str(uid) for uid in ineligible}
    for any_level in levels:
        refused.update(signed_seats(any_level))
    all_must_sign = level.get("parallel_mode") == "all"

    def taken_on(uid: str, beside: set[str]) -> set[str] | None:
        """Everyone ``uid``'s signature would use up together with ``beside``;
        ``None`` for somebody the approval would refuse."""
        signer = _signer_of(uid, refused, seat_signers)
        if signer is None or signer in beside:
            return None
        signing = beside | {uid, signer}
        fills = _seat_it_would_fill(level, uid)
        needed_at = later_level_needing(
            levels, current_idx, signing, refused, seat_signers, fills=fills
        )
        return signing if needed_at is None else None

    open_seats = {str(uid) for uid in approver_ids} - filled_seats(level)
    if (
        all_must_sign
        and open_seats <= {str(uid) for uid in targets}
        and all(taken_on(uid, set()) for uid in open_seats)
    ):
        # The targets who could be taken on hold the seats already. Another
        # round would hand them to a target left out for a later level, and the
        # round after that would hand them back.
        return False
    new_targets: list = []
    joint: set[str] = set()
    for uid in targets:
        if uid in existing or uid in new_targets:
            continue
        signing = taken_on(str(uid), joint)
        if signing is None:
            continue
        new_targets.append(uid)
        if all_must_sign:
            joint = signing
    if not new_targets:
        # Already escalated to these users (idempotent), or every remaining
        # target is someone the approval path would refuse.
        return False

    if level.get("parallel_mode") == "all":
        # Substitute every NOT-YET-APPROVED approver with the escalation
        # targets, rather than appending on top of the existing requirement.
        # An 'all' level needing {A, B} must not become {A, B, C} (harder to
        # clear if B is genuinely unavailable) — it becomes {A, C} once A has
        # already approved, so C alone can now clear the level.
        # A seat a delegate filled is signed (decisions §858): kept, not
        # substituted.
        approved_ids = filled_seats(level)
        kept = [uid for uid in level.get("approver_ids", []) if str(uid) in approved_ids]
        level["approver_ids"] = kept + [uid for uid in new_targets if uid not in kept]
    else:
        # Append, preserving the configured order. `list(set | set)` produced a
        # PYTHONHASHSEED-dependent ordering, so the same escalation rewrote the
        # JSONB differently run to run — noise in an audit-visible column.
        level["approver_ids"] = approver_ids + new_targets
    level.setdefault("escalations", []).append(
        {
            "at": now.isoformat(),
            "added_user_ids": new_targets,
            "after_hours": hours,
        }
    )
    instance.state_data = state
    return True

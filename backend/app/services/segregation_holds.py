"""Open records that still need a person's account id to stay what it is
(``docs/decisions.md`` §754).

Every segregation-of-duties rule in a workspace compares the ACTING account's
id with an id an earlier act left on a row: who uploaded an invoice, who
counted a delivery in, who raised a flag, who created a payment run. That only
works while one person keeps one id. Two acts break it:

* deleting a member whose account only this workspace uses deletes the account
  row (``api/admin._delete_member``);
* erasing such a member, or the person deleting their own account, tombstones
  it for good (``services/privacy_erasure.erase_user``).

Either way, adding the same address again creates a NEW account id, which
appears in none of those sets, so the person could approve the invoice they
uploaded. This module answers the one question both acts ask first: **does any
record still open name this person in a set a second person must act
against?** While one does, the delete and the erasure are refused; the
workspace deactivates the member instead (which keeps the id and ends access
at once) and the erasure goes through when the records are settled.

**Every set is read through the function that owns it**, never by restating
its columns, so a member added to a set is covered here the day it is added:
``approval_chain.implicated_actors`` / ``approver_ids`` /
``recorded_receipts_by_invoice`` / ``recorded_inspections_by_invoice`` for an
invoice, ``exception_lifecycle.segregation_refusal`` for a flag,
``payment_controls.run_segregation_violated`` for a payment run, and so on
(:data:`CONSULTED`). ``tests/test_segregation_holds_guard.py`` fails when a
segregation refusal code or a person-naming tenant column exists that this
module has not been told about.

**"Open" is derived from each record's own state machine**, not listed: an
invoice is open in every status that is not settled
(:data:`LIVE_INVOICE_STATUSES`), a requisition in every status its approval is
still reachable from, a payment run while any segregated action on it is.

**Opt-outs are not read.** A workspace can switch a segregation rule off
(``require_segregation: false`` on an approval step,
``settings.exceptions.require_segregation``,
``settings.payments.require_run_segregation``) and switch it back on the next
day; the id has to be there when it does.

The same pass counts the in-flight work that would be stranded rather than
freed (an invoice or approval step assigned to the person, a named-approver
seat on an invoice still awaiting approval, an active workflow that names
them), which ``DELETE /api/admin/users/{id}`` always refused and erasure did
not.

**A standing reference holds while its owning row is live.** Some ids are
not yet on any open record but will be stamped onto the next one a live row
produces: a recurring template stamps its author and material editors onto
every invoice it generates, and an intake request carries its requester and
editors onto the requisition it is converted to. Those hold for as long as
the template can still generate (it has not been ended) and the intake can
still be converted, and not a day longer: ending or deleting the template, or
converting, cancelling or deleting the intake, releases the person
(``docs/decisions.md`` §767).

Reads only, on its own short session on the workspace's database: it is
called before a destructive act and must neither see nor disturb the caller's
open transaction. The invoice pass is batched; the other passes read only
rows in a pending state (open flags, unfinished runs, undecided requests),
which a workspace holds few of. An erasure calls it while it holds the
account's row lock, so the lock is held for the length of the scan.
"""

from __future__ import annotations

import uuid
from collections import Counter
from collections.abc import Collection, Iterable, Mapping
from types import SimpleNamespace

from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from sqlalchemy.orm import selectinload

from app.database import get_tenant_engine
from app.models.invoice_status import OPEN_AP_STATUSES, SETTLED_STATUSES, InvoiceStatus

#: An invoice a decision or a payment can still be made on: every status that
#: is not settled. ``paid`` is settled though not terminal (a void takes it
#: back to ``approved``); that edge is the one way back in, pinned by the
#: guard test and recorded in ``docs/known-issues.md``. ``rejected`` is open:
#: it is resubmitted from there, and nothing marks a rejection as final, so
#: the way out for a rejected invoice nobody wants is to delete it.
LIVE_INVOICE_STATUSES: frozenset[InvoiceStatus] = frozenset(InvoiceStatus) - frozenset(
    SETTLED_STATUSES
)

#: Where a named-approver seat can still strand the invoice: before an
#: approval has been given and stuck (a recalled approval is back in
#: ``ready_for_review``). Once approved, the seat has been used.
AWAITING_APPROVAL_STATUSES: frozenset[InvoiceStatus] = LIVE_INVOICE_STATUSES - frozenset(
    OPEN_AP_STATUSES
)

# The kinds a refusal reports, each with a count. Names a client can state in
# the reader's language; never an id, a number or another person.
#: Unpaid invoices the person entered, changed, approved or cleared a hold on.
KIND_OPEN_INVOICES = "open_invoices"
#: Goods receipts they recorded that an open invoice is billed against (one
#: they did not otherwise shape), or on an order not yet invoiced. The name
#: predates the split (``docs/decisions.md`` §843): it once counted quality
#: inspections too, and once counted invoices rather than receipts, and a
#: deferred erasure stored under it still reads as goods receipts.
KIND_OPEN_RECEIVING = "open_receiving"
#: Quality inspections they recorded on the same goods.
KIND_OPEN_QUALITY_INSPECTIONS = "open_quality_inspections"
#: Open payment holds their own action raised.
KIND_OPEN_EXCEPTIONS = "open_exceptions"
#: Invoices waiting on them: assigned to them, or a named approver seat on an
#: invoice awaiting approval. The name predates the split
#: (``docs/decisions.md`` §835): it once counted open approval steps too.
KIND_OPEN_APPROVALS = "open_approvals"
#: Invoices with an approval step not yet completed that is, or was before an
#: escalation, assigned to them: one per invoice, however many steps it holds
#: (``docs/decisions.md`` §852). A deferred erasure stored before then counted
#: steps, not invoices.
KIND_OPEN_APPROVAL_STEPS = "open_approval_steps"
#: Approval workflows that name them, themselves or in an experiment on them.
KIND_WORKFLOW_APPROVER = "workflow_approver"
#: Payment runs they created that are not finished.
KIND_OPEN_PAYMENT_RUNS = "open_payment_runs"
#: Submitted expense reports they own or keyed a line of, awaiting a decision.
#: The name predates the split (``docs/decisions.md`` §835): it once counted
#: pre-approval requests too, and a deferred erasure stored under it still
#: reads as expense reports.
KIND_OPEN_EXPENSES = "open_expenses"
#: Their expense pre-approval requests awaiting a decision.
KIND_OPEN_EXPENSE_PREAPPROVALS = "open_expense_preapprovals"
#: Purchase requisitions they requested or edited, not yet approved.
KIND_OPEN_REQUISITIONS = "open_requisitions"
#: Vendor bank or tax changes awaiting a second person that they staged
#: (themselves, or through a portal login they provisioned).
KIND_OPEN_VENDOR_CHANGES = "open_vendor_changes"
#: Sanctions reviews awaiting a second person, and blocked vendors whose match
#: they adjudicated. The name predates two splits (``docs/decisions.md`` §827,
#: §835): a deferred erasure stored before them may hold bank changes or
#: portal logins inside this count.
KIND_OPEN_VENDOR_REVIEWS = "open_vendor_reviews"
#: Working supplier-portal logins they provisioned.
KIND_OPEN_PORTAL_LOGINS = "open_portal_logins"
#: Recurring invoice templates they created or materially edited that can
#: still generate an invoice (not ended).
KIND_RECURRING_TEMPLATES = "recurring_templates"
#: Intake requests they raised or edited that can still become a requisition.
KIND_OPEN_INTAKE_REQUESTS = "open_intake_requests"

#: Reporting order.
KINDS: tuple[str, ...] = (
    KIND_OPEN_INVOICES,
    KIND_OPEN_RECEIVING,
    KIND_OPEN_QUALITY_INSPECTIONS,
    KIND_OPEN_EXCEPTIONS,
    KIND_OPEN_APPROVALS,
    KIND_OPEN_APPROVAL_STEPS,
    KIND_WORKFLOW_APPROVER,
    KIND_OPEN_PAYMENT_RUNS,
    KIND_OPEN_EXPENSES,
    KIND_OPEN_EXPENSE_PREAPPROVALS,
    KIND_OPEN_REQUISITIONS,
    KIND_OPEN_VENDOR_CHANGES,
    KIND_OPEN_VENDOR_REVIEWS,
    KIND_OPEN_PORTAL_LOGINS,
    KIND_RECURRING_TEMPLATES,
    KIND_OPEN_INTAKE_REQUESTS,
)

#: The owner of each set this module reads, as ``module:attribute`` under
#: ``app``. The guard test resolves every entry (a rename fails there) and
#: checks this module's source really calls it.
CONSULTED: tuple[str, ...] = (
    "services.approval_chain:implicated_actors",
    "services.approval_chain:approver_ids",
    "services.approval_chain:recorded_receipts_by_invoice",
    "services.approval_chain:recorded_inspections_by_invoice",
    "services.approval_chain:_invoice_po_ids",
    "services.exception_lifecycle:segregation_refusal",
    "services.exception_lifecycle:segregation_applies",
    "services.payment_controls:run_segregation_violated",
    "services.expense_controls:report_segregation_refusal",
    "services.approval_chain:violates_segregation",
    "services.procurement_controls:requisition_approve_refusal",
    "services.vendor_change_controls:change_request_approve_refusal",
    "services.sanctions_adjudication:segregation_actors",
    "services.sanctions_adjudication:unblock_refusal",
    "services.recurring_invoices:implicated_actor_ids",
)

#: Rows per batch of the invoice pass.
_BATCH = 500

#: A payment run nothing more can be done on. Every other status is open:
#: never dispatched (approve, execute, record outside, export), mid-flight
#: (resume), `submitted` with a leg still in flight (a leg that then fails makes
#: the run `partial`, where its creator is refused the retry), `partial` and
#: `failed` (retry), `exported` (record outside, regenerate).
FINISHED_RUN_STATUSES: frozenset[str] = frozenset({"completed", "cancelled"})


def _reaching(graph: Mapping, target) -> frozenset:
    """Every state of ``graph`` (state -> successors) ``target`` is reachable
    from, ``target`` itself excluded."""
    found: set = set()
    grew = True
    while grew:
        grew = False
        for state, successors in graph.items():
            if state in found or state == target:
                continue
            if target in successors or found & set(successors):
                found.add(state)
                grew = True
    return frozenset(found)


def _mentions(node: object, wanted: Collection[str], *, skip: Collection[str] = ()) -> set[str]:
    """The ids of ``wanted`` that appear as a string anywhere inside a JSON
    value, ignoring the keys in ``skip``."""
    found: set[str] = set()
    if isinstance(node, str):
        if node in wanted:
            found.add(node)
    elif isinstance(node, Mapping):
        for key, value in node.items():
            if key not in skip:
                found |= _mentions(value, wanted, skip=skip)
    elif isinstance(node, (list, tuple)):
        for value in node:
            found |= _mentions(value, wanted, skip=skip)
    return found


class _Tally:
    """Counts per person, per kind."""

    def __init__(self, user_ids: Iterable[uuid.UUID]) -> None:
        self.ids: dict[str, uuid.UUID] = {str(u): u for u in user_ids}
        self.counts: dict[uuid.UUID, Counter[str]] = {u: Counter() for u in self.ids.values()}
        #: The rows counted, per person and kind, where the pass names one:
        #: the set a list's ``held_by=`` filter shows (:func:`open_record_ids`).
        self.records: dict[uuid.UUID, dict[str, set[uuid.UUID]]] = {
            u: {} for u in self.ids.values()
        }

    def add(self, user_id: object, kind: str, *, record: uuid.UUID | None = None) -> None:
        """Count one row. A row named by ``record`` is counted once however
        many times a pass reaches it (a receipt on an order two open invoices
        bill), so a kind's count is always the length of its list."""
        person = self.ids.get(str(user_id))
        if person is None:
            return
        if record is not None:
            seen = self.records[person].setdefault(kind, set())
            if record in seen:
                return
            seen.add(record)
        self.counts[person][kind] += 1

    def result(self) -> dict[uuid.UUID, dict[str, int]]:
        return {
            person: {kind: counts[kind] for kind in KINDS if counts[kind]}
            for person, counts in self.counts.items()
        }


async def _invoices(session: AsyncSession, tally: _Tally) -> set[uuid.UUID]:
    """Every open invoice, in batches: who shaped or approved it, who cleared
    a hold on it, who recorded the goods it is billed against, who it is
    assigned to and who holds a named seat on it. Returns the purchase orders
    those invoices are billed against, which :func:`_goods_not_yet_invoiced`
    leaves alone so nothing is counted twice."""
    from app.models.exception import Exception as APException
    from app.models.invoice import Invoice
    from app.models.workflow import WorkflowInstance
    from app.services.approval_chain import (
        _invoice_po_ids,
        approver_ids,
        chain_state_of,
        implicated_actors,
        recorded_inspections_by_invoice,
        recorded_receipts_by_invoice,
    )
    from app.services.exception_lifecycle import CLEARING_ACTIONS, RESOLUTION_STATUSES
    from app.services.payment_gates import PAYMENT_BLOCKING_EXCEPTION_TYPES

    wanted = set(tally.ids)
    cleared = [RESOLUTION_STATUSES[verb] for verb in CLEARING_ACTIONS]
    billed_pos: set[uuid.UUID] = set()
    after: uuid.UUID | None = None
    while True:
        stmt = (
            select(Invoice)
            .where(Invoice.status.in_(LIVE_INVOICE_STATUSES))
            .order_by(Invoice.id)
            .limit(_BATCH)
        )
        if after is not None:
            stmt = stmt.where(Invoice.id > after)
        invoices = (await session.execute(stmt)).scalars().all()
        if not invoices:
            return billed_pos
        ids = [inv.id for inv in invoices]
        # The approval door's own lookup of which orders an invoice names.
        for po_ids in (await _invoice_po_ids(session, invoices)).values():
            billed_pos |= po_ids
        instances = {
            row.invoice_id: row
            for row in (
                await session.execute(
                    select(WorkflowInstance).where(WorkflowInstance.invoice_id.in_(ids))
                )
            ).scalars()
        }
        receipts = await recorded_receipts_by_invoice(session, invoices)
        inspections = await recorded_inspections_by_invoice(session, invoices)
        # A hold someone cleared stays cleared only while its decider is
        # independent of the invoice (`exception_lifecycle.clearance_stands`
        # re-asks with `decided_by_user_id`), so the decider's id is part of
        # what the invoice's payment rests on.
        deciders: dict[uuid.UUID, set[str]] = {}
        for invoice_id, decider in (
            await session.execute(
                select(APException.invoice_id, APException.decided_by_user_id).where(
                    APException.invoice_id.in_(ids),
                    APException.status.in_(cleared),
                    APException.exception_type.in_(PAYMENT_BLOCKING_EXCEPTION_TYPES),
                    APException.decided_by_user_id.in_(list(tally.ids.values())),
                )
            )
        ).all():
            deciders.setdefault(invoice_id, set()).add(str(decider))

        for inv in invoices:
            instance = instances.get(inv.id)
            shaped = (
                implicated_actors(inv) | approver_ids(inv, instance) | deciders.get(inv.id, set())
            )
            for person in wanted & shaped:
                tally.add(person, KIND_OPEN_INVOICES, record=inv.id)
            # The goods behind an invoice the person did not otherwise shape:
            # one count per receipt or inspection, not per invoice, so the
            # list is the records (decisions §843). Shaped, the invoice count
            # already holds them and settling it frees both.
            for person, recorded in receipts[inv.id].items():
                if person in wanted and person not in shaped:
                    for gr_id in recorded:
                        tally.add(person, KIND_OPEN_RECEIVING, record=gr_id)
            for person, recorded in inspections[inv.id].items():
                if person in wanted and person not in shaped:
                    for qi_id in recorded:
                        tally.add(person, KIND_OPEN_QUALITY_INSPECTIONS, record=qi_id)

            waiting: set[str] = set()
            if inv.assigned_to_id is not None and str(inv.assigned_to_id) in wanted:
                waiting.add(str(inv.assigned_to_id))
            if instance is not None and inv.status in AWAITING_APPROVAL_STATUSES:
                # A seat: named on the frozen approval step, or on a level of
                # the chain built from it. The approvals already given are the
                # approver set above, not a seat.
                waiting |= _mentions(instance.steps_config_snapshot, wanted)
                waiting |= _mentions(
                    chain_state_of(instance.state_data), wanted, skip=("approvals", "escalations")
                )
            for person in waiting:
                tally.add(person, KIND_OPEN_APPROVALS, record=inv.id)
        after = ids[-1]
        session.expunge_all()


async def _goods_not_yet_invoiced(
    session: AsyncSession, tally: _Tally, billed_pos: set[uuid.UUID]
) -> None:
    """A delivery counted in, or an inspection typed in, on an order whose
    invoice has not arrived yet. Receiving comes before invoicing in the
    ordinary three-way order, and the invoice that follows is refused to
    whoever recorded the goods (``approval_chain.receipt_recorders_by_invoice``
    / ``inspection_recorders_by_invoice``), so the recorder's id is waited on
    from the receipt, not only from the invoice.

    The same rows those two functions read (hand-entered, a named recorder, a
    receipt not cancelled), on an order that can still be billed: not
    cancelled, voided or closed. An order an open invoice already names was
    counted with that invoice."""
    from sqlalchemy import func, or_

    from app.models.procurement import (
        DEAD_PO_STATUSES,
        GR_SOURCE_MANUAL,
        UNISSUED_PO_STATUS,
        GoodsReceipt,
        PurchaseOrder,
    )
    from app.models.quality_inspection import INSPECTION_SOURCE_MANUAL, QualityInspection
    from app.services.po_matching import CANCELLED_GR_STATUSES

    people = list(tally.ids.values())
    # An order the ERP has not issued yet can still be issued and billed.
    over = set(DEAD_PO_STATUSES) - {UNISSUED_PO_STATUS}
    billable = select(PurchaseOrder.id).where(PurchaseOrder.status.notin_(over))
    live_receipt = func.lower(func.coalesce(GoodsReceipt.status, "")).notin_(CANCELLED_GR_STATUSES)

    receipts = (
        await session.execute(
            select(GoodsReceipt.id, GoodsReceipt.po_id, GoodsReceipt.recorded_by_user_id).where(
                GoodsReceipt.source == GR_SOURCE_MANUAL,
                GoodsReceipt.recorded_by_user_id.in_(people),
                live_receipt,
                GoodsReceipt.po_id.in_(billable),
            )
        )
    ).all()
    on_live_receipt = select(GoodsReceipt.id).where(live_receipt, GoodsReceipt.po_id.in_(billable))
    inspections = (
        await session.execute(
            select(
                QualityInspection.id,
                func.coalesce(QualityInspection.po_id, GoodsReceipt.po_id),
                QualityInspection.recorded_by_user_id,
            )
            .outerjoin(GoodsReceipt, GoodsReceipt.id == QualityInspection.gr_id)
            .where(
                QualityInspection.source == INSPECTION_SOURCE_MANUAL,
                QualityInspection.recorded_by_user_id.in_(people),
                or_(
                    QualityInspection.gr_id.in_(on_live_receipt),
                    QualityInspection.gr_id.is_(None) & QualityInspection.po_id.in_(billable),
                ),
            )
        )
    ).all()
    for gr_id, po_id, recorder in receipts:
        if po_id not in billed_pos:
            tally.add(recorder, KIND_OPEN_RECEIVING, record=gr_id)
    for qi_id, po_id, recorder in inspections:
        if po_id not in billed_pos:
            tally.add(recorder, KIND_OPEN_QUALITY_INSPECTIONS, record=qi_id)


async def _receiving(session: AsyncSession, tally: _Tally) -> None:
    """The invoice pass, then the goods not yet invoiced: everything counted
    as :data:`KIND_OPEN_RECEIVING` and :data:`KIND_OPEN_QUALITY_INSPECTIONS`
    (``docs/decisions.md`` §843). The invoice pass counts its own kinds as
    well; the tally keeps them apart."""
    billed_pos = await _invoices(session, tally)
    await _goods_not_yet_invoiced(session, tally, billed_pos)


async def _in_flight(session: AsyncSession, tally: _Tally) -> None:
    """Work that would be stranded: approval steps not yet completed that are
    (or were, before an escalation) assigned to the person, counted once per
    invoice the steps sit on, so ``GET /api/invoices?steps_on=`` can list
    exactly the invoices counted (``docs/decisions.md`` §852). Invoice
    assignments and seats are counted in the invoice pass, active workflow
    definitions in :func:`_workflow_definitions`. A kind of its own
    (``docs/decisions.md`` §835)."""
    for person in tally.ids.values():
        invoices = await session.execute(
            text(
                "SELECT DISTINCT wi.invoice_id FROM workflow_steps ws "
                "JOIN workflow_instances wi ON wi.id = ws.instance_id "
                "WHERE (ws.assigned_to = :uid OR ws.original_assigned_to = :uid) "
                "AND ws.completed_at IS NULL"
            ),
            {"uid": person},
        )
        for (invoice_id,) in invoices.all():
            tally.add(person, KIND_OPEN_APPROVAL_STEPS, record=invoice_id)


async def _workflow_definitions(session: AsyncSession, tally: _Tally) -> None:
    """Workflow definitions that name the person, in their own active steps or
    in a draft or running experiment on them, whose arm new invoices freeze in
    their place (§868): their own pass, so a list can show exactly the
    definitions counted (``docs/decisions.md`` §820). An experiment counts as
    the definition it is on, once however many name the person."""
    for person in tally.ids.values():
        # The id can sit at step.config.approver_ids or inside
        # step.config.approval_chain[].approver_ids; a text match covers both,
        # and a UUID does not occur by accident.
        definitions = await session.execute(
            text(
                "SELECT id FROM workflow_definitions "
                "WHERE is_active = true AND steps_config::text LIKE :pattern "
                "UNION SELECT workflow_definition_id FROM workflow_experiments "
                "WHERE status IN ('draft', 'running') "
                "AND (config_a::text LIKE :pattern OR config_b::text LIKE :pattern)"
            ),
            {"pattern": f"%{person}%"},
        )
        for (definition_id,) in definitions.all():
            tally.add(person, KIND_WORKFLOW_APPROVER, record=definition_id)


async def _exceptions(session: AsyncSession, tally: _Tally) -> None:
    """Open or escalated payment-blocking flags the person may not clear for a
    reason of the flag's own (its raiser). A flag they are barred from through
    its invoice is already held by that invoice."""
    from app.models.exception import Exception as APException
    from app.services.exception_lifecycle import (
        ACTIONABLE_STATUSES,
        segregation_applies,
        segregation_refusal,
    )

    rows = (
        (
            await session.execute(
                select(APException).where(APException.status.in_(ACTIONABLE_STATUSES))
            )
        )
        .scalars()
        .all()
    )
    for row in rows:
        if not segregation_applies(row, action="resolve", org_settings=None):
            continue
        for person in tally.ids.values():
            if segregation_refusal(row, None, person, action="resolve", org_settings=None):
                tally.add(person, KIND_OPEN_EXCEPTIONS, record=row.id)
    session.expunge_all()


async def _payment_runs(session: AsyncSession, tally: _Tally) -> None:
    """Payment runs that are not finished, by creator."""
    from app.models.payment import PaymentRun
    from app.services.payment_controls import run_segregation_violated

    runs = (
        (
            await session.execute(
                select(PaymentRun).where(PaymentRun.status.notin_(FINISHED_RUN_STATUSES))
            )
        )
        .scalars()
        .all()
    )
    for run in runs:
        for person in tally.ids.values():
            if run_segregation_violated(run.initiated_by, person, None):
                tally.add(person, KIND_OPEN_PAYMENT_RUNS, record=run.id)
    session.expunge_all()


async def _expense_reports(session: AsyncSession, tally: _Tally) -> None:
    """Submitted expense reports, by owner and line authors: the approval
    door's own refusal. One row per report, so ``GET /api/expense-reports``
    can list them (``docs/decisions.md`` §835)."""
    from app.models.expense import ExpenseReport, ExpenseReportStatus
    from app.services.expense_controls import report_segregation_refusal

    reports = (
        (
            await session.execute(
                select(ExpenseReport)
                .where(ExpenseReport.status == ExpenseReportStatus.submitted)
                .options(selectinload(ExpenseReport.expenses))
            )
        )
        .scalars()
        .all()
    )
    for report in reports:
        for person in tally.ids.values():
            if report_segregation_refusal(report, person) is not None:
                tally.add(person, KIND_OPEN_EXPENSES, record=report.id)
    session.expunge_all()


async def _expense_preapprovals(session: AsyncSession, tally: _Tally) -> None:
    """Pending expense pre-approval requests, by requester. A pass and a kind
    of their own, so ``GET /api/expense-preapprovals`` can list exactly the
    requests counted (``docs/decisions.md`` §835)."""
    from app.models.expense import ExpensePreapproval, PreapprovalStatus
    from app.services.approval_chain import violates_segregation

    requests = (
        (
            await session.execute(
                select(ExpensePreapproval).where(
                    ExpensePreapproval.status == PreapprovalStatus.pending
                )
            )
        )
        .scalars()
        .all()
    )
    for request in requests:
        # The shape `api/expense_preapprovals._decide` hands the shared rule.
        subject = SimpleNamespace(
            uploaded_by_id=request.requester_user_id, segregation_actor_ids=None
        )
        for person in tally.ids.values():
            if violates_segregation(subject, person, {}):
                tally.add(person, KIND_OPEN_EXPENSE_PREAPPROVALS, record=request.id)
    session.expunge_all()


async def _requisitions(session: AsyncSession, tally: _Tally) -> None:
    """Requisitions an approval is still reachable for, by requester and
    material editors: the approval door's own refusal, asked as if the row had
    reached it."""
    from app.models.procurement import PurchaseRequisition, RequisitionStatus
    from app.services import requisition_service
    from app.services.procurement_controls import (
        REQUISITION_APPROVAL_SEGREGATION,
        requisition_approve_refusal,
    )

    live = _reaching(requisition_service.VALID_TRANSITIONS, RequisitionStatus.approved)
    rows = (
        (
            await session.execute(
                select(PurchaseRequisition).where(PurchaseRequisition.status.in_(live))
            )
        )
        .scalars()
        .all()
    )
    for row in rows:
        at_the_door = SimpleNamespace(
            status=RequisitionStatus.pending_approval,
            requester_user_id=row.requester_user_id,
            material_editor_ids=row.material_editor_ids,
        )
        for person in tally.ids.values():
            refusal = requisition_approve_refusal(at_the_door, person)
            if refusal is not None and refusal.code == REQUISITION_APPROVAL_SEGREGATION:
                tally.add(person, KIND_OPEN_REQUISITIONS, record=row.id)
    session.expunge_all()


async def _recurring_templates(session: AsyncSession, tally: _Tally) -> None:
    """Recurring templates that can still generate an invoice, by author and
    material editors: the ids the generator stamps onto each invoice
    (``recurring_invoices.implicated_actor_ids``, with nobody generating by
    hand, which is the set the scheduled sweep writes).

    A template can generate in every status but ``ended``: an active one on
    its schedule, a paused one once resumed or by hand ("generate now").
    Ending or deleting it is the way out, and anyone who can manage templates
    can then set it up again under their own name."""
    from app.models.recurring_invoice import STATUS_ENDED, RecurringInvoiceTemplate
    from app.services.recurring_invoices import implicated_actor_ids

    templates = (
        (
            await session.execute(
                select(RecurringInvoiceTemplate).where(
                    RecurringInvoiceTemplate.status != STATUS_ENDED
                )
            )
        )
        .scalars()
        .all()
    )
    for template in templates:
        for person in implicated_actor_ids(template, uploader_id=None) or ():
            tally.add(person, KIND_RECURRING_TEMPLATES, record=template.id)
    session.expunge_all()


async def _intake_requests(session: AsyncSession, tally: _Tally) -> None:
    """Intake requests that can still be converted, by requester and material
    editors. The requisition a conversion creates takes both from the intake
    (``intake_service.convert_intake_to_requisition``), so the question is the
    requisition approval door's own, asked of the intake as if it had already
    become one."""
    from app.models.procurement import IntakeRequest, IntakeStatus, RequisitionStatus
    from app.services import intake_service
    from app.services.procurement_controls import (
        REQUISITION_APPROVAL_SEGREGATION,
        requisition_approve_refusal,
    )

    live = _reaching(intake_service.VALID_TRANSITIONS, IntakeStatus.converted)
    rows = (
        (await session.execute(select(IntakeRequest).where(IntakeRequest.status.in_(live))))
        .scalars()
        .all()
    )
    for row in rows:
        once_converted = SimpleNamespace(
            status=RequisitionStatus.pending_approval,
            requester_user_id=row.requester_user_id,
            material_editor_ids=row.material_editor_ids,
        )
        for person in tally.ids.values():
            refusal = requisition_approve_refusal(once_converted, person)
            if refusal is not None and refusal.code == REQUISITION_APPROVAL_SEGREGATION:
                tally.add(person, KIND_OPEN_INTAKE_REQUESTS, record=row.id)
    session.expunge_all()


async def _vendor_changes(session: AsyncSession, tally: _Tally) -> None:
    """A pending vendor bank or tax change the person staged (themselves, or
    through a portal login they provisioned): a second person must decide it.
    One row per change request, so ``GET /api/vendors/change-requests`` can
    list them (``docs/decisions.md`` §827)."""
    from fastapi import status as http_status

    from app.models.vendor_change_request import VendorChangeRequest
    from app.services.vendor_change_controls import change_request_approve_refusal

    requests = (
        (
            await session.execute(
                select(VendorChangeRequest).where(VendorChangeRequest.status == "pending")
            )
        )
        .scalars()
        .all()
    )
    for request in requests:
        for person in tally.ids.values():
            refusal = change_request_approve_refusal(request, person)
            # Pending, so the only refusals left are the two segregation ones.
            if refusal is not None and refusal.http_status == http_status.HTTP_403_FORBIDDEN:
                tally.add(person, KIND_OPEN_VENDOR_CHANGES, record=request.id)
    session.expunge_all()


async def _vendor_reviews(session: AsyncSession, tally: _Tally) -> None:
    """Vendor decisions that take a second person, other than a staged change
    (:func:`_vendor_changes`): a sanctions screen awaiting adjudication on a
    vendor they onboarded or whose bank details they put in place, and a
    blocked vendor whose match they adjudicated. One row per vendor, all of
    them in the screening review queue, so
    ``GET /api/vendors/screening/review-queue`` can list them
    (``docs/decisions.md`` §835)."""
    from app.models.vendor import Vendor
    from app.services.merged_vendor_screen import carried_match_adjudicators
    from app.services.sanctions_adjudication import (
        ADJUDICABLE_SCREENING_STATUSES,
        load_contexts,
        segregation_actors,
        unblock_refusal,
    )

    flagged = (
        (
            await session.execute(
                select(Vendor).where(Vendor.screening_status.in_(ADJUDICABLE_SCREENING_STATUSES))
            )
        )
        .scalars()
        .all()
    )
    contexts = await load_contexts(session, flagged)
    for vendor in flagged:
        # Awaiting adjudication: no false-positive stamp covers the stored
        # screen yet. Asked of the set itself, not of `adjudicate_refusal`,
        # whose earlier answers (no screen stored, a newer screen) describe
        # this moment only: the next screen reopens the decision.
        barred = (
            await segregation_actors(session, vendor)
            if contexts[vendor.id].pointer is None
            else set()
        )
        for person in tally.ids.values():
            if person in barred:
                tally.add(person, KIND_OPEN_VENDOR_REVIEWS, record=vendor.id)
            elif vendor.payments_blocked and await unblock_refusal(session, vendor, person):
                tally.add(person, KIND_OPEN_VENDOR_REVIEWS, record=vendor.id)
    # A vendor blocked by the match of one merged into it: whoever cleared that
    # match may not lift the block (decisions §988). Counted on the merged
    # vendor, which is the one in the review queue.
    blocked = (
        (await session.execute(select(Vendor).where(Vendor.payments_blocked.is_(True))))
        .scalars()
        .all()
    )
    for vendor in blocked:
        for merged_id, person in (await carried_match_adjudicators(session, vendor)).items():
            tally.add(person, KIND_OPEN_VENDOR_REVIEWS, record=merged_id)
    session.expunge_all()


async def _portal_logins(session: AsyncSession, tally: _Tally) -> None:
    """A working supplier-portal login the person provisioned (invited, or
    reset the password of): every bank or tax change it stages from now on
    carries their id as the one who may not approve it
    (``requester_provisioned_by_user_id``). Ended in one act by anyone else:
    deactivate the login, or reset its password, which re-stamps it.

    A kind of its own (``docs/decisions.md`` §835), one count per login,
    listed across every vendor by ``GET /api/vendors/portal-users`` (§847)."""
    from app.models.vendor_user import VendorUser

    for login_id, provisioner in (
        await session.execute(
            select(VendorUser.id, VendorUser.provisioned_by_user_id).where(
                VendorUser.is_active.is_(True),
                VendorUser.provisioned_by_user_id.in_(list(tally.ids.values())),
            )
        )
    ).all():
        tally.add(provisioner, KIND_OPEN_PORTAL_LOGINS, record=login_id)


async def open_records(
    db_name: str, user_ids: Collection[uuid.UUID]
) -> dict[uuid.UUID, dict[str, int]]:
    """What still holds each of ``user_ids`` in the workspace whose database
    is ``db_name``: ``{user_id: {kind: count}}``, kinds in :data:`KINDS` order,
    zero counts left out, so an empty mapping means nothing holds the person.
    """
    tally = _Tally(user_ids)
    if not tally.ids:
        return {}
    factory = async_sessionmaker(get_tenant_engine(db_name), expire_on_commit=False)
    async with factory() as session:
        await _every_pass(session, tally)
    return tally.result()


async def _every_pass(session: AsyncSession, tally: _Tally) -> None:
    await _receiving(session, tally)
    await _in_flight(session, tally)
    await _workflow_definitions(session, tally)
    await _exceptions(session, tally)
    await _payment_runs(session, tally)
    await _expense_reports(session, tally)
    await _expense_preapprovals(session, tally)
    await _requisitions(session, tally)
    await _vendor_changes(session, tally)
    await _vendor_reviews(session, tally)
    await _portal_logins(session, tally)
    await _recurring_templates(session, tally)
    await _intake_requests(session, tally)


async def open_records_seen_by(
    session: AsyncSession, user_id: uuid.UUID
) -> tuple[dict[str, int], dict[str, set[uuid.UUID]]]:
    """:func:`open_records` for one person as ``session`` sees it, its own
    uncommitted writes included, with the rows counted: ``({kind: count},
    {kind: ids})``. For ``services/approval_handover``, which asks again after
    it has moved the person's seats and before it commits. The passes expunge
    the session, so flush it first and give it one no caller holds rows of."""
    tally = _Tally([user_id])
    await _every_pass(session, tally)
    return tally.result()[user_id], tally.records[user_id]


async def open_records_for(db_name: str, user_id: uuid.UUID) -> dict[str, int]:
    """:func:`open_records` for one person."""
    return (await open_records(db_name, [user_id]))[user_id]


#: The kinds a list page can show for one person, and the pass that counts
#: each: :func:`open_record_ids` runs only that pass (``docs/decisions.md``
#: §819, §820, §827, §835, §843, §847, §852). Every kind is listed. The
#: invoice pass counts two kinds, each with its own rows, and the receiving
#: pass (the invoice pass and the goods not yet invoiced) two more.
LISTABLE_KINDS = {
    KIND_OPEN_INVOICES: _invoices,
    KIND_OPEN_APPROVALS: _invoices,
    KIND_OPEN_APPROVAL_STEPS: _in_flight,
    KIND_OPEN_RECEIVING: _receiving,
    KIND_OPEN_QUALITY_INSPECTIONS: _receiving,
    KIND_OPEN_EXCEPTIONS: _exceptions,
    KIND_WORKFLOW_APPROVER: _workflow_definitions,
    KIND_OPEN_PAYMENT_RUNS: _payment_runs,
    KIND_OPEN_EXPENSES: _expense_reports,
    KIND_OPEN_EXPENSE_PREAPPROVALS: _expense_preapprovals,
    KIND_OPEN_REQUISITIONS: _requisitions,
    KIND_OPEN_VENDOR_CHANGES: _vendor_changes,
    KIND_OPEN_VENDOR_REVIEWS: _vendor_reviews,
    KIND_OPEN_PORTAL_LOGINS: _portal_logins,
    KIND_RECURRING_TEMPLATES: _recurring_templates,
    KIND_OPEN_INTAKE_REQUESTS: _intake_requests,
}


async def open_record_ids(db_name: str, user_id: uuid.UUID, kind: str) -> set[uuid.UUID]:
    """The rows :func:`open_records` counts as ``kind`` for ``user_id`` in the
    workspace whose database is ``db_name``: the same pass, so the list a
    refusal links to is exactly the records it counted (``docs/decisions.md``
    §819). Only that workspace's database is read. ``kind`` is one of
    :data:`LISTABLE_KINDS`."""
    count_pass = LISTABLE_KINDS[kind]
    tally = _Tally([user_id])
    factory = async_sessionmaker(get_tenant_engine(db_name), expire_on_commit=False)
    async with factory() as session:
        await count_pass(session, tally)
    return tally.records[user_id].get(kind, set())


#: The kinds put on a person by someone else, which they cannot clear: an
#: invoice assigned to them or a named seat on one, and an active workflow that
#: names them. When these are all that holds a leave or an erasure, they go to
#: the workspace's owner instead (``services/approval_handover``, decisions
#: §868). An open approval step may come with them, but only as the mirror
#: ``review.assign_reviewer`` writes of an assignment; one that is not still
#: refuses, which the handover settles by asking again once it has moved them.
HANDOVER_KINDS: frozenset[str] = frozenset({KIND_OPEN_APPROVALS, KIND_WORKFLOW_APPROVER})


def may_be_handed_over(holds: Mapping[str, int]) -> bool:
    """Whether ``holds`` is only work someone else put on the person. Necessary,
    not sufficient: the owner must also be able to take every record."""
    kinds = set(holds)
    return bool(kinds & HANDOVER_KINDS) and kinds <= HANDOVER_KINDS | {KIND_OPEN_APPROVAL_STEPS}


#: The kinds an admin's override of a deferred erasure never proceeds past
#: (``docs/decisions.md`` §859). Each is work that waits on the person and
#: that an admin can move today (reassign the invoice, take the person off
#: the workflow): erasing them past it would leave an invoice or every future
#: one routed to an account that can never act again. Every other kind is a
#: record that only rests on the person's id, which the erasure keeps on the
#: row as it does on a settled one.
OVERRIDE_REFUSED_KINDS: frozenset[str] = frozenset(
    {KIND_OPEN_APPROVALS, KIND_OPEN_APPROVAL_STEPS, KIND_WORKFLOW_APPROVER}
)
#: The one payment-run kind refused by what the run's payments say: a run the
#: person created that can still move money is never overridden
#: (:func:`run_can_still_move_money`). Reported under its own name so a client
#: can say why.
KIND_LIVE_PAYMENT_RUNS = "live_payment_runs"


def run_can_still_move_money(stored_status: str | None, payments) -> bool:
    """Whether a run can still move money, read from its ACTIVE payments
    through the same rollup every run gate reads (``payment_runs.
    derive_run_status``), never the stored column, which no webhook or
    reconciler rewrites (``docs/decisions.md`` §859).

    It has stopped only when the derived status is ``partial`` or ``failed``
    (the statuses ``/retry-failed`` accepts) AND no active payment is still
    undecided: none in flight, none held for compliance (a release would pay
    it), none not yet attempted. Everything else, a claim state (``draft``,
    ``executing``, ``exported``) or ``submitted`` included, can still move
    money."""
    from app.services.payment_controls import RETRYABLE_RUN_STATUSES
    from app.services.payment_runs import (
        active_run_payments,
        derive_run_status,
        rollup_payment_statuses,
    )

    rollup = rollup_payment_statuses(p.status for p in active_run_payments(payments))
    if derive_run_status(stored_status, rollup) not in RETRYABLE_RUN_STATUSES:
        return True
    return bool(rollup.in_flight or rollup.held or rollup.pending)


async def override_blockers(
    db_name: str, user_id: uuid.UUID, holds: Mapping[str, int]
) -> dict[str, int]:
    """What in ``holds`` an override may not proceed past, as ``{kind:
    count}`` (empty when it may proceed): the :data:`OVERRIDE_REFUSED_KINDS`
    held, and the person's runs that can still move money
    (:func:`run_can_still_move_money`), read through the same pass that
    counted them (``docs/decisions.md`` §859)."""
    from app.models.payment import Payment, PaymentRun

    blockers = {kind: count for kind, count in holds.items() if kind in OVERRIDE_REFUSED_KINDS}
    if holds.get(KIND_OPEN_PAYMENT_RUNS):
        run_ids = await open_record_ids(db_name, user_id, KIND_OPEN_PAYMENT_RUNS)
        factory = async_sessionmaker(get_tenant_engine(db_name), expire_on_commit=False)
        async with factory() as session:
            runs = (
                await session.execute(
                    select(PaymentRun.id, PaymentRun.status).where(PaymentRun.id.in_(run_ids))
                )
            ).all()
            payments = (
                (await session.execute(select(Payment).where(Payment.payment_run_id.in_(run_ids))))
                .scalars()
                .all()
            )
        by_run: dict[uuid.UUID, list] = {run_id: [] for run_id, _ in runs}
        for payment in payments:
            by_run[payment.payment_run_id].append(payment)
        live = sum(1 for run_id, stored in runs if run_can_still_move_money(stored, by_run[run_id]))
        if live:
            blockers[KIND_LIVE_PAYMENT_RUNS] = live
    return blockers


class HeldByOpenRecords(Exception):
    """The delete or erasure would retire an account id that open records
    still rest on. ``holds`` is ``{kind: count}`` for the workspace acting.
    ``elsewhere`` lists the same for other workspaces whose records rest on
    the id, as ``(organization_id, name, slug, db_name, holds)``: only the
    person's own request reads it, and only the person is told. The routes
    turn it into their coded 409 (``api/refusals``)."""

    def __init__(
        self,
        holds: dict[str, int],
        *,
        elsewhere: list[tuple[uuid.UUID, str, str, str, dict[str, int]]] | None = None,
    ) -> None:
        self.holds = dict(holds)
        self.elsewhere = list(elsewhere or [])
        super().__init__("open records still rest on this account id")

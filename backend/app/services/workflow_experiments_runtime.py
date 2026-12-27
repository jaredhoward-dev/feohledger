"""A/B testing — the DB-touching runtime that the workflow engine calls.

Kept separate from the pure ``services/workflow_experiments`` (which stays IO-free
and unit-testable) so the workflow engine has one async entry point:
``assign_experiment_variants`` (``maybe_assign_experiment_variant`` is the same
thing for one invoice). Called from ``workflow_engine``'s two doors that freeze
a per-invoice ``steps_config_snapshot`` — ``create_workflow_instance`` and, for
a file of invoices, ``create_workflow_instances`` — and is best-effort there
(the caller swallows exceptions so experiment routing can never break invoice
creation).

Selection: a ``running`` ``WorkflowExperiment`` whose ``workflow_definition_id``
equals the invoice's resolved definition and whose ``entity_id`` is compatible
(experiment scoped to the invoice's entity, or org-wide / NULL). The deterministic
``assign_variant`` (stable hash of invoice id + experiment id, honouring
``split_a_pct``) picks A or B; the chosen variant's config is returned for the
snapshot and the assignment is recorded on the experiment's ``assignments`` map +
an ``invoice.experiment_assigned`` audit row (PII-free).

However many invoices one call assigns, the experiment is read under its lock
once and its ``assignments`` map is written once (``_record_assignments``, the
only writer; decisions §943).
"""

from __future__ import annotations

import logging
import uuid
from collections.abc import Sequence

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.invoice import Invoice
from app.models.workflow import WorkflowDefinition
from app.models.workflow_experiment import WorkflowExperiment
from app.services.audit_dispatch import AuditEvent, dispatch_audit_batch
from app.services.workflow_experiments import VARIANT_A, assign_variant

_log = logging.getLogger(__name__)


def _record_assignments(experiment: WorkflowExperiment, variants: dict[str, str]) -> None:
    """Add ``variants`` (invoice id → arm) to the experiment's map: the one
    place ``assignments`` is written at assignment time, once per call however
    many invoices it carries (decisions §943).

    The dict is replaced, not mutated: SQLAlchemy does not track an in-place
    change to a JSONB value, and one replacement is one ``UPDATE``."""
    experiment.assignments = {**(experiment.assignments or {}), **variants}


async def assign_experiment_variants(
    db: AsyncSession,
    invoices: Sequence[Invoice],
    defn: WorkflowDefinition,
) -> dict[uuid.UUID, dict]:
    """Assign each of ``invoices`` to a running experiment's variant, where one
    applies. All of them are being frozen onto ``defn`` in this transaction.

    Returns, per invoice id, the chosen variant's ``steps_config`` to snapshot
    onto its workflow instance; an invoice no experiment matches is absent (the
    caller then uses the live definition's config). Records the assignments on
    the experiment and writes a PII-free ``invoice.experiment_assigned`` audit
    row per invoice.

    The arm is ``assign_variant``'s answer for that invoice and experiment, so
    it is the same whether the invoice is assigned alone or with a file of
    others. What differs is the cost: one locked read of the candidates and one
    write of each matched experiment's ``assignments``, instead of one of each
    per invoice with the map growing under the lock (decisions §943).

    At most one experiment is honoured per invoice (the most recently started
    matching one); running two experiments over the same definition is a config
    mistake, not a supported split, so we deterministically pick one rather than
    compound the snapshots.

    Raises with nothing recorded: the map and the audit rows are written in one
    savepoint, so if an audit row cannot be written both are taken back, and an
    invoice whose caller falls back to the live steps is neither counted in nor
    audited as an arm it never ran. In ``lambda`` audit mode a message already
    queued cannot be recalled, so the map is flushed first and the rows are
    sent after it, together (``dispatch_audit_batch``, decisions §966): what can
    still leave "assigned" messages behind is a send that fails after an
    earlier group of ten was accepted, or a failure later in the caller's
    transaction.
    """
    if not invoices:
        return {}
    # Row-lock every candidate experiment (mirrors workflow_engine's
    # get_invoice_for_update): two invoices created concurrently under the same
    # running experiment would otherwise both read the same `assignments` dict,
    # each add their own entry locally, and the second writer's full-dict write
    # would clobber the first — silently dropping an assignment from the
    # results readout. FOR UPDATE serializes the second caller behind the
    # first's commit, so it re-reads the already-updated dict before adding its
    # own entry. `populate_existing`: a copy of the row this session read
    # earlier must not stand in for the one just locked.
    q = (
        select(WorkflowExperiment)
        .where(
            WorkflowExperiment.organization_id == defn.organization_id,
            WorkflowExperiment.workflow_definition_id == defn.id,
            WorkflowExperiment.status == "running",
        )
        .order_by(WorkflowExperiment.started_at.desc().nullslast())
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    experiments = (await db.execute(q)).scalars().all()
    if not experiments:
        return {}

    chosen: list[tuple[Invoice, WorkflowExperiment, str]] = []
    for invoice in invoices:
        if invoice.organization_id != defn.organization_id:
            continue
        # An org-wide (NULL entity) experiment matches any invoice; an
        # entity-scoped one matches only invoices in that entity.
        match = next(
            (e for e in experiments if e.entity_id is None or e.entity_id == invoice.entity_id),
            None,
        )
        if match is None:
            continue
        variant = assign_variant(str(invoice.id), str(match.id), split_a_pct=match.split_a_pct)
        chosen.append((invoice, match, variant))
    if not chosen:
        return {}

    # One write per experiment. A file lands under one entity, so one
    # experiment; the grouping is for a caller whose invoices span entities.
    # The savepoint is what "nothing recorded" rests on: an audit row that
    # cannot be written takes back the map AND the audit rows already added
    # for earlier invoices, so the trail never names an arm the caller, who
    # falls back to the live steps, did not run.
    matched = {match.id: match for _, match, _ in chosen}
    async with db.begin_nested():
        for match in matched.values():
            _record_assignments(
                match, {str(inv.id): variant for inv, exp, variant in chosen if exp is match}
            )
        # The map is written before any audit row is handed over. In `lambda`
        # audit mode a row is a queue message that cannot be recalled, so a
        # write of the map that fails must fail before one is sent, not after.
        await db.flush()
        # One call for all of them: under the experiment's lock, `lambda` mode
        # makes one lookup of the tenant's database and a queue send per ten
        # invoices, not one of each per invoice (decisions §966). `chosen`
        # holds only invoices of the definition's organization.
        await dispatch_audit_batch(
            db,
            organization_id=defn.organization_id,
            events=[
                AuditEvent(
                    correlation_id=invoice.correlation_id or uuid.uuid4(),
                    action="invoice.experiment_assigned",
                    entity_type="invoice",
                    entity_id=invoice.id,
                    details={
                        "experiment_id": str(match.id),
                        "experiment_name": match.name,
                        "variant": variant,
                        "workflow_definition_id": str(defn.id),
                    },
                )
                for invoice, match, variant in chosen
            ],
        )
    return {
        invoice.id: match.config_a if variant == VARIANT_A else match.config_b
        for invoice, match, variant in chosen
    }


async def maybe_assign_experiment_variant(
    db: AsyncSession,
    invoice: Invoice,
    defn: WorkflowDefinition,
) -> dict | None:
    """:func:`assign_experiment_variants` for one invoice: the variant's
    ``steps_config`` to snapshot, or ``None`` when no experiment matches."""
    return (await assign_experiment_variants(db, [invoice], defn)).get(invoice.id)

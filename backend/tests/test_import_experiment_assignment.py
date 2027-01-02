"""An import assigns its file to a running experiment in one write (decisions §943).

Each imported row entering the workflow can join a running A/B experiment
(decisions §891). The experiment's ``assignments`` map used to be rewritten
once per row, whole, under the experiment's row lock, with a query for the
experiment before each. A file's rows are now assigned together: one locked
read, one write. Which arm an invoice gets is unchanged: the pure
``assign_variant`` rule, per invoice.
"""

from __future__ import annotations

import uuid
from contextlib import contextmanager

import pytest
from sqlalchemy import event, select
from sqlalchemy.engine import Engine

from app.models.invoice import Invoice
from app.models.workflow import AuditLog, WorkflowDefinition, WorkflowInstance
from app.models.workflow_experiment import WorkflowExperiment
from app.services import workflow_experiments_runtime as runtime
from app.services.csv_import import import_invoices_csv
from app.services.workflow_experiments import VARIANT_A, VARIANT_B, assign_variant

HEADER = "invoice_number,vendor_name,amount,currency,invoice_date,due_date,status\n"

STEPS = {"steps": [{"number": 1, "type": "approval", "name": "Approve", "enabled": True}]}
ARM_A = {
    "steps": [
        {
            "number": 1,
            "type": "approval",
            "name": "Arm A",
            "enabled": True,
            "config": {"auto_approve_below": 100},
        }
    ]
}
ARM_B = {
    "steps": [
        {
            "number": 1,
            "type": "approval",
            "name": "Arm B",
            "enabled": True,
            "config": {"auto_approve_below": 5000},
        }
    ]
}


def _file(count: int, *, status: str = "new", prefix: str = "ROW") -> str:
    return HEADER + "".join(
        f"{prefix}-{n},Harbour,{n + 1}.00,USD,2026-01-15,2026-02-15,{status}\n"
        for n in range(count)
    )


async def _definition(realdb) -> uuid.UUID:
    async with realdb.sessionmaker("a")() as s:
        definition = WorkflowDefinition(
            name="Governing",
            steps_config=STEPS,
            is_active=True,
            is_default=True,
            organization_id=realdb.info("a").org_id,
        )
        s.add(definition)
        await s.commit()
        return definition.id


async def _experiment(realdb, definition: uuid.UUID, **fields) -> uuid.UUID:
    async with realdb.sessionmaker("a")() as s:
        experiment = WorkflowExperiment(
            organization_id=realdb.info("a").org_id,
            name="Arms",
            workflow_definition_id=definition,
            config_a=ARM_A,
            config_b=ARM_B,
            **{"status": "running", "split_a_pct": 50, **fields},
        )
        s.add(experiment)
        await s.commit()
        return experiment.id


async def _import(realdb, text: str) -> dict:
    async with realdb.client(key="a", role="admin") as c:
        resp = await c.post("/api/invoices/import-csv", files={"file": ("i.csv", text, "text/csv")})
    assert resp.status_code == 200, resp.text
    return resp.json()


async def _stored(realdb) -> dict[str, tuple[Invoice, WorkflowInstance]]:
    async with realdb.sessionmaker("a")() as s:
        rows = await s.execute(
            select(Invoice, WorkflowInstance).join(
                WorkflowInstance, WorkflowInstance.invoice_id == Invoice.id
            )
        )
        return {invoice.invoice_number: (invoice, instance) for invoice, instance in rows.all()}


async def _assignments(realdb, experiment: uuid.UUID) -> dict:
    async with realdb.sessionmaker("a")() as s:
        return (
            await s.execute(
                select(WorkflowExperiment.assignments).where(WorkflowExperiment.id == experiment)
            )
        ).scalar_one()


@contextmanager
def _experiment_statements():
    """Every statement sent to ``workflow_experiments`` on any engine, as
    ``(verb, sql)``. Counting on the wire is what shows one write: a spy on
    the function would pass with a flush between two assignments."""
    seen: list[tuple[str, str]] = []

    def record(conn, cursor, statement, parameters, context, executemany):
        if "workflow_experiments" in statement:
            seen.append((statement.lstrip().split(None, 1)[0].upper(), statement))

    event.listen(Engine, "before_cursor_execute", record)
    try:
        yield seen
    finally:
        event.remove(Engine, "before_cursor_execute", record)


async def test_a_file_is_assigned_in_one_write_and_one_locked_read(realdb):
    definition = await _definition(realdb)
    earlier = str(uuid.uuid4())
    experiment = await _experiment(realdb, definition, assignments={earlier: VARIANT_B})

    with _experiment_statements() as seen:
        result = await _import(realdb, _file(12))
    assert result["imported"] == 12, result

    updates = [sql for verb, sql in seen if verb == "UPDATE"]
    assert len(updates) == 1, updates
    locked = [sql for verb, sql in seen if verb == "SELECT" and "FOR UPDATE" in sql]
    assert len(locked) == 1, locked

    rows = await _stored(realdb)
    expected = {
        str(invoice.id): assign_variant(str(invoice.id), str(experiment), split_a_pct=50)
        for invoice, _ in rows.values()
    }
    # Twelve rows at an even split: both arms are in the file.
    assert set(expected.values()) == {VARIANT_A, VARIANT_B}
    # What was recorded before the import is kept.
    assert await _assignments(realdb, experiment) == {earlier: VARIANT_B, **expected}
    for invoice, instance in rows.values():
        arm = ARM_A if expected[str(invoice.id)] == VARIANT_A else ARM_B
        assert instance.steps_config_snapshot == arm
        assert instance.state == "active"

    async with realdb.sessionmaker("a")() as s:
        audited = list(
            (
                await s.execute(
                    select(AuditLog).where(AuditLog.action == "invoice.experiment_assigned")
                )
            ).scalars()
        )
    assert {str(row.entity_id): row.details["variant"] for row in audited} == expected
    assert all(row.details["experiment_id"] == str(experiment) for row in audited)
    # Each on its own invoice's trail.
    assert {str(row.entity_id): row.correlation_id for row in audited} == {
        str(invoice.id): invoice.correlation_id for invoice, _ in rows.values()
    }


async def test_each_row_gets_the_arm_the_one_invoice_path_gives_it(realdb):
    """The same invoices, assigned one at a time through the single-invoice
    door, record the same map the file did."""
    definition = await _definition(realdb)
    by_file = await _experiment(realdb, definition, split_a_pct=30)
    await _import(realdb, _file(10))
    rows = await _stored(realdb)
    recorded = await _assignments(realdb, by_file)

    # A second experiment with the first one's id cannot exist, so the one-row
    # path is asked about the same experiment after its map is emptied.
    async with realdb.sessionmaker("a")() as s:
        experiment = await s.get(WorkflowExperiment, by_file)
        experiment.assignments = {}
        await s.commit()
    configs: dict[str, dict | None] = {}
    async with realdb.sessionmaker("a")() as s:
        defn = await s.get(WorkflowDefinition, definition)
        for invoice, _ in rows.values():
            mine = await s.get(Invoice, invoice.id)
            configs[str(invoice.id)] = await runtime.maybe_assign_experiment_variant(s, mine, defn)
        await s.commit()

    assert await _assignments(realdb, by_file) == recorded
    for invoice, instance in rows.values():
        assert instance.steps_config_snapshot == configs[str(invoice.id)]


async def test_history_and_skipped_rows_are_not_assigned(realdb):
    definition = await _definition(realdb)
    experiment = await _experiment(realdb, definition)
    text = (
        _file(3)
        + "OLD-1,Harbour,5.00,USD,2026-01-15,2026-02-15,paid\n"
        + "OLD-2,Harbour,6.00,USD,2026-01-15,2026-02-15,done\n"
        # Refused rows: no amount, and a status an import may not land at.
        + "BAD-1,Harbour,,USD,2026-01-15,2026-02-15,new\n"
        + "BAD-2,Harbour,7.00,USD,2026-01-15,2026-02-15,approved\n"
    )
    result = await _import(realdb, text)
    assert (result["imported"], result["skipped"]) == (5, 2), result

    rows = await _stored(realdb)
    assert set(rows) == {"ROW-0", "ROW-1", "ROW-2", "OLD-1", "OLD-2"}
    live = {str(rows[f"ROW-{n}"][0].id) for n in range(3)}
    assert set(await _assignments(realdb, experiment)) == live
    for number in ("OLD-1", "OLD-2"):
        assert rows[number][1].steps_config_snapshot == STEPS
        assert rows[number][1].state == "completed"


async def test_a_file_of_history_never_touches_the_experiment(realdb):
    definition = await _definition(realdb)
    experiment = await _experiment(realdb, definition)
    with _experiment_statements() as seen:
        result = await _import(realdb, _file(4, status="done"))
    assert result["imported"] == 4, result
    assert seen == []
    assert await _assignments(realdb, experiment) == {}


@pytest.mark.parametrize("experiment_status", [None, "draft", "concluded"])
async def test_an_import_with_no_running_experiment_freezes_the_workflow(realdb, experiment_status):
    definition = await _definition(realdb)
    experiment = (
        await _experiment(realdb, definition, status=experiment_status)
        if experiment_status
        else None
    )
    with _experiment_statements() as seen:
        result = await _import(realdb, _file(5))
    assert result["imported"] == 5, result
    assert [verb for verb, _ in seen if verb != "SELECT"] == []

    rows = await _stored(realdb)
    assert len(rows) == 5
    for _, instance in rows.values():
        assert instance.steps_config_snapshot == STEPS
        assert instance.definition_id == definition
        assert instance.state == "active"
    if experiment:
        assert await _assignments(realdb, experiment) == {}
    async with realdb.sessionmaker("a")() as s:
        audited = await s.execute(
            select(AuditLog.id).where(AuditLog.action == "invoice.experiment_assigned")
        )
        assert audited.first() is None


async def test_an_import_rolled_back_leaves_no_assignment(realdb):
    definition = await _definition(realdb)
    experiment = await _experiment(realdb, definition)
    async with realdb.sessionmaker("a")() as s:
        result = await import_invoices_csv(
            s, realdb.info("a").org_id, _file(4), actor_id=uuid.uuid4()
        )
        assert result.imported == 4
        await s.flush()
        await s.rollback()

    assert await _assignments(realdb, experiment) == {}
    assert await _stored(realdb) == {}
    async with realdb.sessionmaker("a")() as s:
        audited = await s.execute(
            select(AuditLog.id).where(AuditLog.action == "invoice.experiment_assigned")
        )
        assert audited.first() is None


async def test_a_failed_assignment_records_nobody_and_the_file_still_imports(realdb, monkeypatch):
    """Assignment is best-effort (the engine swallows its failure and freezes
    the live steps). A row must then not be counted in an arm it never ran:
    the map is put back before the failure is raised."""
    definition = await _definition(realdb)
    earlier = str(uuid.uuid4())
    experiment = await _experiment(realdb, definition, assignments={earlier: VARIANT_A})
    real = runtime.dispatch_audit_batch

    async def failing(db, *, organization_id, events):
        # Two rows are written, then the audit path fails on the third.
        await real(db, organization_id=organization_id, events=events[:2])
        raise RuntimeError("audit queue unavailable")

    monkeypatch.setattr(runtime, "dispatch_audit_batch", failing)
    result = await _import(realdb, _file(6))
    assert result["imported"] == 6, result

    assert await _assignments(realdb, experiment) == {earlier: VARIANT_A}
    # The two rows audited before the failure are taken back with the map: the
    # trail must not name an arm those invoices never ran.
    async with realdb.sessionmaker("a")() as s:
        audited = await s.execute(
            select(AuditLog.id).where(AuditLog.action == "invoice.experiment_assigned")
        )
        assert audited.first() is None
    rows = await _stored(realdb)
    assert len(rows) == 6
    for _, instance in rows.values():
        assert instance.steps_config_snapshot == STEPS


async def test_one_invoice_is_still_one_write(realdb):
    """The single-invoice door goes through the same writer."""
    definition = await _definition(realdb)
    experiment = await _experiment(realdb, definition, split_a_pct=100)
    with _experiment_statements() as seen:
        await _import(realdb, _file(1))
    assert [verb for verb, _ in seen] == ["SELECT", "UPDATE"]
    ((invoice, instance),) = (await _stored(realdb)).values()
    assert await _assignments(realdb, experiment) == {str(invoice.id): VARIANT_A}
    assert instance.steps_config_snapshot == ARM_A

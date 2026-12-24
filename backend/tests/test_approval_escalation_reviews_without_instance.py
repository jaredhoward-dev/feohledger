"""The escalation sweep reaches an invoice in review that has no workflow
instance (decisions §941).

Only an invoice stored before every path froze its workflow can be in that
state (decisions §891). The sweep selects instances, so it never saw one: its
chain level's waiting time was not counted until a first approval created the
instance, and an overdue approval was not passed on. The sweep now gives each
such invoice its instance first, through ``workflow_engine.ensure_workflow_instance``,
clocked from when the invoice entered review.
"""

from __future__ import annotations

import asyncio
import uuid
from datetime import UTC, datetime, timedelta
from decimal import Decimal

from sqlalchemy import select, text

from app.models.invoice import Invoice, InvoiceStatus
from app.models.workflow import AuditLog, WorkflowDefinition, WorkflowInstance, WorkflowStep
from app.services.approval_chain import get_chain_progress
from app.services.approval_escalation import _escalate_tenant
from app.services.workflow_engine import created_late, ensure_workflow_instance
from tests.test_approval_escalation import _chain_snapshot


async def _active_chain(realdb, *, hours: int = 24) -> str:
    """Make a chain whose first level passes to the CFO after ``hours`` the
    tenant's active workflow. Returns the escalation target's id."""
    info = realdb.info("a")
    target = str(info.users["cfo"])
    async with realdb.sessionmaker("a")() as s:
        s.add(
            WorkflowDefinition(
                organization_id=info.org_id,
                name="Governing",
                steps_config=_chain_snapshot(
                    approver=str(info.users["ap_manager"]), target=target, hours=hours
                ),
                is_active=True,
                is_default=True,
            )
        )
        await s.commit()
    return target


async def _stored_without_instance(
    realdb,
    *,
    status: InvoiceStatus = InvoiceStatus.ready_for_review,
    entered_review_hours_ago: int | None = None,
) -> tuple[uuid.UUID, datetime | None]:
    """An invoice with no workflow instance, as one stored before §891 is.
    With ``entered_review_hours_ago``, its audit trail records the move into
    review then; without, the trail holds nothing of it."""
    info = realdb.info("a")
    entered = None
    async with realdb.sessionmaker("a")() as s:
        invoice = Invoice(
            organization_id=info.org_id,
            correlation_id=uuid.uuid4(),
            invoice_number=f"INV-OLD-{uuid.uuid4().hex[:8]}",
            vendor_name="Acme",
            amount=Decimal("100.00"),
            currency="USD",
            status=status,
            uploaded_by_id=None,  # stored by a path with no employee behind it
        )
        s.add(invoice)
        await s.flush()
        if entered_review_hours_ago is not None:
            entered = datetime.now(UTC) - timedelta(hours=entered_review_hours_ago)
            # An earlier round of review, to show the latest entry is the one read.
            for at, old in ((entered - timedelta(days=3), "pending"), (entered, "new")):
                s.add(
                    AuditLog(
                        correlation_id=invoice.correlation_id,
                        organization_id=info.org_id,
                        actor_id=None,
                        action="invoice.status_changed",
                        entity_type="invoice",
                        entity_id=invoice.id,
                        details={"old_status": old, "new_status": "ready_for_review"},
                        created_at=at,
                    )
                )
        await s.commit()
        return invoice.id, entered


async def _instances(realdb, invoice_id) -> list[WorkflowInstance]:
    async with realdb.sessionmaker("a")() as s:
        return list(
            (
                await s.execute(
                    select(WorkflowInstance).where(WorkflowInstance.invoice_id == invoice_id)
                )
            ).scalars()
        )


async def _open_approval_steps(realdb, instance_id) -> list[WorkflowStep]:
    async with realdb.sessionmaker("a")() as s:
        return list(
            (
                await s.execute(
                    select(WorkflowStep).where(
                        WorkflowStep.instance_id == instance_id,
                        WorkflowStep.step_type == "approval",
                        WorkflowStep.completed_at.is_(None),
                    )
                )
            ).scalars()
        )


async def _sweep(realdb, *, now: datetime | None = None) -> tuple[int, int]:
    info = realdb.info("a")
    return await _escalate_tenant(info.db_name, now or datetime.now(UTC), org_id=info.org_id)


async def test_an_overdue_review_without_an_instance_is_passed_on(realdb):
    target = await _active_chain(realdb)
    invoice_id, entered = await _stored_without_instance(realdb, entered_review_hours_ago=48)

    assert await _sweep(realdb) == (1, 0)

    (instance,) = await _instances(realdb, invoice_id)
    assert instance.state == "active"
    # Created by the one owner, so it carries what that owner writes.
    assert created_late(instance)
    (step,) = await _open_approval_steps(realdb, instance.id)
    assert step.created_at == entered
    chain = get_chain_progress(instance)
    level0 = chain["levels"][0]
    assert chain["current_level"] == 0
    assert target in level0["approver_ids"]
    # The level has waited since the invoice entered review, not since the sweep.
    assert datetime.fromisoformat(level0["entered_at"]) == entered
    async with realdb.sessionmaker("a")() as s:
        actions = (
            (
                await s.execute(
                    select(AuditLog.action).where(
                        AuditLog.entity_id == invoice_id,
                        AuditLog.action == "invoice.approval_escalated",
                    )
                )
            )
            .scalars()
            .all()
        )
    assert actions == ["invoice.approval_escalated"]


async def test_a_review_not_yet_overdue_gets_its_instance_and_is_not_passed_on(realdb):
    target = await _active_chain(realdb)
    invoice_id, entered = await _stored_without_instance(realdb, entered_review_hours_ago=1)

    assert await _sweep(realdb) == (0, 0)

    (instance,) = await _instances(realdb, invoice_id)
    assert not get_chain_progress(instance)
    (step,) = await _open_approval_steps(realdb, instance.id)
    assert step.created_at == entered

    # A second sweep finds nothing to create and nothing due.
    assert await _sweep(realdb) == (0, 0)
    (again,) = await _instances(realdb, invoice_id)
    assert again.id == instance.id
    assert len(await _open_approval_steps(realdb, instance.id)) == 1

    # Once the level's hours have run from the recorded entry, it is passed on.
    assert await _sweep(realdb, now=entered + timedelta(hours=25)) == (1, 0)
    (escalated,) = await _instances(realdb, invoice_id)
    assert target in get_chain_progress(escalated)["levels"][0]["approver_ids"]


async def test_a_second_sweep_after_an_escalation_changes_nothing(realdb):
    await _active_chain(realdb)
    invoice_id, _ = await _stored_without_instance(realdb, entered_review_hours_ago=48)

    assert await _sweep(realdb) == (1, 0)
    (first,) = await _instances(realdb, invoice_id)

    assert await _sweep(realdb) == (0, 0)
    (second,) = await _instances(realdb, invoice_id)
    assert second.id == first.id
    assert second.state_data == first.state_data


async def test_with_no_recorded_entry_the_clock_is_the_rows_last_write(realdb):
    """Nothing in the trail says when it entered review. The row's last write is
    no earlier than that, so the level is not passed on before its time."""
    await _active_chain(realdb)
    invoice_id, _ = await _stored_without_instance(realdb)
    async with realdb.sessionmaker("a")() as s:
        last_written = (await s.get(Invoice, invoice_id)).updated_at

    assert await _sweep(realdb) == (0, 0)

    (instance,) = await _instances(realdb, invoice_id)
    (step,) = await _open_approval_steps(realdb, instance.id)
    assert step.created_at == last_written
    assert not get_chain_progress(instance)
    assert await _sweep(realdb, now=last_written + timedelta(hours=25)) == (1, 0)


async def test_a_workspace_with_no_active_workflow_is_skipped(realdb):
    async with realdb.sessionmaker("a")() as s:
        for definition in (await s.execute(select(WorkflowDefinition))).scalars():
            definition.is_active = False
        await s.commit()
        definitions = len((await s.execute(select(WorkflowDefinition.id))).all())
    invoice_id, _ = await _stored_without_instance(realdb, entered_review_hours_ago=48)

    assert await _sweep(realdb) == (0, 0)
    assert await _sweep(realdb) == (0, 0)

    assert await _instances(realdb, invoice_id) == []
    async with realdb.sessionmaker("a")() as s:
        assert len((await s.execute(select(WorkflowDefinition.id))).all()) == definitions
        assert (await s.get(Invoice, invoice_id)).status is InvoiceStatus.ready_for_review


async def test_a_workflow_with_no_chain_is_left_to_the_first_approval(realdb):
    """Without a chain nothing can be passed on, and the sweep's own pages never
    read the instance: freezing it here would only stop a later edit of the
    workflow reaching the invoice."""
    info = realdb.info("a")
    async with realdb.sessionmaker("a")() as s:
        for definition in (await s.execute(select(WorkflowDefinition))).scalars():
            definition.is_active = False
        s.add(
            WorkflowDefinition(
                organization_id=info.org_id,
                name="One approver",
                steps_config={"steps": [{"type": "approval", "config": {}}]},
                is_active=True,
                is_default=True,
            )
        )
        await s.commit()
    invoice_id, _ = await _stored_without_instance(realdb, entered_review_hours_ago=48)

    assert await _sweep(realdb) == (0, 0)

    assert await _instances(realdb, invoice_id) == []


async def test_an_invoice_outside_review_is_left_without_an_instance(realdb):
    """Only a review has a level waiting. A draft, or history, still gets its
    instance from the first write that needs it (decisions §891)."""
    await _active_chain(realdb)
    draft, _ = await _stored_without_instance(realdb, status=InvoiceStatus.new)
    paid, _ = await _stored_without_instance(realdb, status=InvoiceStatus.paid)

    assert await _sweep(realdb) == (0, 0)

    assert await _instances(realdb, draft) == []
    assert await _instances(realdb, paid) == []


async def test_a_sweep_beside_a_first_approval_leaves_one_instance(realdb):
    """A door creating the instance holds the invoice's row; the sweep waits for
    it, then finds the instance and creates no second one."""
    await _active_chain(realdb)
    invoice_id, _ = await _stored_without_instance(realdb, entered_review_hours_ago=48)
    info = realdb.info("a")

    async with realdb.sessionmaker("a")() as door:
        invoice = await door.get(Invoice, invoice_id)
        held = await ensure_workflow_instance(door, invoice)
        assert held is not None

        sweep = asyncio.create_task(_sweep(realdb))
        # The sweep's page still holds the invoice (the door has not committed),
        # so it goes on to the row lock and waits there.
        async with realdb.sessionmaker("a")() as watcher:
            for _ in range(200):
                waiting = await watcher.scalar(
                    text(
                        "SELECT count(*) FROM pg_stat_activity "
                        "WHERE datname = :db AND wait_event_type = 'Lock'"
                    ),
                    {"db": info.db_name},
                )
                if waiting:
                    break
                await asyncio.sleep(0.05)
            assert waiting, "the sweep never waited for the invoice's row"
        assert not sweep.done()
        await door.commit()

    # Overdue since the recorded entry, so the same sweep passes it on, on the
    # door's instance.
    assert await sweep == (1, 0)
    (instance,) = await _instances(realdb, invoice_id)
    assert instance.id == held.id
    assert len(await _open_approval_steps(realdb, instance.id)) == 1

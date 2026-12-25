"""Every invoice carries its workflow (decisions §891).

The steps frozen on an invoice's ``WorkflowInstance`` are what its approval, its
review rounds and its ERP push are recorded on. Every path that creates an
invoice freezes them in the same transaction; an invoice stored before that was
so gets them from the first write that needs them, and until then every page
answers as that write will.
"""

from __future__ import annotations

import ast
import asyncio
import uuid
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest
from sqlalchemy import delete, func, null, select

from app.models.invoice import Invoice, InvoiceStatus
from app.models.workflow import AuditLog, WorkflowDefinition, WorkflowInstance, WorkflowStep
from app.models.workflow_experiment import WorkflowExperiment
from tests.test_invoice_uploader_stamping import (
    APP_ROOT,
    _invoice_binding_names,
    _is_invoice_constructor,
)

HEADER = "invoice_number,vendor_name,amount,currency,invoice_date,due_date,status\n"

#: Construction sites whose function creates no workflow instance, keyed
#: ``path::function``; the value is why none is needed.
_NO_WORKFLOW: dict[str, str] = {}


# ---------------------------------------------------------------------------
# The guard
# ---------------------------------------------------------------------------


#: The engine's two doors that freeze a workflow: one invoice, or a file of
#: them together (decisions §943).
_CREATORS = frozenset({"create_workflow_instance", "create_workflow_instances"})


def _sites(source: str) -> list[tuple[str, bool]]:
    """``(function, creates an instance)`` per ``Invoice(...)`` in ``source``,
    judged on the innermost function around it."""
    tree = ast.parse(source)
    bindings = _invoice_binding_names(tree)
    found: list[tuple[str, bool]] = []

    def visit(node: ast.AST, scope: ast.AST) -> None:
        if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef):
            scope = node
        if isinstance(node, ast.Call) and _is_invoice_constructor(node.func, bindings):
            creates = any(
                isinstance(n, ast.Await)
                and isinstance(n.value, ast.Call)
                and getattr(n.value.func, "id", getattr(n.value.func, "attr", None)) in _CREATORS
                for n in ast.walk(scope)
            )
            found.append((getattr(scope, "name", "<module>"), creates))
        for child in ast.iter_child_nodes(node):
            visit(child, scope)

    visit(tree, tree)
    return found


def test_every_path_that_creates_an_invoice_gives_it_its_workflow():
    missing: list[str] = []
    seen = 0
    for module in sorted(APP_ROOT.rglob("*.py")):
        rel = module.relative_to(APP_ROOT.parent).as_posix()
        for function, creates in _sites(module.read_text()):
            seen += 1
            if not creates:
                missing.append(f"{rel}::{function}")
    assert seen >= 9, "the scan lost a known construction site"
    assert missing == sorted(_NO_WORKFLOW), (
        "call `workflow_engine.create_workflow_instance(s)` beside the Invoice(...), or declare "
        "the site in _NO_WORKFLOW with the reason (and drop an entry that no longer applies)"
    )


def test_the_scan_judges_the_function_around_the_invoice():
    imports = "from app.models.invoice import Invoice\n"
    lone = "async def a(db):\n    i = Invoice()\n"
    other = "async def b(db, i):\n    await create_workflow_instance(db, i)\n"
    assert _sites(imports + lone + other) == [("a", False)]
    assert _sites(imports + lone + "    await create_workflow_instance(db, i)\n") == [("a", True)]
    many = "    await create_workflow_instances(db, [i], definition=d)\n"
    assert _sites(imports + lone + many) == [("a", True)]


# ---------------------------------------------------------------------------
# The import
# ---------------------------------------------------------------------------


def _steps(realdb, **config) -> dict:
    users = realdb.info("a").users
    if not config:
        config = {
            "approver_strategy": "chain",
            "approval_chain": [
                {"name": "First", "approver_ids": [str(users["ap_manager"])]},
                {"name": "Second", "approver_ids": [str(users["cfo"])]},
            ],
        }
    return {
        "steps": [
            {"number": 1, "type": "approval", "name": "Approve", "enabled": True, "config": config}
        ]
    }


async def _active(realdb, steps: dict) -> uuid.UUID:
    async with realdb.sessionmaker("a")() as s:
        definition = WorkflowDefinition(
            name="Governing",
            steps_config=steps,
            is_active=True,
            is_default=True,
            organization_id=realdb.info("a").org_id,
        )
        s.add(definition)
        await s.commit()
        return definition.id


async def _import(c, *rows: str) -> dict:
    text = HEADER + "".join(f"{row}\n" for row in rows)
    resp = await c.post("/api/invoices/import-csv", files={"file": ("i.csv", text, "text/csv")})
    assert resp.status_code == 200, resp.text
    return resp.json()


async def _by_number(realdb) -> dict[str, tuple[Invoice, WorkflowInstance | None]]:
    async with realdb.sessionmaker("a")() as s:
        rows = await s.execute(
            select(Invoice, WorkflowInstance).outerjoin(
                WorkflowInstance, WorkflowInstance.invoice_id == Invoice.id
            )
        )
        return {inv.invoice_number: (inv, instance) for inv, instance in rows.all()}


async def _approve(realdb, role: str, invoice_id):
    async with realdb.client(key="a", role=role) as c:
        return await c.post(f"/api/invoices/{invoice_id}/approve", json={})


async def test_an_imported_invoice_needs_every_level_of_its_chain(realdb):
    await _active(realdb, _steps(realdb))
    async with realdb.client(key="a", role="admin") as c:
        result = await _import(c, "CSV-1,Harbour,100.00,USD,2026-01-15,2026-02-15,new")
        assert result["imported"] == 1, result
        invoice, _ = (await _by_number(realdb))["CSV-1"]
        done = await c.post(f"/api/invoices/{invoice.id}/complete")
        assert done.status_code == 200, done.text
        assert done.json()["status"] == "ready_for_review"
    early = await _approve(realdb, "cfo", invoice.id)
    assert early.status_code == 403, early.text
    first = await _approve(realdb, "ap_manager", invoice.id)
    assert first.status_code == 200, first.text
    assert first.json()["status"] == "ready_for_review"
    last = await _approve(realdb, "cfo", invoice.id)
    assert (last.status_code, last.json()["status"]) == (200, "approved")


async def test_every_imported_row_freezes_the_steps_and_history_is_over(realdb):
    steps = _steps(realdb)
    definition = await _active(realdb, steps)
    arm = _steps(realdb, approver_strategy="manual")
    async with realdb.sessionmaker("a")() as s:
        s.add(
            WorkflowExperiment(
                organization_id=realdb.info("a").org_id,
                name="Arms",
                workflow_definition_id=definition,
                config_a=arm,
                config_b=arm,
                status="running",
            )
        )
        await s.commit()
    async with realdb.client(key="a", role="admin") as c:
        await _import(
            c,
            "CSV-NEW,Harbour,1.00,USD,2026-01-15,2026-02-15,new",
            "CSV-REJ,Harbour,2.00,USD,2026-01-15,2026-02-15,rejected",
            "CSV-PAID,Harbour,3.00,USD,2026-01-15,2026-02-15,paid",
            "CSV-DONE,Harbour,4.00,USD,2026-01-15,2026-02-15,done",
        )
    rows = await _by_number(realdb)
    assert {number: instance and instance.state for number, (_, instance) in rows.items()} == {
        "CSV-NEW": "active",
        "CSV-REJ": "active",
        "CSV-PAID": "completed",
        "CSV-DONE": "completed",
    }
    live = {rows["CSV-NEW"][0].id, rows["CSV-REJ"][0].id}
    for invoice, instance in rows.values():
        # Only an invoice entering the workflow is evidence for an experiment.
        assert instance.steps_config_snapshot == (arm if invoice.id in live else steps)
        assert instance.correlation_id == invoice.correlation_id
    async with realdb.sessionmaker("a")() as s:
        assignments = (await s.execute(select(WorkflowExperiment.assignments))).scalar_one()
        assert set(assignments) == {str(i) for i in live}


# ---------------------------------------------------------------------------
# An invoice stored without one
# ---------------------------------------------------------------------------


async def _stored(realdb, status=InvoiceStatus.ready_for_review, **fields) -> uuid.UUID:
    async with realdb.sessionmaker("a")() as s:
        invoice = Invoice(
            invoice_number=f"OLD-{uuid.uuid4().hex[:8]}",
            vendor_name="Harbour",
            amount=Decimal("100.00"),
            currency="USD",
            status=status,
            uploaded_by_id=uuid.uuid4(),
            organization_id=realdb.info("a").org_id,
            **fields,
        )
        s.add(invoice)
        await s.commit()
        return invoice.id


async def _instances(realdb, invoice_id) -> list[WorkflowInstance]:
    async with realdb.sessionmaker("a")() as s:
        return list(
            (
                await s.execute(
                    select(WorkflowInstance).where(WorkflowInstance.invoice_id == invoice_id)
                )
            ).scalars()
        )


async def _shown(realdb, role: str, invoice_id) -> tuple[dict | None, bool]:
    """The page's Approve verdict for ``role``, and whether their queue has it."""
    async with realdb.client(key="a", role=role) as c:
        verdict = await c.get(f"/api/invoices/{invoice_id}/review-actions")
        assert verdict.status_code == 200, verdict.text
        queue = await c.get("/api/invoices", params={"awaiting_my_decision": "true"})
        assert queue.status_code == 200, queue.text
    return verdict.json()["approve"], str(invoice_id) in queue.text


async def test_the_pages_and_the_approval_agree_on_a_chain_not_started(realdb):
    await _active(realdb, _steps(realdb))
    invoice_id = await _stored(realdb)

    refused, queued = await _shown(realdb, "cfo", invoice_id)
    assert (refused and refused["code"], queued) == ("approval_not_named_approver", False)
    assert await _shown(realdb, "ap_manager", invoice_id) == (None, True)
    # Looking wrote nothing, and nor did a refused approval.
    early = await _approve(realdb, "cfo", invoice_id)
    assert early.status_code == 403
    assert early.json()["detail"]["code"] == refused["code"]
    assert await _instances(realdb, invoice_id) == []

    first = await _approve(realdb, "ap_manager", invoice_id)
    assert (first.status_code, first.json()["status"]) == (200, "ready_for_review")
    [instance] = await _instances(realdb, invoice_id)
    async with realdb.sessionmaker("a")() as s:
        # The step whose age the escalation sweep reads.
        open_steps = await s.scalar(
            select(func.count()).where(
                WorkflowStep.instance_id == instance.id, WorkflowStep.completed_at.is_(None)
            )
        )
    assert open_steps == 1
    assert await _shown(realdb, "cfo", invoice_id) == (None, True)
    last = await _approve(realdb, "cfo", invoice_id)
    assert (last.status_code, last.json()["status"]) == (200, "approved")
    assert len(await _instances(realdb, invoice_id)) == 1


async def test_an_approval_makes_no_workflow_where_there_is_none(realdb):
    """Nothing to freeze is nothing to enforce, and not a dead end."""
    async with realdb.sessionmaker("a")() as s:
        for definition in (await s.execute(select(WorkflowDefinition))).scalars():
            definition.is_active = False
        before = await s.scalar(select(func.count()).select_from(WorkflowDefinition))
        await s.commit()
    invoice_id = await _stored(realdb)
    resp = await _approve(realdb, "ap_manager", invoice_id)
    assert (resp.status_code, resp.json()["status"]) == (200, "approved")
    assert await _instances(realdb, invoice_id) == []
    async with realdb.sessionmaker("a")() as s:
        assert await s.scalar(select(func.count()).select_from(WorkflowDefinition)) == before


async def test_a_rejection_and_a_recall_each_start_a_new_review_round(realdb):
    """Links to approve carry their round, so one from before it stops working."""
    from app.services.review import review_round_of

    await _active(realdb, _steps(realdb, approver_strategy="manual"))
    rejected = await _stored(realdb)
    approved = await _stored(
        realdb, InvoiceStatus.approved, approved_by="Someone", approved_by_user_id=uuid.uuid4()
    )
    async with realdb.client(key="a", role="ap_manager") as c:
        for url in (f"{rejected}/reject", f"{approved}/recall-approval"):
            resp = await c.post(f"/api/invoices/{url}", json={"reason": "Wrong amount"})
            assert resp.status_code == 200, resp.text
    async with realdb.sessionmaker("a")() as s:
        rows = [await s.get(Invoice, i) for i in (rejected, approved)]
        assert [await review_round_of(s, row) for row in rows] == [1, 1]
        # Counted on the row as well as on the instance (decisions §956).
        assert [row.review_round for row in rows] == [1, 1]


async def test_a_round_is_counted_where_the_workspace_has_no_workflow(realdb):
    """No active workflow, so no instance to count on: a rejection and a recall
    still start a new round, on the invoice's own row, and a link minted in
    the earlier round stops verifying (decisions §956)."""
    from app.services.review import approval_message_facts, review_round_of

    async with realdb.sessionmaker("a")() as s:
        for definition in (await s.execute(select(WorkflowDefinition))).scalars():
            definition.is_active = False
        await s.commit()
    rejected = await _stored(realdb)
    approved = await _stored(
        realdb, InvoiceStatus.approved, approved_by="Someone", approved_by_user_id=uuid.uuid4()
    )
    async with realdb.sessionmaker("a")() as s:
        before = {
            i: await approval_message_facts(s, await s.get(Invoice, i))
            for i in (rejected, approved)
        }
    async with realdb.client(key="a", role="ap_manager") as c:
        for url in (f"{rejected}/reject", f"{approved}/recall-approval"):
            resp = await c.post(f"/api/invoices/{url}", json={"reason": "Wrong amount"})
            assert resp.status_code == 200, resp.text
    assert await _instances(realdb, rejected) == []
    assert await _instances(realdb, approved) == []
    async with realdb.sessionmaker("a")() as s:
        for invoice_id in (rejected, approved):
            row = await s.get(Invoice, invoice_id)
            assert row.review_round == 1
            assert await review_round_of(s, row) == 1
            assert await approval_message_facts(s, row) != before[invoice_id]


async def test_a_draft_is_submitted_by_its_own_entitys_workflow(realdb):
    """Whether `/complete` sends a draft to a person is read from the steps its
    instance will freeze, not from another entity's."""
    from app.models.entity import Entity

    off = {"number": 1, "type": "approval", "name": "A", "enabled": False, "config": {}}
    await _active(realdb, {"steps": [off]})
    async with realdb.sessionmaker("a")() as s:
        entity = Entity(name="Branch", slug="branch", organization_id=realdb.info("a").org_id)
        s.add(entity)
        await s.flush()
        s.add(
            WorkflowDefinition(
                name="Branch",
                steps_config=_steps(realdb),
                is_active=True,
                entity_id=entity.id,
                organization_id=realdb.info("a").org_id,
            )
        )
        await s.commit()
        entity_id = entity.id
    draft = await _stored(realdb, InvoiceStatus.new, entity_id=entity_id)
    async with realdb.client(key="a", role="admin") as c:
        resp = await c.post(f"/api/invoices/{draft}/complete")
    assert (resp.status_code, resp.json().get("status")) == (200, "ready_for_review"), resp.text
    [instance] = await _instances(realdb, draft)
    assert instance.steps_config_snapshot == _steps(realdb)


@pytest.mark.parametrize("status", [InvoiceStatus.approved, InvoiceStatus.failed])
async def test_a_push_has_somewhere_to_record_its_claim(realdb, status):
    from app.services.erp import reset_erp_push_budget

    await _active(realdb, _steps(realdb))
    invoice_id = await _stored(realdb, status, approved_by="Someone")
    async with realdb.sessionmaker("a")() as s:
        await reset_erp_push_budget(s, invoice_id)
        await s.commit()
    [instance] = await _instances(realdb, invoice_id)
    assert instance.state_data["erp_retries"] == 0


# ---------------------------------------------------------------------------
# Facts recorded on the workflow, for an invoice stored without one
# ---------------------------------------------------------------------------


def _floor(realdb, strategy: str) -> dict:
    """An approval step that lets the amount floor approve what is under 500."""
    config: dict = {"approver_strategy": strategy, "auto_approve_below": "500"}
    if strategy == "chain":
        cfo = str(realdb.info("a").users["cfo"])
        config["approval_chain"] = [{"name": "First", "approver_ids": [cfo]}]
    return _steps(realdb, **config)


async def _invoice(realdb, invoice_id) -> Invoice:
    async with realdb.sessionmaker("a")() as s:
        return await s.get(Invoice, invoice_id)


async def _key(realdb, invoice_id, door: str) -> None:
    async with realdb.client(key="a", role="ap_manager") as c:
        if door == "bulk":
            moved = await c.post(
                "/api/invoices/bulk/status", json={"ids": [str(invoice_id)], "status": "new"}
            )
            assert (moved.status_code, moved.json()["updated"]) == (200, 1), moved.text
        if door == "lines":
            line = {"description": "Berth", "quantity": "1", "unit_price": "250", "total": "250"}
            keyed = await c.put(f"/api/invoices/{invoice_id}/line-items", json=[line])
        else:
            keyed = await c.patch(f"/api/invoices/{invoice_id}", json={"amount": "250.00"})
        assert keyed.status_code == 200, keyed.text


async def _complete(realdb, invoice_id, role: str = "ap_manager") -> str:
    async with realdb.client(key="a", role=role) as c:
        resp = await c.post(f"/api/invoices/{invoice_id}/complete")
    assert resp.status_code == 200, resp.text
    return resp.json()["status"]


@pytest.mark.parametrize("strategy", ["manual", "chain"])
@pytest.mark.parametrize("door", ["edit", "bulk", "lines"])
async def test_a_bill_keyed_by_hand_is_signed_by_someone_else(realdb, door, strategy):
    await _active(realdb, _floor(realdb, strategy))
    invoice_id = await _stored(realdb, InvoiceStatus.failed)
    await _key(realdb, invoice_id, door)
    [instance] = await _instances(realdb, invoice_id)
    assert (instance.state, instance.state_data["keyed_by_hand"]) == ("active", True)
    keyer = str(realdb.info("a").users["ap_manager"])
    assert (await _invoice(realdb, invoice_id)).segregation_actor_ids == [keyer]

    assert await _complete(realdb, invoice_id) == "ready_for_review"
    refused = await _approve(realdb, "ap_manager", invoice_id)
    assert refused.status_code == 403, refused.text
    signed = await _approve(realdb, "cfo", invoice_id)
    assert (signed.status_code, signed.json()["status"]) == (200, "approved")


@pytest.mark.parametrize("door", ["edit", "bulk"])
async def test_the_keyer_is_a_preparer_where_there_is_no_workflow(realdb, door):
    async with realdb.sessionmaker("a")() as s:
        for definition in (await s.execute(select(WorkflowDefinition))).scalars():
            definition.is_active = False
        await s.commit()
    invoice_id = await _stored(realdb, InvoiceStatus.failed)
    await _key(realdb, invoice_id, door)
    keyer = str(realdb.info("a").users["ap_manager"])
    assert (await _invoice(realdb, invoice_id)).segregation_actor_ids == [keyer]
    assert await _instances(realdb, invoice_id) == []


async def _trail(realdb, invoice_id, *rows: tuple[str, str, dict]) -> None:
    """What the audit trail holds of an invoice, one ``(role, action, details)``
    a minute apart."""
    async with realdb.sessionmaker("a")() as s:
        invoice = await s.get(Invoice, invoice_id)
        start = datetime.now(UTC) - timedelta(days=1)
        for n, (role, action, details) in enumerate(rows):
            s.add(
                AuditLog(
                    correlation_id=invoice.correlation_id,
                    organization_id=invoice.organization_id,
                    actor_id=realdb.info("a").users[role],
                    action=action,
                    entity_type="invoice",
                    entity_id=invoice.id,
                    details=details,
                    created_at=start + timedelta(minutes=n),
                )
            )
        await s.commit()


_MOVED = {"old_status": "failed", "new_status": "new"}
_TRAILS = {
    "edit": [("ap_manager", "invoice.manual_entry_started", {"via": "edit", **_MOVED})],
    "bulk": [
        ("ap_clerk", "invoice.manual_entry_started", {"via": "bulk_status", **_MOVED}),
        ("ap_manager", "invoice.edited", {"changes": {}}),
    ],
}
#: Keyed and submitted by one person, sent back, and keyed again by another.
_SECOND_DRAFT = [
    ("ap_clerk", "invoice.manual_entry_started", {"via": "edit", **_MOVED}),
    ("ap_clerk", "invoice.submitted_for_review", {"new_status": "ready_for_review"}),
    ("cfo", "invoice.rejected", {"new_status": "rejected"}),
    ("cfo", "invoice.status_changed", {"new_status": "new"}),
    ("ap_manager", "invoice.edited", {"changes": {}}),
]


@pytest.mark.parametrize("strategy", ["manual", "chain"])
@pytest.mark.parametrize("trail", ["edit", "bulk"])
async def test_a_draft_the_trail_says_was_keyed_goes_to_someone_else(realdb, trail, strategy):
    """The trail is the record of a bill keyed before its workflow held one."""
    await _active(realdb, _floor(realdb, strategy))
    invoice_id = await _stored(realdb, InvoiceStatus.new)
    await _trail(realdb, invoice_id, *_TRAILS[trail])
    # Whoever submits it.
    assert await _complete(realdb, invoice_id, "admin") == "ready_for_review"
    keyer = str(realdb.info("a").users["ap_manager"])
    assert (await _invoice(realdb, invoice_id)).segregation_actor_ids == [keyer]
    assert (await _approve(realdb, "ap_manager", invoice_id)).status_code == 403
    assert (await _approve(realdb, "cfo", invoice_id)).status_code == 200


async def test_the_trail_names_everyone_who_keyed_a_bill_sent_back_to_draft(realdb):
    await _active(realdb, _floor(realdb, "manual"))
    invoice_id = await _stored(realdb, InvoiceStatus.new)
    await _trail(realdb, invoice_id, *_SECOND_DRAFT)
    assert await _complete(realdb, invoice_id, "admin") == "ready_for_review"
    users = realdb.info("a").users
    keyers = {str(users["ap_clerk"]), str(users["ap_manager"])}
    assert set((await _invoice(realdb, invoice_id)).segregation_actor_ids) == keyers
    assert (await _approve(realdb, "ap_manager", invoice_id)).status_code == 403
    assert (await _approve(realdb, "cfo", invoice_id)).status_code == 200


async def test_the_trail_names_who_keyed_a_bill_already_in_review(realdb):
    """Its keyer, and not a reviewer who corrected it once it was submitted."""
    await _active(realdb, _steps(realdb, approver_strategy="manual"))
    submitted = ("ap_clerk", "invoice.submitted_for_review", {"new_status": "ready_for_review"})
    corrected = ("cfo", "invoice.edited", {"changes": {}})
    invoice_id = await _stored(realdb)
    await _trail(realdb, invoice_id, *_TRAILS["bulk"], submitted, corrected)
    refused = await _approve(realdb, "ap_manager", invoice_id)
    assert refused.status_code == 403, refused.text
    assert refused.json()["detail"]["code"] == "approval_segregation"
    signed = await _approve(realdb, "cfo", invoice_id)
    assert (signed.status_code, signed.json()["status"]) == (200, "approved")
    keyer = str(realdb.info("a").users["ap_manager"])
    assert (await _invoice(realdb, invoice_id)).segregation_actor_ids == [keyer]


def test_the_trail_names_its_keyers_once_each_in_the_order_they_keyed():
    """``keyers_in_trail``, the one reading of the trail (decisions §891, §955)."""
    from app.services.workflow_engine import keyers_in_trail

    clerk, manager, cfo = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    started = "invoice.manual_entry_started"
    assert keyers_in_trail([("invoice.edited", manager, {})]) == ()
    assert keyers_in_trail([(started, clerk, {"via": "bulk_status", **_MOVED})]) == ()
    trail = [
        (started, clerk, {"via": "edit", **_MOVED}),
        ("invoice.edited", clerk, {"changes": {}}),
        ("invoice.submitted_for_review", clerk, {"new_status": "ready_for_review"}),
        ("invoice.edited", cfo, {"changes": {}}),
        ("invoice.status_changed", cfo, {"new_status": "new"}),
        ("invoice.line_items_edited", manager, None),
        (started, None, {"via": "edit", **_MOVED}),
    ]
    assert keyers_in_trail(trail) == (clerk, manager)


async def _verdict_and_door(realdb, role: str, invoice_id) -> tuple[dict | None, dict | None]:
    """The page's Approve refusal for ``role`` and what the door then answers."""
    refused, _ = await _shown(realdb, role, invoice_id)
    door = await _approve(realdb, role, invoice_id)
    return refused, (door.json()["detail"] if door.status_code != 200 else None)


@pytest.mark.parametrize("workflow", ["manual", "auto", "chain", "none"])
async def test_the_page_refuses_the_keyer_the_trail_names_as_the_door_does(realdb, workflow):
    """An invoice in review with no instance yet: the door stamps the trail's
    keyer before judging, so the page, the queue and the door all refuse them,
    and looking writes nothing (decisions §955). Under ``auto`` the queue
    offers the invoice to every approver the door accepts, so its absence is
    the verdict's; ``manual`` routes to the assignee alone."""
    if workflow == "none":
        async with realdb.sessionmaker("a")() as s:
            for definition in (await s.execute(select(WorkflowDefinition))).scalars():
                definition.is_active = False
            await s.commit()
    else:
        await _active(
            realdb,
            _steps(realdb, approver_strategy=workflow) if workflow != "chain" else _steps(realdb),
        )
    invoice_id = await _stored(realdb)
    await _trail(realdb, invoice_id, *_TRAILS["edit"])

    refused, queued = await _shown(realdb, "ap_manager", invoice_id)
    assert refused is not None and refused["code"] == "approval_segregation"
    assert queued is False
    # Looking wrote nothing.
    assert await _instances(realdb, invoice_id) == []
    assert (await _invoice(realdb, invoice_id)).segregation_actor_ids is None

    door = await _approve(realdb, "ap_manager", invoice_id)
    assert door.status_code == 403, door.text
    assert door.json()["detail"]["code"] == refused["code"]
    if workflow != "chain":
        # Under a chain the door judges the instance it has just created, the
        # page none; the code is the contract (§891).
        assert door.json()["detail"].get("params") == refused.get("params")


async def test_the_page_and_the_door_agree_for_everyone_else_on_a_keyed_bill(realdb):
    """The control: the trail's keyer is the only one it refuses. ``auto``,
    whose queue holds the invoice for every approver the door accepts
    (``manual`` routes to the assignee alone, so no queue would hold it)."""
    await _active(realdb, _steps(realdb, approver_strategy="auto"))
    invoice_id = await _stored(realdb)
    await _trail(realdb, invoice_id, *_TRAILS["bulk"])
    assert await _shown(realdb, "cfo", invoice_id) == (None, True)
    refused, door = await _verdict_and_door(realdb, "ap_manager", invoice_id)
    assert refused is not None and door is not None
    assert (refused["code"], door["code"]) == ("approval_segregation", "approval_segregation")
    signed = await _approve(realdb, "cfo", invoice_id)
    assert (signed.status_code, signed.json()["status"]) == (200, "approved")


async def test_the_keyer_the_trail_names_cannot_be_assigned_to_review_it(realdb):
    """Routing reads the set the approval will: the picker leaves the keyer
    out and assigning them is refused (decisions §680, §955)."""
    await _active(realdb, _steps(realdb, approver_strategy="manual"))
    invoice_id = await _stored(realdb)
    await _trail(realdb, invoice_id, *_TRAILS["edit"])
    users = realdb.info("a").users
    async with realdb.client(key="a", role="admin") as c:
        picker = await c.get(
            "/api/invoices/assignable-reviewers", params={"invoice_id": str(invoice_id)}
        )
        assert picker.status_code == 200, picker.text
        offered = {row["id"] for row in picker.json()}
        assert str(users["ap_manager"]) not in offered
        assert str(users["cfo"]) in offered
        refused = await c.post(
            f"/api/invoices/{invoice_id}/assign", json={"user_id": str(users["ap_manager"])}
        )
    assert refused.status_code == 409, refused.text
    assert refused.json()["detail"]["code"] == "review_assignee_segregated"
    assert await _instances(realdb, invoice_id) == []


async def test_the_queue_reads_the_trail_once_for_a_page(realdb, monkeypatch):
    """No query per row: the keyers of every instance-less invoice on the page
    are read together (decisions §955). ``auto``, so every row is the
    caller's turn and reaches the verdict (``manual`` routes to the assignee
    alone, and the queue would judge none)."""
    from app.services import workflow_engine

    await _active(realdb, _steps(realdb, approver_strategy="auto"))
    keyed = [await _stored(realdb) for _ in range(3)]
    for invoice_id in keyed:
        await _trail(realdb, invoice_id, *_TRAILS["edit"])
    calls: list[int] = []
    real = workflow_engine.recorded_keyers_by_invoice

    async def counted(db, invoices):
        calls.append(len(invoices))
        return await real(db, invoices)

    monkeypatch.setattr(workflow_engine, "recorded_keyers_by_invoice", counted)
    async with realdb.client(key="a", role="ap_manager") as c:
        queue = await c.get("/api/invoices", params={"awaiting_my_decision": "true"})
    assert queue.status_code == 200, queue.text
    assert not any(str(i) in queue.text for i in keyed)
    # One read for the queue's rows (and at most one more for the page's own),
    # never one per row.
    read = [n for n in calls if n]
    assert read and len(read) <= 2 and max(read) >= 3, calls


@pytest.mark.parametrize("strategy", ["manual", "chain"])
@pytest.mark.parametrize("earlier", ["none", "push", "rejection"])
async def test_a_draft_stored_without_a_workflow_goes_to_a_person(realdb, strategy, earlier):
    """Whichever write gave it one, and whatever an experiment is trying."""
    from app.services.erp import reset_erp_push_budget

    steps = _floor(realdb, strategy)
    definition = await _active(realdb, steps)
    async with realdb.sessionmaker("a")() as s:
        s.add(
            WorkflowExperiment(
                organization_id=realdb.info("a").org_id,
                name="Arms",
                workflow_definition_id=definition,
                config_a=steps,
                config_b=steps,
                status="running",
            )
        )
        await s.commit()
    invoice_id = await _stored(
        realdb,
        InvoiceStatus.ready_for_review if earlier == "rejection" else InvoiceStatus.new,
    )
    if earlier == "push":
        async with realdb.sessionmaker("a")() as s:
            await reset_erp_push_budget(s, invoice_id)
            await s.commit()
    if earlier == "rejection":
        async with realdb.client(key="a", role="cfo") as c:
            resp = await c.post(f"/api/invoices/{invoice_id}/reject", json={"reason": "Wrong"})
            assert resp.status_code == 200, resp.text
            moved = await c.post(
                "/api/invoices/bulk/status", json={"ids": [str(invoice_id)], "status": "new"}
            )
            assert moved.json()["updated"] == 1, moved.text
    assert await _complete(realdb, invoice_id) == "ready_for_review"
    [instance] = await _instances(realdb, invoice_id)
    assert instance.state_data["created_late"] is True


async def test_the_amount_floor_still_approves_an_invoice_created_with_its_workflow(realdb):
    await _active(realdb, _floor(realdb, "manual"))
    async with realdb.client(key="a", role="admin") as c:
        await _import(c, "CSV-F,Harbour,100.00,USD,2026-01-15,2026-02-15,new")
    invoice, instance = (await _by_number(realdb))["CSV-F"]
    assert not instance.state_data
    async with realdb.sessionmaker("a")() as s:
        unset = select(WorkflowInstance.id).where(
            WorkflowInstance.id == instance.id, WorkflowInstance.state_data.is_(null())
        )
        assert await s.scalar(unset) == instance.id
    assert await _complete(realdb, invoice.id, "cfo") == "approved"


async def test_a_read_never_approves_an_invoice_whose_workflow_came_late(realdb, monkeypatch):
    from app.services.workflow_engine import ensure_workflow_instance
    from tests.test_invoice_clerk_entry import PDF, _clerk_create, _manager_reads

    async with realdb.client(key="a", role="ap_manager") as c:
        invoice_id = await _clerk_create(c, "LATE-READ")
        filed = await c.post(f"/api/invoices/{invoice_id}/file", files={"file": PDF})
        assert filed.status_code == 201, filed.text
    async with realdb.sessionmaker("a")() as s:
        await s.execute(
            delete(WorkflowInstance).where(WorkflowInstance.invoice_id == uuid.UUID(invoice_id))
        )
        await ensure_workflow_instance(s, await s.get(Invoice, uuid.UUID(invoice_id)))
        await s.commit()
    row, audit = await _manager_reads(realdb, monkeypatch, invoice_id)
    assert row.status is InvoiceStatus.ready_for_review
    assert audit.details["auto_approve_suppressed"] == "workflow_created_late"


async def test_an_approval_holds_nothing_while_its_document_is_read(realdb, monkeypatch):
    """The document is fetched for the similar-invoice store once the approval
    has committed, from the figures it committed."""
    from app.services import review
    from app.services.post_commit import drain_post_commit

    reading, release, stored = asyncio.Event(), asyncio.Event(), []

    async def fetch(invoice):
        reading.set()
        await release.wait()
        return b"%PDF-1.4"

    async def store(db, invoice, *, file_bytes):
        stored.append((invoice.id, invoice.amount, file_bytes, db.in_transaction()))

    monkeypatch.setattr(review, "_fetch_invoice_bytes", fetch)
    monkeypatch.setattr(review, "store_embedding", store)
    definition = await _active(realdb, _steps(realdb))
    invoice_id = await _stored(realdb, file_key="a/b/c.pdf")
    try:
        async with realdb.client(key="a", role="ap_manager") as c:
            resp = await asyncio.wait_for(
                c.post(f"/api/invoices/{invoice_id}/approve", json={"amount": "120"}),
                20,
            )
        assert resp.status_code == 200, resp.text
        await asyncio.wait_for(reading.wait(), 5)
        assert stored == []
        async with realdb.client(key="a", role="admin") as c:
            saved = await asyncio.wait_for(
                c.patch(f"/api/workflows/{definition}", json={"name": "Renamed"}), 20
            )
        assert saved.status_code == 200, saved.text
    finally:
        release.set()
        await drain_post_commit()
    assert stored == [(invoice_id, Decimal("120.00"), b"%PDF-1.4", False)]


async def test_a_refused_approval_reads_no_document(realdb, monkeypatch):
    from app.services import review
    from app.services.post_commit import drain_post_commit

    fetched = []
    monkeypatch.setattr(review, "_fetch_invoice_bytes", lambda invoice: fetched.append(invoice))
    await _active(realdb, _steps(realdb))
    invoice_id = await _stored(realdb, file_key="a/b/c.pdf")
    assert (await _approve(realdb, "cfo", invoice_id)).status_code == 403
    await drain_post_commit()
    assert fetched == []


async def test_an_approved_invoices_document_is_stored_with_its_corrected_figures(
    realdb, monkeypatch
):
    from app.models.invoice_embedding import InvoiceEmbedding
    from app.services import rag, review
    from app.services.post_commit import drain_post_commit

    async def fetch(invoice):
        return b"%PDF-1.4"

    monkeypatch.setattr(review, "_fetch_invoice_bytes", fetch)
    monkeypatch.setattr(rag, "extract_invoice_text", lambda file_bytes: "Berth hire, 120.00")
    await _active(realdb, _steps(realdb, approver_strategy="manual"))
    ids = [await _stored(realdb, file_key=f"a/{n}/c.pdf") for n in range(3)]
    async with realdb.client(key="a", role="cfo") as c:
        one = await c.post(f"/api/invoices/{ids[0]}/approve", json={"amount": "120"})
        assert one.status_code == 200, one.text
        rest = await c.post(
            "/api/invoices/bulk/status",
            json={"ids": [str(i) for i in ids[1:]], "status": "approved"},
        )
        assert rest.json()["updated"] == 2, rest.text
    await drain_post_commit()
    async with realdb.sessionmaker("a")() as s:
        rows = (await s.execute(select(InvoiceEmbedding))).scalars().all()
    figures = {row.invoice_id: Decimal(row.corrected_fields["amount"]) for row in rows}
    assert figures == dict(zip(ids, map(Decimal, ("120", "100", "100")), strict=True))


async def test_a_slow_document_never_puts_back_figures_an_approval_corrected(realdb, monkeypatch):
    from app.models.invoice_embedding import InvoiceEmbedding
    from app.services import rag, review

    invoice_id = await _stored(realdb, file_key="a/b/c.pdf")

    async def fetch(invoice):
        # The next approver corrects the amount while the document is read.
        async with realdb.sessionmaker("a")() as s:
            (await s.get(Invoice, invoice_id)).amount = Decimal("120.00")
            await s.commit()
        return b"%PDF-1.4"

    monkeypatch.setattr(review, "_fetch_invoice_bytes", fetch)
    monkeypatch.setattr(rag, "extract_invoice_text", lambda file_bytes: "Berth hire")
    async with realdb.sessionmaker("a")() as s:
        bind = s.bind
    await review._store_embedding_of(bind, invoice_id, asyncio.Lock())
    async with realdb.sessionmaker("a")() as s:
        row = (await s.execute(select(InvoiceEmbedding))).scalar_one()
    assert Decimal(row.corrected_fields["amount"]) == Decimal("120.00")


async def test_the_round_read_takes_the_larger_of_the_row_and_the_instance(monkeypatch):
    """The previous release counts a round on the instance alone while a deploy
    rolls, so the read takes the larger of the two: a row left one round behind
    must not revive a link from the round that rejection ended (decisions §956).
    No database: the instance lookup is stubbed."""
    from types import SimpleNamespace

    from app.services import review

    held: dict = {}

    async def _instance(_db, _invoice_id):
        return SimpleNamespace(state_data=held)

    monkeypatch.setattr(review, "get_workflow_instance", _instance)
    row = SimpleNamespace(id=uuid.uuid4(), review_round=1)
    held.update({"rejection_count": 2, "recall_count": 1})
    assert await review.review_round_of(None, row) == 3
    held.clear()
    assert await review.review_round_of(None, row) == 1
    review.start_review_round(row)
    assert row.review_round == 2
    assert await review.review_round_of(None, row) == 2

"""Every invoice carries its workflow (decisions §891).

The steps frozen on an invoice's ``WorkflowInstance`` are what its approval, its
review rounds and its ERP push are recorded on. Every path that creates an
invoice freezes them in the same transaction; an invoice stored before that was
so gets them from the first write that needs them, and until then every page
answers as that write will.
"""

from __future__ import annotations

import ast
import uuid
from decimal import Decimal

import pytest
from sqlalchemy import func, select

from app.models.invoice import Invoice, InvoiceStatus
from app.models.workflow import WorkflowDefinition, WorkflowInstance, WorkflowStep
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
                and getattr(n.value.func, "id", getattr(n.value.func, "attr", None))
                == "create_workflow_instance"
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
        "call `workflow_engine.create_workflow_instance` beside the Invoice(...), or declare "
        "the site in _NO_WORKFLOW with the reason (and drop an entry that no longer applies)"
    )


def test_the_scan_judges_the_function_around_the_invoice():
    imports = "from app.models.invoice import Invoice\n"
    lone = "async def a(db):\n    i = Invoice()\n"
    other = "async def b(db, i):\n    await create_workflow_instance(db, i)\n"
    assert _sites(imports + lone + other) == [("a", False)]
    assert _sites(imports + lone + "    await create_workflow_instance(db, i)\n") == [("a", True)]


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
        assert [await review_round_of(s, i) for i in (rejected, approved)] == [1, 1]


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

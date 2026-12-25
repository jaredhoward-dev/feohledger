"""Every door that stores workflow steps holds an approval step to one schema
(``schemas/workflow.ApprovalStepConfig``, ``docs/decisions.md`` §883).

An import used to check a level's amounts only, so a count of null or a list
that is no list was stored, and the approval of every invoice on it then failed.
"""

from __future__ import annotations

import ast
import json
import uuid
from decimal import Decimal
from pathlib import Path

import pytest

from app.models.invoice import Invoice, InvoiceStatus
from app.models.workflow import WorkflowDefinition, WorkflowInstance, WorkflowVersion
from app.models.workflow_experiment import WorkflowExperiment
from app.schemas.workflow import ApprovalLevelConfig, ApprovalStepConfig

APP = Path(__file__).resolve().parents[1] / "app"
SOMEONE = "0f8fad5b-d9cb-469f-a165-70867728950e"
CODE = "workflow_approval_invalid"
SECRET = "do-not-echo-me"

BAD_LEVEL = [
    ("required_approvals", None),
    ("required_approvals", SECRET),
    ("required_approvals", "2"),
    ("required_approvals", 0),
    ("required_approvals", -1),
    ("required_approvals", True),
    ("required_approvals", 1.5),
    ("approver_ids", None),
    ("approver_ids", 0),
    ("approver_ids", False),
    ("approver_ids", SOMEONE),
    ("approver_ids", {}),
    ("approver_ids", [None]),
    ("approver_ids", [SECRET]),
    ("approver_ids", [SOMEONE.upper()]),
    ("approver_ids", [SOMEONE.replace("-", "")]),
    ("parallel_mode", None),
    ("parallel_mode", SECRET),
    ("escalation_hours", 0),
    ("escalation_hours", "24"),
    ("escalation_hours", True),
    ("escalation_to_user_ids", None),
    ("escalation_to_user_ids", [SECRET]),
    ("min_amount", SECRET),
    ("max_amount", True),
    ("max_amount", "NaN"),
    ("routing_rules", None),
    ("routing_rules", [{"field": SECRET, "operator": "eq", "value": "x"}]),
]
BAD_STEP = [
    ("approver_ids", None),
    ("approver_ids", [SECRET]),
    ("approver_strategy", None),
    ("approver_strategy", "specifc"),
    ("approval_chain", None),
    ("approval_chain", {}),
    ("max_invoice_amount", SECRET),
    ("require_cfo_above", True),
    ("auto_approve_below", "Infinity"),
    ("require_segregation", "false"),
    ("required", 0),
]


def _step(**config) -> dict:
    return {
        "number": 2,
        "type": "approval",
        "name": "Sign-off",
        "enabled": True,
        "config": {"approver_strategy": "specific", "approver_ids": [SOMEONE], **config},
    }


def _chain(**second_level) -> dict:
    """A two-level chain whose second level is as given."""
    return _step(
        approver_strategy="chain",
        approver_ids=[],
        approval_chain=[{"name": "First"}, {"name": "Second", **second_level}],
    )


def _document(*steps) -> dict:
    return {"schema_version": 1, "name": "From a file", "steps_config": {"steps": list(steps)}}


async def _import(c, *steps):
    return await c.post("/api/workflows/import", json={"definition": _document(*steps)})


def _refused(resp, status: int, *, level: int | None, field: str, **more) -> dict:
    assert resp.status_code == status, resp.text
    detail = resp.json()["detail"]
    assert detail["code"] == CODE
    assert detail["params"] == {"step": 2, "level": level, "field": field, **more}
    assert field in detail["message"]
    assert SECRET not in resp.text
    return detail


async def _stored(realdb, steps_config: dict, *, active=False) -> uuid.UUID:
    """A definition written past every door, as one stored before §883."""
    async with realdb.sessionmaker("a")() as s:
        definition = WorkflowDefinition(
            name=f"old-{uuid.uuid4().hex[:6]}",
            steps_config=steps_config,
            is_active=active,
            organization_id=realdb.info("a").org_id,
        )
        s.add(definition)
        await s.commit()
        return definition.id


async def _invoice_on(realdb, definition_id: uuid.UUID, steps_config: dict) -> uuid.UUID:
    async with realdb.sessionmaker("a")() as s:
        invoice = Invoice(
            invoice_number=f"INV-{uuid.uuid4().hex[:8]}",
            vendor_name="Harbour Freight Lines",
            amount=Decimal("100.00"),
            currency="USD",
            status=InvoiceStatus.ready_for_review,
            uploaded_by_id=uuid.uuid4(),
            organization_id=realdb.info("a").org_id,
        )
        s.add(invoice)
        await s.flush()
        s.add(
            WorkflowInstance(
                definition_id=definition_id,
                invoice_id=invoice.id,
                steps_config_snapshot=steps_config,
            )
        )
        await s.commit()
        return invoice.id


# ---------------------------------------------------------------------------
# The import
# ---------------------------------------------------------------------------


async def test_an_import_refuses_each_bad_value_and_names_where_it_is(realdb):
    async with realdb.client(key="a", role="admin") as c:
        before = (await c.get("/api/workflows")).json()["total"]
        for field, value in BAD_LEVEL:
            _refused(await _import(c, _chain(**{field: value})), 422, level=2, field=field)
        for field, value in BAD_STEP:
            _refused(await _import(c, _step(**{field: value})), 422, level=None, field=field)
        not_an_object = _step(approver_strategy="chain", approval_chain=[{}, None])
        _refused(await _import(c, not_an_object), 422, level=2, field="approval_chain")
        assert (await c.get("/api/workflows")).json()["total"] == before


async def test_an_import_lists_every_problem_beside_the_first(realdb):
    async with realdb.client(key="a", role="admin") as c:
        resp = await _import(
            c,
            {"number": 1, "type": "condition", "name": "If", "config": {"rules": []}},
            _chain(required_approvals=None, approver_ids=None),
        )
    detail = _refused(resp, 422, level=2, field="approver_ids")
    listed = " ".join(detail["errors"])
    assert "required_approvals" in listed and "approver_ids" in listed and "rules" in listed


@pytest.mark.parametrize("bad", [{"required_approvals": None}, {"approver_ids": None}])
async def test_an_invoice_on_a_level_stored_before_the_check_still_fails_closed(realdb, bad):
    """What the import used to let in. The snapshot is not mended: the approval
    is refused with where the fault is (§885), and nothing is approved."""
    config = {"steps": [_step(approver_strategy="chain", approval_chain=[bad])]}
    invoice_id = await _invoice_on(realdb, await _stored(realdb, config), config)
    async with realdb.client(key="a", role="ap_manager") as c:
        resp = await c.post(f"/api/invoices/{invoice_id}/approve", json={})
    _refused(resp, 409, level=1, field=next(iter(bad)), way_out="replace_steps")
    async with realdb.sessionmaker("a")() as s:
        assert (await s.get(Invoice, invoice_id)).status == InvoiceStatus.ready_for_review


async def test_a_file_this_app_exported_imports_as_it_was(realdb):
    """What the editor saves, an export from before most fields existed, money
    saved as a number, and keys this version does not know: stored unchanged."""
    editor = _chain(
        min_amount="0",
        max_amount="5000.00",
        approver_ids=[SOMEONE],
        required_approvals=2,
        parallel_mode="all",
        escalation_hours=24,
        escalation_to_user_ids=[SOMEONE],
        routing_rules=[{"field": "gl_account", "operator": "in", "value": ["6000"]}],
    )
    # Naming anyone who is not a member is refused at create (§868), so what
    # the editor saved is written as it dumps it.
    dumped = json.loads(ApprovalStepConfig.model_validate(editor["config"]).model_dump_json())
    old = {
        "number": 2,
        "type": "approval",
        "name": "Old",
        "enabled": True,
        # The first editor took the single approver as typed text.
        "config": {"required": True, "approver_id": "the boss", "auto_approve_below": 250.5},
    }
    newer = _chain(required_approvals=1, a_later_field={"kept": [1]})
    newer["config"]["another_later_field"] = SECRET
    async with realdb.client(key="a", role="admin") as c:
        for step in ({**editor, "config": dumped}, old, newer):
            source = await _stored(realdb, {"steps": [step]})
            exported = (await c.get(f"/api/workflows/{source}/export")).json()
            made = await c.post("/api/workflows/import", json={"definition": exported})
            assert made.status_code == 201, made.text
            again = await c.get(f"/api/workflows/{made.json()['id']}/export")
            assert again.status_code == 200, again.text
            assert again.json()["steps_config"] == {"steps": [step]}


# ---------------------------------------------------------------------------
# The other doors
# ---------------------------------------------------------------------------


async def test_create_and_edit_refuse_the_same_values(realdb):
    async with realdb.client(key="a", role="admin") as c:
        made = await c.post("/api/workflows", json={"name": "w", "steps": [_chain()]})
        assert made.status_code == 201, made.text
        url = f"/api/workflows/{made.json()['id']}"
        cases = [(_chain(**{f: v}), f) for f, v in BAD_LEVEL]
        cases += [(_step(**{f: v}), f) for f, v in BAD_STEP]
        for step, field in cases:
            for resp in (
                await c.post("/api/workflows", json={"name": "w", "steps": [step]}),
                await c.patch(url, json={"steps": [step]}),
            ):
                assert resp.status_code == 422, (step, resp.text)
                assert any(field in error["loc"] for error in resp.json()["detail"]), field


async def test_an_experiment_refuses_a_bad_arm(realdb):
    definition = await _stored(realdb, {"steps": [_step()]})
    async with realdb.client(key="a", role="admin") as c:
        resp = await c.post(
            "/api/experiments",
            json={
                "name": "x",
                "workflow_definition_id": str(definition),
                "config_a": {"steps": [_chain()]},
                "config_b": {"steps": [_chain(required_approvals=None)]},
            },
        )
    assert resp.status_code == 422 and "required_approvals" in resp.text


async def test_a_bad_level_stored_before_the_check_is_refused_when_put_in_force(realdb):
    """Switching it on names the level to mend, an ordinary edit still works,
    and saving a good level is the mend."""
    bad = {"steps": [_chain(required_approvals=None)]}
    definition = await _stored(realdb, bad)
    async with realdb.client(key="a", role="admin") as c:
        url = f"/api/workflows/{definition}"
        _refused(
            await c.patch(url, json={"is_active": True}), 409, level=2, field="required_approvals"
        )
        assert (await c.patch(url, json={"name": "renamed"})).status_code == 200
        assert (await c.get(url)).json()["steps_config"] == bad
        mended = await c.patch(
            url, json={"steps": [_chain(required_approvals=1)], "is_active": True}
        )
        assert mended.status_code == 200, mended.text


async def test_a_version_holding_a_bad_level_is_not_restored(realdb):
    good = {"steps": [_step()]}
    definition = await _stored(realdb, good)
    async with realdb.sessionmaker("a")() as s:
        version = WorkflowVersion(
            organization_id=realdb.info("a").org_id,
            definition_id=definition,
            version_number=1,
            steps_config={"steps": [_chain(approver_ids=None)]},
        )
        s.add(version)
        await s.commit()
        version_id = version.id
    async with realdb.client(key="a", role="admin") as c:
        url = f"/api/workflows/{definition}"
        _refused(await c.post(f"{url}/restore/{version_id}"), 409, level=2, field="approver_ids")
        assert (await c.get(url)).json()["steps_config"] == good
        assert len((await c.get(f"{url}/versions")).json()["items"]) == 1


async def test_an_experiment_with_a_bad_arm_does_not_start(realdb):
    definition = await _stored(realdb, {"steps": [_step()]}, active=True)
    async with realdb.sessionmaker("a")() as s:
        experiment = WorkflowExperiment(
            organization_id=realdb.info("a").org_id,
            name="old",
            workflow_definition_id=definition,
            config_a={"steps": [_step(approver_ids=[])]},
            config_b={"steps": [_chain(approver_ids=0)]},
            status="draft",
            assignments={},
        )
        s.add(experiment)
        await s.commit()
        experiment_id = experiment.id
    async with realdb.client(key="a", role="admin") as c:
        resp = await c.post(f"/api/experiments/{experiment_id}/start")
    _refused(resp, 409, level=2, field="approver_ids")
    async with realdb.sessionmaker("a")() as s:
        assert (await s.get(WorkflowExperiment, experiment_id)).status == "draft"


async def test_the_adaptive_threshold_is_not_applied_onto_a_bad_level(realdb):
    from tests.test_adaptive_workflows import _seed_clean_vendors, _set_adaptive_min_history

    info, bad = realdb.info("a"), {"steps": [_chain(required_approvals=None)]}
    await _set_adaptive_min_history(realdb, info.org_id, 3)
    definition = await _stored(realdb, bad, active=True)
    await _seed_clean_vendors(
        realdb.sessionmaker("a"),
        info.org_id,
        info.users["ap_manager"],
        [("Clean A", 5000, 3), ("Clean B", 3000, 3), ("Clean C", 1000, 3)],
    )
    async with realdb.client(key="a", role="admin") as c:
        resp = await c.post("/api/adaptive/threshold-recommendation/apply", json={})
        _refused(resp, 409, level=2, field="required_approvals")
        assert (await c.get(f"/api/workflows/{definition}")).json()["steps_config"] == bad


# ---------------------------------------------------------------------------
# A step under its old name, and a step's own fields
# ---------------------------------------------------------------------------

_CAPPED = {"approver_strategy": "manual", "approver_ids": [], "max_invoice_amount": "10"}


async def _approve(realdb, invoice_id):
    async with realdb.client(key="a", role="ap_manager") as c:
        return await c.post(f"/api/invoices/{invoice_id}/approve", json={})


async def _not_approved(realdb, invoice_id) -> None:
    async with realdb.sessionmaker("a")() as s:
        assert (await s.get(Invoice, invoice_id)).status == InvoiceStatus.ready_for_review


@pytest.mark.parametrize("name", ["approval", "review"])
async def test_the_cap_of_an_imported_step_holds_whatever_its_type_was_called(realdb, name):
    """Over the cap: refused. Without it the same invoice is approved, so it is
    the cap that refuses. Stored under the name the engine and editor use."""
    for cap, status in (("10", 422), ("1000", 200)):
        async with realdb.client(key="a", role="admin") as c:
            step = {**_step(**{**_CAPPED, "max_invoice_amount": cap}), "type": name}
            made = await _import(c, step)
            assert made.status_code == 201, made.text
            stored = made.json()["steps_config"]
            assert stored == {"steps": [{**step, "type": "approval"}]}
            url = f"/api/workflows/{made.json()['id']}"
            assert (await c.patch(url, json={"is_active": True})).status_code == 200
        invoice_id = await _invoice_on(realdb, uuid.UUID(made.json()["id"]), stored)
        resp = await _approve(realdb, invoice_id)
        assert resp.status_code == status, resp.text


@pytest.mark.parametrize(
    ("config", "status"),
    [
        (_CAPPED, 422),
        ({"approver_strategy": "manual", "require_cfo_above": "10"}, 403),
        ({"approver_strategy": "specific", "approver_ids": [SOMEONE]}, 403),
        ({"approver_strategy": "chain", "approval_chain": [{"approver_ids": [SOMEONE]}]}, 403),
        ({"approver_strategy": "manual"}, 200),
    ],
)
async def test_every_gate_holds_on_a_stored_step_under_its_old_name(realdb, config, status):
    """A definition and a frozen snapshot written before the import renamed it."""
    steps = {"steps": [{**_step(), "type": "review", "config": config}]}
    invoice_id = await _invoice_on(realdb, await _stored(realdb, steps), steps)
    resp = await _approve(realdb, invoice_id)
    assert resp.status_code == status, resp.text
    if status != 200:
        await _not_approved(realdb, invoice_id)


@pytest.mark.parametrize("order", [("approval", "review"), ("review", "approval")])
async def test_two_approval_steps_under_different_names_approve_nothing(realdb, order):
    """Whichever comes first is lax here, so picking either would be a guess.
    Refused at each door; stored ones refuse the approval."""
    lax, strict = (
        {**_step(**{**_CAPPED, "max_invoice_amount": cap}), "number": n, "type": name}
        for n, (name, cap) in enumerate(zip(order, (None, "10"), strict=True), start=1)
    )
    steps = {"steps": [lax, strict]}
    definition = await _stored(realdb, steps)
    aliased = order.index("review") + 1
    async with realdb.client(key="a", role="admin") as c:
        for resp, status in (
            (await _import(c, lax, strict), 422),
            (await c.patch(f"/api/workflows/{definition}", json={"is_active": True}), 409),
        ):
            assert resp.status_code == status, resp.text
            params = {"step": aliased, "level": None, "field": "type"}
            assert resp.json()["detail"]["params"] == params
        # Not renamed for the editor, which could not then tell them apart.
        assert (await c.get(f"/api/workflows/{definition}")).json()["steps_config"] == steps
    invoice_id = await _invoice_on(realdb, definition, steps)
    resp = await _approve(realdb, invoice_id)
    assert resp.status_code == 409, resp.text
    assert resp.json()["detail"]["code"] == "workflow_approval_invalid"
    assert resp.json()["detail"]["params"] == {**params, "way_out": "replace_steps"}
    await _not_approved(realdb, invoice_id)


async def test_an_import_refuses_what_create_does_about_the_step_itself(realdb):
    no_name = _step()
    del no_name["name"]
    cases = [
        ({**_step(), "enabled": None}, "enabled"),
        ({**_step(), "enabled": "false"}, "enabled"),
        ({**_step(), "name": None}, "name"),
        (no_name, "name"),
        ({**_step(), "config": None}, "config"),
        ({**_step(), "config": []}, "config"),
        ({**_step(), "number": "2"}, "number"),
        (
            {**_step(), "type": "extraction", "config": {"auto_approve_enabled": "false"}},
            "auto_approve_enabled",
        ),
        (
            {**_step(), "type": "erp_push", "config": {"auto_send_on_approval": "no"}},
            "auto_send_on_approval",
        ),
    ]
    async with realdb.client(key="a", role="admin") as c:
        for step, field in cases:
            resp = await _import(c, step)
            assert resp.status_code == 422, (step, resp.text)
            assert resp.json()["detail"]["params"]["field"] == field
            if step["type"] != "erp_push":
                created = await c.post("/api/workflows", json={"name": "w", "steps": [step]})
                assert created.status_code == 422, (step, created.text)


async def test_a_workflow_stored_under_old_names_reads_and_restores_under_the_new(realdb):
    old = {
        "steps": [
            {"number": 1, "type": "upload", "name": "Read", "enabled": False, "config": {}},
            {**_step(), "type": "review"},
            {"number": 3, "type": "erp_push", "name": "Send", "enabled": True, "config": {}},
        ]
    }
    new_types = ["extraction", "approval", "erp_export"]
    definition = await _stored(realdb, old, active=True)
    async with realdb.sessionmaker("a")() as s:
        version = WorkflowVersion(
            organization_id=realdb.info("a").org_id,
            definition_id=definition,
            version_number=1,
            steps_config=old,
        )
        s.add(version)
        await s.commit()
        version_id = version.id
    async with realdb.client(key="a", role="admin") as c:
        url = f"/api/workflows/{definition}"
        shown = (await c.get(url)).json()["steps_config"]["steps"]
        assert [step["type"] for step in shown] == new_types
        active = (await c.get("/api/workflows/active/steps")).json()
        assert active == {
            "extraction": False,
            "approval": True,
            "erp_export": True,
            "approval_config": {"approver_strategy": "specific", "approver_ids": [SOMEONE]},
        }
        assert (await c.post(f"{url}/restore/{version_id}")).status_code == 200
    async with realdb.sessionmaker("a")() as s:
        stored = (await s.get(WorkflowDefinition, definition)).steps_config["steps"]
        assert [step["type"] for step in stored] == new_types


# ---------------------------------------------------------------------------
# No database
# ---------------------------------------------------------------------------


def test_the_steps_this_app_writes_itself_pass():
    from app.services.tenant_provisioning import PROVISIONED_STEPS_CONFIG
    from app.services.workflow_builder import step_problems
    from app.services.workflow_engine import DEFAULT_STEPS_CONFIG
    from app.services.workflow_templates import list_templates

    configs = [PROVISIONED_STEPS_CONFIG, DEFAULT_STEPS_CONFIG]
    configs += [template["steps_config"] for template in list_templates()]
    assert len(configs) > 2
    for config in configs:
        assert step_problems(config["steps"]) == []


def test_only_false_switches_approval_off():
    from app.services.workflow_engine import _check_step_enabled

    def on(kind, value):
        return _check_step_enabled({"steps": [{"type": kind, "enabled": value}]}, kind)

    assert [on("approval", v) for v in (True, None, 0, "", False)] == [True] * 4 + [False]
    assert [on("extraction", v) for v in (True, None, False)] == [True, False, False]


@pytest.mark.parametrize("name", ["erp_export", "erp_push"])
def test_the_send_on_approval_switch_is_read_under_either_name(name):
    from app.services.erp_send import auto_send_configured

    on = {"type": name, "enabled": True, "config": {"auto_send_on_approval": True}}
    assert auto_send_configured({"steps": [on]})
    assert not auto_send_configured({"steps": [{**on, "enabled": False}]})
    other = {"erp_export": "erp_push", "erp_push": "erp_export"}[name]
    assert not auto_send_configured({"steps": [on, {**on, "type": other}]})


def test_the_adaptive_threshold_is_read_under_the_old_name():
    from app.api.adaptive_workflows import _approval_auto_below

    steps = [{"type": "review", "config": {"auto_approve_below": "250.00"}}]
    assert _approval_auto_below({"steps": steps}) == Decimal("250.00")


def test_what_the_schema_dumps_it_reads_back():
    """Create and edit store the model's dump; an import checks it again."""
    step = ApprovalStepConfig(
        auto_approve_below=Decimal("10.50"),
        approval_chain=[ApprovalLevelConfig(min_amount=Decimal("1"), escalation_hours=2)],
    )
    dumped = json.loads(step.model_dump_json())
    assert ApprovalStepConfig.model_validate(dumped) == step


def test_the_old_single_approver_is_checked_only_where_it_is_read():
    typed = {"approver_id": "the boss"}
    ApprovalStepConfig.model_validate(typed)
    ApprovalStepConfig.model_validate(
        {**typed, "approver_strategy": "specific", "approver_ids": [SOMEONE]}
    )
    with pytest.raises(ValueError, match="approver_id"):
        ApprovalStepConfig.model_validate({**typed, "approver_strategy": "specific"})


#: Every function that puts steps on a definition, and what holds them to the
#: schema. A new one belongs here with its answer.
_WRITERS = {
    ("api/workflow_definitions.py", "list_workflows"): "constant, pinned above",
    ("api/workflow_definitions.py", "create_workflow"): "request model",
    ("api/workflow_definitions.py", "create_workflow_from_template"): "constant, pinned above",
    ("api/workflow_definitions.py", "import_workflow"): "validate_builder_steps",
    ("api/workflow_definitions.py", "_apply_update"): "request model",
    ("api/workflow_definitions.py", "restore_version"): "refuse_stored_step_problems",
    ("api/adaptive_workflows.py", "apply_threshold_recommendation"): (
        "refuse_stored_step_problems"
    ),
    ("services/approval_handover.py", "_move_workflows"): "swaps one account id for another",
    ("services/workflow_engine.py", "get_or_create_workflow_definition"): "constant, pinned above",
}


def _stores_steps(node: ast.AST) -> bool:
    if isinstance(node, ast.Assign):
        return any(isinstance(t, ast.Attribute) and t.attr == "steps_config" for t in node.targets)
    return (
        isinstance(node, ast.Call)
        and isinstance(node.func, ast.Name)
        and node.func.id == "WorkflowDefinition"
    )


def test_every_writer_of_a_definitions_steps_is_accounted_for():
    found = {
        (module.relative_to(APP).as_posix(), function.name)
        for module in APP.rglob("*.py")
        for function in ast.walk(ast.parse(module.read_text()))
        if isinstance(function, ast.FunctionDef | ast.AsyncFunctionDef)
        and any(_stores_steps(node) for node in ast.walk(function))
    }
    assert found == set(_WRITERS)

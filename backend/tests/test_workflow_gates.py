"""No workflow is stored, or put in force, showing an approval that nobody would
be asked for (``docs/decisions.md`` §944): a second approval step, or a parallel
one. A definition already stored opens and can be mended, and an invoice on one
is approved as before."""

from __future__ import annotations

from decimal import Decimal

import pytest

from app.models.workflow import WorkflowDefinition
from app.models.workflow_experiment import WorkflowExperiment
from app.services.tenant_provisioning import PROVISIONED_STEPS_CONFIG
from app.services.workflow_engine import DEFAULT_STEPS_CONFIG
from app.services.workflow_gates import gate_problems
from app.services.workflow_simulation import simulate
from app.services.workflow_templates import get_template, list_templates
from tests.test_workflow_approval_schema import _approve, _import, _invoice_on, _stored

SECOND, PARALLEL = "workflow_second_approval_step", "workflow_parallel_approval_step"


def _step(number: int, kind: str = "approval", **more) -> dict:
    return {
        "number": number,
        "type": kind,
        "name": f"Step {number}",
        "enabled": True,
        "config": {},
        **more,
    }


ONE = {"steps": [_step(1, "extraction"), _step(2)]}
TWO = {"steps": [_step(1, "extraction"), _step(2), _step(3)]}
_BRANCHES = {"branches": [{"name": "Finance", "approver_ids": []}], "join": "all"}
FAN = {"steps": [_step(1), _step(2, "parallel", config=_BRANCHES)]}
SHOWN = [(TWO, SECOND, {"step": 3, "first": 2}), (FAN, PARALLEL, {"step": 2})]


def _refused(resp, status: int, code: str, params: dict) -> None:
    assert resp.status_code == status, resp.text
    detail = resp.json()["detail"]
    assert (detail["code"], detail["params"]) == (code, params)


@pytest.mark.parametrize(
    ("steps", "found"),
    [
        (ONE["steps"], []),
        (TWO["steps"], [(SECOND, {"step": 3, "first": 2})]),
        ([_step(1), _step(2), _step(3)], [(SECOND, {"step": n, "first": 1}) for n in (2, 3)]),
        # Off or not: the first is read either way, and one click turns it on.
        ([_step(1, enabled=False), _step(2)], [(SECOND, {"step": 2, "first": 1})]),
        ([_step(1), _step(2, enabled=False)], [(SECOND, {"step": 2, "first": 1})]),
        # An old name is the same step.
        ([_step(1, "review"), _step(2, "review")], [(SECOND, {"step": 2, "first": 1})]),
        ([_step(1, "parallel")], [(PARALLEL, {"step": 1})]),
        # No usable number: the position.
        ([{"type": "approval"}, {"type": "approval", "number": True}], [(SECOND, None)]),
        ([None, "x", {"type": 3}], []),
        (None, []),
    ],
)
def test_which_steps_show_an_approval_nobody_is_asked_for(steps, found):
    got = [(p["code"], p["params"]) for p in gate_problems(steps)]
    assert got == [(code, params or {"step": 2, "first": 1}) for code, params in found]


def test_the_steps_this_app_writes_itself_show_only_enforced_approvals():
    configs = [PROVISIONED_STEPS_CONFIG, DEFAULT_STEPS_CONFIG]
    configs += [template["steps_config"] for template in list_templates()]
    for config in configs:
        assert gate_problems(config["steps"]) == []


@pytest.mark.parametrize(("config", "code", "params"), SHOWN)
async def test_no_door_that_takes_steps_stores_one(realdb, config, code, params):
    definition = await _stored(realdb, ONE)
    async with realdb.client(key="a", role="admin") as c:
        body = {"name": "New", **config}
        _refused(await c.post("/api/workflows", json=body), 422, code, params)
        url = f"/api/workflows/{definition}"
        _refused(await c.patch(url, json=config), 422, code, params)
        assert (await c.get(url)).json()["steps_config"] == ONE
        imported = await _import(c, *config["steps"])
        _refused(imported, 422, code, params)
        assert len(imported.json()["detail"]["errors"]) == 1
        arms = {"name": "Arms", "workflow_definition_id": str(definition)}
        for a, b in ((config, ONE), (ONE, config)):
            resp = await c.post("/api/experiments", json={**arms, "config_a": a, "config_b": b})
            assert resp.status_code == 422, resp.text


@pytest.mark.parametrize(("config", "code", "params"), SHOWN)
async def test_a_stored_one_opens_and_is_mended_but_not_put_in_force(realdb, config, code, params):
    definition = await _stored(realdb, config)
    async with realdb.client(key="a", role="admin") as c:
        url = f"/api/workflows/{definition}"
        assert (await c.get(url)).json()["steps_config"] == config
        _refused(await c.patch(url, json={"is_active": True}), 409, code, params)
        assert (await c.patch(url, json={"name": "renamed"})).status_code == 200
        mended = await c.patch(url, json={**ONE, "is_active": True})
        assert mended.status_code == 200, mended.text
        # The mend kept the old steps as a version, which cannot come back.
        version = (await c.get(f"{url}/versions")).json()["items"][0]
        assert version["steps_config"] == config
        _refused(await c.post(f"{url}/restore/{version['id']}"), 409, code, params)


async def test_a_stored_arm_does_not_come_into_force(realdb):
    """By starting its experiment, or by switching on the workflow under one
    already running."""
    definition = await _stored(realdb, ONE)
    async with realdb.sessionmaker("a")() as s:
        experiment = WorkflowExperiment(
            organization_id=realdb.info("a").org_id,
            name="old",
            workflow_definition_id=definition,
            config_a=ONE,
            config_b=TWO,
            status="draft",
            assignments={},
        )
        s.add(experiment)
        await s.commit()
        experiment_id = experiment.id
    refusal = (409, SECOND, {"step": 3, "first": 2})
    async with realdb.client(key="a", role="admin") as c:
        _refused(await c.post(f"/api/experiments/{experiment_id}/start"), *refusal)
        async with realdb.sessionmaker("a")() as s:
            (await s.get(WorkflowExperiment, experiment_id)).status = "running"
            await s.commit()
        _refused(await c.patch(f"/api/workflows/{definition}", json={"is_active": True}), *refusal)
    async with realdb.sessionmaker("a")() as s:
        assert (await s.get(WorkflowDefinition, definition)).is_active is False


async def test_the_adaptive_threshold_is_not_written_onto_one(realdb):
    from tests.test_adaptive_workflows import _seed_clean_vendors, _set_adaptive_min_history

    info = realdb.info("a")
    await _set_adaptive_min_history(realdb, info.org_id, 3)
    definition = await _stored(realdb, TWO, active=True)
    vendors = [("Clean A", 5000, 3), ("Clean B", 3000, 3), ("Clean C", 1000, 3)]
    await _seed_clean_vendors(
        realdb.sessionmaker("a"), info.org_id, info.users["ap_manager"], vendors
    )
    async with realdb.client(key="a", role="admin") as c:
        resp = await c.post("/api/adaptive/threshold-recommendation/apply", json={})
        _refused(resp, 409, SECOND, {"step": 3, "first": 2})
        assert (await c.get(f"/api/workflows/{definition}")).json()["steps_config"] == TWO


@pytest.mark.parametrize("config", [TWO, FAN])
async def test_an_invoice_already_on_one_is_approved_as_before(realdb, config):
    """Its frozen steps are not judged: the first approval step decides."""
    definition = await _stored(realdb, config, active=True)
    resp = await _approve(realdb, await _invoice_on(realdb, definition, config))
    assert resp.status_code == 200, resp.text
    assert resp.json()["status"] == "approved"


async def test_the_dual_approval_template_takes_two_people(realdb):
    async with realdb.client(key="a", role="admin") as c:
        made = await c.post(
            "/api/workflows/from-template",
            json={"template_key": "parallel_approvers", "name": "Two"},
        )
        assert made.status_code == 201, made.text
        switched = await c.patch(f"/api/workflows/{made.json()['id']}", json={"is_active": True})
        assert switched.status_code == 200, switched.text
    config = get_template("parallel_approvers")["steps_config"]
    invoice_id = await _invoice_on(realdb, made.json()["id"], config)
    async with realdb.client(key="a", role="ap_manager") as c:
        url = f"/api/invoices/{invoice_id}/approve"
        first = await c.post(url, json={})
        assert first.status_code == 200, first.text
        assert first.json()["status"] == "ready_for_review"
        again = await c.post(url, json={})
        assert again.status_code == 403, again.text
    async with realdb.client(key="a", role="cfo") as c:
        second = await c.post(url, json={})
    assert second.status_code == 200, second.text
    assert second.json()["status"] == "approved"


@pytest.mark.parametrize("config", [TWO, FAN])
def test_a_dry_run_says_which_approval_is_not_enforced(config):
    result = simulate(config, Decimal("1"))
    assert result["warnings"] == [p["message"] for p in gate_problems(config["steps"])]
    assert "not enforced" in result["warnings"][0]

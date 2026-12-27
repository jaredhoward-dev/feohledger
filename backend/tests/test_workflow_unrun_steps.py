"""A condition, webhook, email or delay step is run by nothing, so no door that
takes steps takes a new one. A workflow stored with one still opens, saves,
switches on, restores and approves as before (``docs/decisions.md`` §990)."""

from __future__ import annotations

import pytest

from app.services.tenant_provisioning import PROVISIONED_STEPS_CONFIG
from app.services.workflow_engine import DEFAULT_STEPS_CONFIG
from app.services.workflow_step_types import UNRUN_STEP_TYPES
from app.services.workflow_templates import list_templates
from app.services.workflow_unrun_steps import added_unrun_steps
from tests.test_workflow_approval_schema import _approve, _import, _invoice_on, _stored

CODE = "workflow_step_not_run"
CONFIGS = {
    "condition": {
        "rules": [{"field": "amount", "operator": "lt", "value": 500.0}],
        "match": "all",
        "on_true_goto": None,
        "on_false_goto": None,
    },
    "webhook": {
        "url": "https://example.invalid/hook",
        "method": "POST",
        "headers": {},
        "body_template": None,
        "timeout_seconds": 10,
    },
    "email": {"to": "approver", "to_addresses": [], "subject": "Hi", "body_template": ""},
    "delay": {"duration_seconds": 60, "until_field": None},
}


def _step(number: int, kind: str, **more) -> dict:
    step = {"number": number, "type": kind, "name": f"Step {number}", "enabled": True}
    return {**step, "config": CONFIGS.get(kind, {}), **more}


PLAIN = {"steps": [_step(1, "extraction"), _step(2, "approval")]}
ALL = {"steps": [*PLAIN["steps"], *(_step(n, k) for n, k in enumerate(CONFIGS, start=3))]}


def _with(kind: str) -> dict:
    return {"steps": [*PLAIN["steps"], _step(3, kind)]}


def _refused(resp, step: int = 3) -> None:
    assert resp.status_code == 422, resp.text
    detail = resp.json()["detail"]
    assert (detail["code"], detail["params"]) == (CODE, {"step": step})


def test_what_counts_as_adding_one():
    def added(new, *stored):
        return [p["params"]["step"] for p in added_unrun_steps(new, *stored)]

    assert added(ALL) == [3, 4, 5, 6]
    assert added(ALL, ALL) == []
    assert added(ALL, PLAIN, _with("webhook")) == [3, 5, 6]
    # Moved, renamed, edited or switched off is still the one that was there.
    moved = {"steps": [_step(1, "delay", name="New", enabled=False, config={}), _step(2, "review")]}
    assert added(moved, _with("delay")) == []
    # One was kept and one added; a switched-off one counts as added.
    two = {"steps": [_step(1, "delay"), _step(2, "delay", enabled=False)]}
    assert added(two, _with("delay")) == [2]
    # One kind is not swapped for another.
    assert added(_with("email"), _with("delay")) == [3]
    # No usable number: the position. Not steps at all: nothing.
    assert added({"steps": [None, {"type": "delay", "number": True}, {"type": []}]}) == [2]
    assert added(None) == added({"steps": "x"}) == []


def test_the_app_offers_none_itself():
    configs = [PROVISIONED_STEPS_CONFIG, DEFAULT_STEPS_CONFIG]
    configs += [template["steps_config"] for template in list_templates()]
    assert [added_unrun_steps(config) for config in configs] == [[]] * len(configs)


@pytest.mark.parametrize("kind", UNRUN_STEP_TYPES)
async def test_no_door_that_takes_steps_adds_one(realdb, kind):
    definition, config = await _stored(realdb, PLAIN), _with(kind)
    async with realdb.client(key="a", role="admin") as c:
        _refused(await c.post("/api/workflows", json={"name": "New", **config}))
        url = f"/api/workflows/{definition}"
        _refused(await c.patch(url, json=config))
        assert (await c.get(url)).json()["steps_config"] == PLAIN
        imported = await _import(c, *config["steps"])
        _refused(imported)
        assert len(imported.json()["detail"]["errors"]) == 1
        arms = {"name": "Arms", "workflow_definition_id": str(definition)}
        for a, b in ((config, PLAIN), (PLAIN, config)):
            _refused(await c.post("/api/experiments", json={**arms, "config_a": a, "config_b": b}))
        plain = {**arms, "config_a": PLAIN, "config_b": PLAIN}
        made = await c.post("/api/experiments", json=plain)
        assert made.status_code == 201, made.text
        experiment = f"/api/experiments/{made.json()['id']}"
        _refused(await c.patch(experiment, json={"config_b": config}))


async def test_a_workflow_stored_with_them_is_used_as_before(realdb):
    definition = await _stored(realdb, ALL)
    async with realdb.client(key="a", role="admin") as c:
        url = f"/api/workflows/{definition}"
        assert (await c.get(url)).json()["steps_config"] == ALL
        # Saved again with an approval limit set, and switched on.
        edited = {"steps": [dict(s) for s in ALL["steps"]]}
        edited["steps"][1]["config"] = {"auto_approve_below": "50"}
        saved = await c.patch(url, json={**edited, "is_active": True})
        assert saved.status_code == 200, saved.text
        kept = saved.json()["steps_config"]["steps"]
        assert [s["type"] for s in kept] == [s["type"] for s in ALL["steps"]]
        assert kept[2:] == ALL["steps"][2:]
        # An arm may be a copy of it, and run.
        arms = {"name": "Arms", "workflow_definition_id": str(definition)}
        made = await c.post("/api/experiments", json={**arms, "config_a": ALL, "config_b": PLAIN})
        assert made.status_code == 201, made.text
        started = await c.post(f"/api/experiments/{made.json()['id']}/start")
        assert started.status_code == 200, started.text
        # Taken off, they cannot be put back by an edit, only by restoring the
        # version that had them.
        assert (await c.patch(url, json=PLAIN)).status_code == 200
        _refused(await c.patch(url, json=ALL))
        version = (await c.get(f"{url}/versions")).json()["items"][0]
        restored = await c.post(f"{url}/restore/{version['id']}")
        assert restored.status_code == 200, restored.text
        assert len(restored.json()["steps_config"]["steps"]) == 6


async def test_an_invoice_on_one_still_needs_its_approval(realdb):
    definition = await _stored(realdb, ALL, active=True)
    resp = await _approve(realdb, await _invoice_on(realdb, definition, ALL))
    assert resp.status_code == 200, resp.text
    assert resp.json()["status"] == "approved"


async def test_the_small_invoice_template_approves_a_small_invoice(realdb):
    """What its name says, on a real invoice: under the limit nobody is asked,
    at the limit somebody is."""
    async with realdb.client(key="a", role="admin") as c:
        made = await c.post(
            "/api/workflows/from-template",
            json={"template_key": "auto_approve_small", "name": "Small"},
        )
        assert made.status_code == 201, made.text
        on = await c.patch(f"/api/workflows/{made.json()['id']}", json={"is_active": True})
        assert on.status_code == 200, on.text
    got = []
    for number, amount in (("SMALL-1", "499.99"), ("SMALL-2", "500.00")):
        got.append(await _submitted(realdb, number, amount))
    assert got == ["approved", "ready_for_review"]


async def _submitted(realdb, number: str, amount: str) -> str:
    """Submit an invoice nobody here uploaded, as a supplier's is, so that
    segregation has no say in it."""
    from decimal import Decimal

    from app.models.invoice import Invoice, InvoiceStatus
    from app.services.workflow_engine import create_workflow_instance

    async with realdb.sessionmaker("a")() as s:
        invoice = Invoice(
            invoice_number=number,
            vendor_name="Harbour Freight Lines",
            amount=Decimal(amount),
            currency="USD",
            status=InvoiceStatus.new,
            organization_id=realdb.info("a").org_id,
        )
        s.add(invoice)
        await s.flush()
        # As every door does it: one frozen later is always signed (§891).
        await create_workflow_instance(s, invoice)
        await s.commit()
        invoice_id = invoice.id
    async with realdb.client(key="a", role="ap_manager") as c:
        resp = await c.post(f"/api/invoices/{invoice_id}/complete")
    assert resp.status_code == 200, resp.text
    async with realdb.sessionmaker("a")() as s:
        return (await s.get(Invoice, invoice_id)).status.value

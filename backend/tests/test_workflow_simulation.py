"""The dry run says what the engine would do, and nothing it would not.

- A step nothing runs is listed as ``not_run``, and takes no branch
  (``docs/decisions.md`` §990).
- The approval step is answered by the engine's own amount rule.
- /simulate accepts an inline sample or a real invoice's id.
"""

from __future__ import annotations

import uuid
from decimal import Decimal

import pytest

from app.models.invoice import Invoice, InvoiceStatus
from app.services.approval_chain import GateAmount
from app.services.workflow_simulation import simulate
from tests.test_workflow_approval_schema import _stored


def _step(number: int, kind: str, *, enabled: bool = True, **config) -> dict:
    return {
        "number": number,
        "type": kind,
        "name": f"Step {number}",
        "enabled": enabled,
        "config": config,
    }


# The old "Auto-approve small invoices" template: the condition says to skip the
# approval step under 500, and no invoice ever skipped it.
SKIPS = {
    "steps": [
        _step(1, "extraction"),
        _step(
            2,
            "condition",
            rules=[{"field": "amount", "operator": "lt", "value": 500}],
            match="all",
            on_true_goto=4,
            on_false_goto=3,
        ),
        _step(3, "approval"),
        _step(4, "erp_export"),
    ]
}
LIMIT = {
    "steps": [
        _step(1, "extraction"),
        _step(2, "approval", auto_approve_below="500", require_cfo_above="10000"),
        _step(3, "erp_export"),
    ]
}


def _outcomes(result: dict) -> list[tuple[int, str]]:
    return [(s["step_number"], s["outcome"]) for s in result["path"]]


@pytest.mark.parametrize("amount", ["100", "5000"])
def test_a_condition_skips_no_approval(amount):
    result = simulate(SKIPS, Decimal(amount))
    assert _outcomes(result) == [
        (1, "extracted"),
        (2, "not_run"),
        (3, "approval_required"),
        (4, "exported"),
    ]
    assert result["terminal_state"] == "sent_to_erp"


def test_a_condition_pointing_at_itself_is_only_a_step_not_run():
    looping = {"steps": [_step(1, "condition", rules=[], on_true_goto=1)]}
    result = simulate(looping, Decimal("1"))
    assert _outcomes(result) == [(1, "not_run")]
    assert result["terminal_state"] == "new"


@pytest.mark.parametrize("kind", ["webhook", "email", "delay", "parallel"])
@pytest.mark.parametrize("enabled", [True, False])
def test_every_other_step_nothing_runs_says_so(kind, enabled):
    steps = {"steps": [_step(1, "approval"), _step(2, kind, enabled=enabled)]}
    result = simulate(steps, Decimal("1"))
    assert _outcomes(result) == [(1, "approval_required"), (2, "not_run")]
    # The last step that RUNS decides where the invoice ends.
    assert result["terminal_state"] == "approved"


def test_a_step_after_the_first_of_its_kind_is_not_run():
    steps = {"steps": [_step(1, "approval"), _step(2, "approval"), _step(3, "erp_push")]}
    assert _outcomes(simulate(steps, Decimal("1"))) == [
        (1, "approval_required"),
        (2, "not_run"),
        (3, "exported"),
    ]


@pytest.mark.parametrize(
    ("amount", "outcome"),
    [
        ("499.99", "auto_approved"),
        ("500", "approval_required"),
        # No amount was read: never approved by a limit (decisions §308).
        ("0", "approval_required"),
    ],
)
def test_the_approval_limit_reads_as_the_engine_reads_it(amount, outcome):
    result = simulate(LIMIT, Decimal(amount))
    assert _outcomes(result)[1] == (2, outcome)
    assert result["warnings"] == []


def test_an_amount_in_no_known_reporting_amount_is_asked_for_and_said():
    result = simulate(LIMIT, GateAmount(Decimal("100"), currency="USD", expressible=False))
    assert _outcomes(result)[1] == (2, "approval_required")
    assert "USD" in result["warnings"][0]


def test_a_disabled_approval_is_skipped():
    steps = {"steps": [_step(1, "approval", enabled=False), _step(2, "erp_export")]}
    assert _outcomes(simulate(steps, Decimal("1"))) == [(1, "skipped"), (2, "exported")]


# ---------------------------------------------------------------------------
# endpoint
# ---------------------------------------------------------------------------


async def test_simulate_a_sample(realdb):
    stored, limit = await _stored(realdb, SKIPS), await _stored(realdb, LIMIT)
    sample = {"invoice": {"amount": "100", "currency": "USD"}}
    async with realdb.client(key="a", role="admin") as c:
        skips = await c.post(f"/api/workflows/{stored}/simulate", json=sample)
        small = await c.post(f"/api/workflows/{limit}/simulate", json=sample)
        foreign = await c.post(
            f"/api/workflows/{limit}/simulate",
            json={"invoice": {"amount": "100", "currency": "JPY"}},
        )
    assert skips.status_code == 200, skips.text
    assert _outcomes(skips.json())[2] == (3, "approval_required")
    assert _outcomes(small.json())[1] == (2, "auto_approved")
    # A sample carries no locked rate, so the limit is not applied to it.
    assert _outcomes(foreign.json())[1] == (2, "approval_required")
    assert len(foreign.json()["warnings"]) == 1


async def test_simulate_requires_invoice_or_id(realdb):
    wf_id = await _stored(realdb, LIMIT)
    async with realdb.client(key="a", role="admin") as c:
        resp = await c.post(f"/api/workflows/{wf_id}/simulate", json={})
    assert resp.status_code == 422


async def test_simulate_with_invoice_id(realdb):
    wf_id = await _stored(realdb, LIMIT)
    ids = []
    async with realdb.sessionmaker("a")() as s:
        for amount in ("100.00", "9999.00"):
            invoice = Invoice(
                invoice_number=f"SIM-{amount}",
                vendor_name="V",
                amount=Decimal(amount),
                currency="USD",
                status=InvoiceStatus.new,
                organization_id=realdb.info("a").org_id,
            )
            s.add(invoice)
            await s.flush()
            ids.append(str(invoice.id))
        await s.commit()
    async with realdb.client(key="a", role="admin") as c:
        got = [
            (await c.post(f"/api/workflows/{wf_id}/simulate", json={"invoice_id": i})).json()
            for i in ids
        ]
    assert [_outcomes(r)[1][1] for r in got] == ["auto_approved", "approval_required"]


async def test_simulate_unknown_ids_404(realdb):
    wf_id = await _stored(realdb, LIMIT)
    sample = {"invoice": {"amount": "1", "currency": "USD"}}
    async with realdb.client(key="a", role="admin") as c:
        no_invoice = await c.post(
            f"/api/workflows/{wf_id}/simulate", json={"invoice_id": str(uuid.uuid4())}
        )
        no_workflow = await c.post(f"/api/workflows/{uuid.uuid4()}/simulate", json=sample)
    assert (no_invoice.status_code, no_workflow.status_code) == (404, 404)

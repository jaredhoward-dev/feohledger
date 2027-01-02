"""Recalling an approval whose own steps cannot be read (decisions §1006).

* allowed, by verdict and door alike, only when an admin could replace the steps
  with the active workflow's once the invoice is back in review;
* every other recall refusal still comes first;
* the way back approves nothing, and neither the recaller nor the admin who
  replaces the steps can sign.

Requires the dev Postgres (``pnpm db:up``).
"""

from __future__ import annotations

import pytest

from app.models.invoice import InvoiceStatus
from app.services.approval_chain import chain_state_of
from tests.test_approval_seat_needed_later import _chain, _lvl
from tests.test_approval_steps_repair import (
    BAD_CAP,
    STUCK,
    UNREADABLE,
    _replace,
    _rows,
    _steps,
    set_roles,  # noqa: F401 — a fixture
)
from tests.test_invoice_recall_approval import (
    _REFUSALS,
    RECALL,
    _approve,
    _audit,
    _invoice,
    _recall,
    _row,
    _verdict,
)
from tests.test_invoice_workflow_instance import _active

pytestmark = pytest.mark.asyncio

NOTE = "recall_needs_new_steps"


async def _assert_refused(realdb, role, invoice_id, code) -> dict:
    """Refused as the verdict says, with no note, and nothing moved."""
    before = await _row(realdb, invoice_id)
    verdict = await _verdict(realdb, role, invoice_id)
    assert NOTE not in verdict
    resp = await _recall(realdb, role, invoice_id)
    assert resp.status_code == 409, resp.text
    detail = resp.json()["detail"]
    assert detail == verdict["recall_approval"]
    assert detail["code"] == code
    after = await _row(realdb, invoice_id)
    assert after.status == before.status
    assert not after.segregation_actor_ids
    assert await _audit(realdb, invoice_id, RECALL) == []
    return detail


@pytest.mark.parametrize("status", [InvoiceStatus.approved, InvoiceStatus.failed])
@pytest.mark.parametrize("kind", STUCK)
async def test_recalled_then_replaced_then_approved_by_someone_else(realdb, kind, status):
    users = realdb.info("a").users
    manager, admin = str(users["ap_manager"]), str(users["admin"])
    new = _steps({"approver_strategy": "manual"})
    await _active(realdb, new)
    state = {"approval_levels": {"levels": [_lvl(manager)], "current_level": 1}}
    if status is InvoiceStatus.failed:
        state["erp_outcome_unknown"] = False
    invoice_id = await _invoice(
        realdb, status=status, approval_config=STUCK[kind], state_data=state
    )
    verdict = await _verdict(realdb, "ap_manager", invoice_id)
    assert (verdict["recall_approval"], verdict[NOTE]) == (None, True)
    assert "replace_steps" not in verdict

    resp = await _recall(realdb, "ap_manager", invoice_id)
    assert resp.status_code == 200, resp.text
    invoice, instance = await _rows(realdb, invoice_id)
    assert invoice.status == InvoiceStatus.ready_for_review
    assert invoice.segregation_actor_ids == [manager]
    assert not chain_state_of(instance.state_data)
    assert instance.steps_config_snapshot["steps"][0]["config"] == STUCK[kind]
    assert len(await _audit(realdb, invoice_id, RECALL)) == 1

    # Back in review and nobody can approve it, by either door.
    for role in ("admin", "cfo"):
        refused = await _approve(realdb, role, invoice_id)
        assert refused.json()["detail"]["params"]["way_out"] == "replace_steps"
    async with realdb.client(key="a", role="cfo") as c:
        await c.post(
            "/api/invoices/bulk/status", json={"ids": [str(invoice_id)], "status": "approved"}
        )
    assert (await _row(realdb, invoice_id)).status == InvoiceStatus.ready_for_review
    verdict = await _verdict(realdb, "admin", invoice_id)
    assert verdict["replace_steps"] is None
    assert NOTE not in verdict

    assert (await _replace(realdb, invoice_id)).status_code == 200
    invoice, instance = await _rows(realdb, invoice_id)
    assert invoice.status == InvoiceStatus.ready_for_review
    assert set(invoice.segregation_actor_ids) == {manager, admin}
    assert instance.steps_config_snapshot == new
    for role in ("ap_manager", "admin"):
        refused = await _approve(realdb, role, invoice_id)
        assert refused.json()["detail"]["code"] == "approval_segregation"
    assert (await _approve(realdb, "cfo", invoice_id)).status_code == 200


@pytest.mark.parametrize(
    "steps",
    [
        None,
        {"steps": []},
        _steps({}, enabled=False),
        _steps(UNREADABLE),
        _steps(BAD_CAP),
    ],
)
async def test_a_workflow_that_cannot_take_over_keeps_the_refusal(realdb, steps):
    if steps is not None:
        await _active(realdb, steps)
    invoice_id = await _invoice(realdb, approval_config=UNREADABLE)
    detail = await _assert_refused(realdb, "admin", invoice_id, "workflow_approval_invalid")
    assert detail["params"]["way_out"] == "reenter"


async def test_the_recaller_and_the_admin_are_both_counted_out(realdb):
    """Two open levels need two people. A manager's recall and an admin's
    replacement leave the CFO alone; an admin doing both leaves two."""
    await _active(realdb, _steps(_chain(_lvl(), _lvl())))
    invoice_id = await _invoice(realdb, approval_config=UNREADABLE)
    await _assert_refused(realdb, "ap_manager", invoice_id, "workflow_approval_invalid")
    assert (await _verdict(realdb, "admin", invoice_id))[NOTE] is True
    assert (await _recall(realdb, "admin", invoice_id)).status_code == 200
    assert (await _replace(realdb, invoice_id)).status_code == 200
    for role in ("ap_manager", "cfo"):
        assert (await _approve(realdb, role, invoice_id)).status_code == 200
    assert (await _row(realdb, invoice_id)).status == InvoiceStatus.approved


async def test_named_approvers_are_judged_without_the_recaller(realdb):
    users = realdb.info("a").users
    named = {"approver_strategy": "specific", "approver_ids": [str(users["ap_manager"])]}
    await _active(realdb, _steps(named))
    invoice_id = await _invoice(realdb, approval_config=UNREADABLE)
    await _assert_refused(realdb, "ap_manager", invoice_id, "workflow_approval_invalid")
    assert (await _recall(realdb, "cfo", invoice_id)).status_code == 200


async def test_a_workspace_with_no_admin_keeps_the_refusal(realdb, set_roles):  # noqa: F811
    await _active(realdb, _steps({}))
    await set_roles("admin", "ap_manager")
    invoice_id = await _invoice(realdb, approval_config=UNREADABLE)
    await _assert_refused(realdb, "cfo", invoice_id, "workflow_approval_invalid")


@pytest.mark.parametrize("scenario", sorted(_REFUSALS))
async def test_every_other_refusal_still_comes_first(realdb, scenario):
    await _active(realdb, _steps({}))
    kwargs, code, _params = _REFUSALS[scenario]
    invoice_id = await _invoice(realdb, **{**kwargs, "approval_config": UNREADABLE})
    await _assert_refused(realdb, "ap_manager", invoice_id, code)


async def test_a_recall_of_readable_steps_carries_no_note(realdb):
    await _active(realdb, _steps({}))
    beyond = _chain(_lvl(), {"min_amount": 99_000, "parallel_mode": "ALL"})
    for config in (_chain(_lvl()), beyond):
        invoice_id = await _invoice(realdb, approval_config=config)
        verdict = await _verdict(realdb, "ap_manager", invoice_id)
        assert verdict["recall_approval"] is None
        assert NOTE not in verdict

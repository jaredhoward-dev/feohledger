"""``docs/decisions.md`` §940: a level that names nobody is open to every
approver, and past the CFO limit only a CFO's signature counts. In a workspace
where nobody active holds the CFO role such a level cannot clear. It is reported
as short of a CFO on the invoice, and warned about on the workflow when it is
saved.
"""

from __future__ import annotations

from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import update

from app.models.membership import Membership
from app.services.approval_chain import (
    cfo_shortfalls,
    segregation_conflicts,
    workspace_has_active_cfo,
)
from app.services.approval_escalation import _escalate_tenant
from app.services.workflow_signability import approval_warnings, signability_problems
from tests.test_approval_seat_needed_later import A, B, _lvl, _started
from tests.test_approval_seat_signers_and_stored_steps import _over_limit, _post
from tests.test_approval_wait_for_escalation import _names, _rows
from tests.test_review_actions_parity import _invoice
from tests.test_workflow_signability import _found, _level, _steps

OPEN = "workflow_level_open_without_cfo"
OVERDUE = timedelta(hours=48)


# --- the count ---------------------------------------------------------------


def test_an_open_level_is_short_only_when_the_workspace_has_no_cfo():
    levels = _started(_lvl(name="Final"))
    assert cfo_shortfalls(levels, (), {}) == []
    assert cfo_shortfalls(levels, (), {}, no_cfo=True) == [
        {"level": 0, "name": "Final", "blocked_user_ids": []}
    ]
    # Below the limit there is no gate, and nothing to be short of.
    assert cfo_shortfalls(levels, (), None, no_cfo=True) == []
    # Nobody on the level is involved in the invoice: not a segregation conflict.
    assert segregation_conflicts(levels, (), seat_signers={}) == []


def test_an_open_level_already_signed_is_not_short():
    levels = _started(_lvl(name="First"), _lvl(B, name="Final"))
    levels[0]["approvals"] = [{"user_id": A}]
    assert _names(cfo_shortfalls(levels, (), {}, no_cfo=True)) == ["Final"]


def test_a_named_level_is_counted_as_before_without_a_cfo():
    for level in (_lvl(B), _lvl(B, required=2), _lvl(A, B, mode="all")):
        levels = _started({**level, "name": "Final"})
        assert cfo_shortfalls(levels, (), {}, no_cfo=True) == cfo_shortfalls(levels, (), {})


def test_only_levels_from_the_current_one_on_are_counted():
    levels = _started(_lvl(name="First"), _lvl(name="Final"))
    assert _names(cfo_shortfalls(levels, (), {}, start=1, no_cfo=True)) == ["Final"]


# --- the workflow's warning ----------------------------------------------------


@pytest.mark.parametrize(
    "chain, config, warned",
    [
        ([{}], {"require_cfo_above": "1000"}, [1]),
        ([_level()], {"require_cfo_above": "1000"}, [1]),
        # Somebody is named: the invoice's own report speaks for such a level.
        ([_level(str(A))], {"require_cfo_above": "1000"}, []),
        # No CFO limit on the step.
        ([{}], {}, []),
        # The level stops at or below the limit, so the two never meet.
        ([{"max_amount": "1000"}], {"require_cfo_above": "1000"}, []),
        ([{"max_amount": "500"}], {"require_cfo_above": "1000"}, []),
        ([{"max_amount": "1000.01"}], {"require_cfo_above": "1000"}, [1]),
        ([{"min_amount": "5000"}], {"require_cfo_above": "1000"}, [1]),
        # Each open level is named by itself.
        ([{}, _level(str(A)), {}], {"require_cfo_above": "0"}, [1, 3]),
    ],
)
def test_which_open_levels_are_warned_about(chain, config, warned):
    steps = _steps(*chain, **config)
    found = [f for f in approval_warnings(steps, has_cfo=False) if f["code"] == OPEN]
    assert _found(found) == [(OPEN, level) for level in warned]
    assert all(f["params"]["step"] == 2 and f["message"] for f in found)
    # With a CFO in the workspace, and for whoever does not ask, nothing changes.
    assert [f for f in approval_warnings(steps) if f["code"] == OPEN] == []
    assert [f for f in approval_warnings(steps, has_cfo=True) if f["code"] == OPEN] == []
    # A warning, never a refusal: a CFO may join tomorrow.
    assert signability_problems(steps) == []


def test_a_step_that_does_not_use_its_chain_is_not_warned_about():
    steps = _steps({}, require_cfo_above="1000")
    steps[0]["config"]["approver_strategy"] = "manual"
    assert approval_warnings(steps, has_cfo=False) == []


# --- against the database -------------------------------------------------------


@asynccontextmanager
async def _cfo_switched_off(realdb):
    """The workspace's one CFO, with the membership ended for the block."""
    info = realdb.info("a")

    async def _set(active: bool) -> None:
        async with realdb.control_sessionmaker()() as s:
            await s.execute(
                update(Membership)
                .where(
                    Membership.user_id == info.users["cfo"],
                    Membership.organization_id == info.org_id,
                )
                .values(is_active=active)
            )
            await s.commit()

    await _set(False)
    try:
        yield
    finally:
        await _set(True)


@pytest.mark.asyncio
async def test_a_deactivated_cfo_counts_as_none(realdb):
    org_id = realdb.info("a").org_id
    assert await workspace_has_active_cfo(org_id) is True
    async with _cfo_switched_off(realdb):
        assert await workspace_has_active_cfo(org_id) is False
    assert await workspace_has_active_cfo(org_id) is True


@pytest.mark.asyncio
async def test_the_sweep_reports_an_open_level_over_the_limit_without_a_cfo(realdb):
    info = realdb.info("a")
    over = await _invoice(realdb, **_over_limit(_lvl(name="Final")))
    below = await _invoice(realdb, **{**_over_limit(_lvl(name="Final")), "amount": "900.00"})

    # With an active CFO the level is open to somebody.
    await _escalate_tenant(info.db_name, datetime.now(UTC) + OVERDUE, org_id=info.org_id)
    assert await _rows(realdb, over) == []

    async with _cfo_switched_off(realdb):
        for _ in range(2):
            await _escalate_tenant(info.db_name, datetime.now(UTC) + OVERDUE, org_id=info.org_id)
            (opened,) = await _rows(realdb, over)
        assert opened.description_code == "exception.approval_chain_cfo_shortfall"
        assert opened.description_params["levels"] == ["Final"]
        assert await _rows(realdb, below) == []
        # The manager is refused for the limit, as before.
        resp = await _post(realdb, "ap_manager", over)
        assert resp.status_code == 403, resp.text


@pytest.mark.asyncio
async def test_saving_a_workflow_warns_while_the_workspace_has_no_cfo(realdb):
    steps = _steps({}, require_cfo_above="1000")
    at_the_limit = _steps({"max_amount": "1000"}, require_cfo_above="1000")
    async with realdb.client(key="a", role="admin") as c:
        made = await c.post("/api/workflows", json={"name": "w", "steps": steps})
        assert made.status_code == 201, made.text
        assert made.json()["approval_warnings"] == []
        url = f"/api/workflows/{made.json()['id']}"
        async with _cfo_switched_off(realdb):
            saved = await c.patch(url, json={"steps": steps})
            for resp in (saved, await c.get(url)):
                assert resp.status_code == 200, resp.text
                (warning,) = resp.json()["approval_warnings"]
                assert (warning["code"], warning["params"]) == (OPEN, {"step": 2, "level": 1})
            capped = await c.patch(url, json={"steps": at_the_limit})
            assert capped.json()["approval_warnings"] == []
        assert (await c.get(url)).json()["approval_warnings"] == []

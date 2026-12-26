"""``docs/decisions.md`` §940: a level that names nobody is open to every
approver, and past the CFO limit only a CFO's signature counts. In a workspace
where nobody active holds the CFO role such a level cannot clear. It is reported
as short of a CFO on the invoice, and warned about on the workflow when it is
saved.

§971: the level is counted against the workspace's active CFOs, less those the
approval path refuses on this invoice, and each case has its own sentence.
"""

from __future__ import annotations

from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import update

from app.models.membership import Membership
from app.services.approval_chain import (
    OPEN_LEVEL_CFOS_REFUSED,
    OPEN_LEVEL_NO_CFO,
    cfo_shortfalls,
    segregation_conflicts,
    workspace_active_cfos,
    workspace_has_active_cfo,
)
from app.services.approval_chain_conflict import (
    CFO_SHORTFALL,
    SENTENCES,
    conflict_finding,
    conflict_set_key,
    sentence_of,
)
from app.services.approval_escalation import _escalate_tenant
from app.services.workflow_signability import approval_warnings, signability_problems
from tests.test_approval_seat_needed_later import A, B, C, _lvl, _started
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
    assert cfo_shortfalls(levels, (), {}, workspace_cfos=()) == [
        {"level": 0, "name": "Final", "blocked_user_ids": [], "open_level": OPEN_LEVEL_NO_CFO}
    ]
    # Below the limit there is no gate, and nothing to be short of.
    assert cfo_shortfalls(levels, (), None, workspace_cfos=()) == []
    # Nobody on the level is involved in the invoice: not a segregation conflict.
    assert segregation_conflicts(levels, (), seat_signers={}) == []


def test_an_open_level_already_signed_is_not_short():
    levels = _started(_lvl(name="First"), _lvl(B, name="Final"))
    levels[0]["approvals"] = [{"user_id": A}]
    assert _names(cfo_shortfalls(levels, (), {}, workspace_cfos=())) == ["Final"]


def test_a_named_level_is_counted_as_before_without_a_cfo():
    for level in (_lvl(B), _lvl(B, required=2), _lvl(A, B, mode="all")):
        levels = _started({**level, "name": "Final"})
        for cfos in ((), {A}):
            assert cfo_shortfalls(levels, (), {}, workspace_cfos=cfos) == cfo_shortfalls(
                levels, (), {}
            )


def test_only_levels_from_the_current_one_on_are_counted():
    levels = _started(_lvl(name="First"), _lvl(name="Final"))
    assert _names(cfo_shortfalls(levels, (), {}, start=1, workspace_cfos=())) == ["Final"]


# --- the count against the workspace's CFOs (§971) -----------------------------


def _open(found) -> list[tuple[str, str]]:
    return [(c["name"], c["open_level"]) for c in found]


def test_an_open_level_is_short_when_segregation_refuses_the_only_cfo():
    levels = _started(_lvl(name="Final"))
    assert cfo_shortfalls(levels, (), {}, workspace_cfos={A}) == []
    assert cfo_shortfalls(levels, {A}, {}, workspace_cfos={A}) == [
        {
            "level": 0,
            "name": "Final",
            "blocked_user_ids": [],
            "open_level": OPEN_LEVEL_CFOS_REFUSED,
        }
    ]
    # Another CFO nobody refuses can sign it.
    assert cfo_shortfalls(levels, {A}, {}, workspace_cfos={A, B}) == []
    # Refusing somebody who is not a CFO takes nothing from the level.
    assert cfo_shortfalls(levels, {C}, {}, workspace_cfos={A}) == []
    # Below the limit nothing is short, whoever is refused.
    assert cfo_shortfalls(levels, {A}, None, workspace_cfos={A}) == []


def test_a_cfo_who_signed_another_level_is_not_counted():
    levels = _started(_lvl(name="First"), _lvl(name="Final"))
    levels[0]["approvals"] = [{"user_id": A}]
    assert _open(cfo_shortfalls(levels, (), {}, start=1, workspace_cfos={A})) == [
        ("Final", OPEN_LEVEL_CFOS_REFUSED)
    ]
    assert cfo_shortfalls(levels, (), {}, start=1, workspace_cfos={A, B}) == []
    # Signed for by a delegate: the delegator's authority is used up as well.
    levels[0]["approvals"] = [{"user_id": C, "on_behalf_of": A}]
    assert _open(cfo_shortfalls(levels, (), {}, start=1, workspace_cfos={A})) == [
        ("Final", OPEN_LEVEL_CFOS_REFUSED)
    ]


def test_a_cfo_a_later_level_cannot_do_without_is_not_counted():
    """Final names the CFO and a manager, whose signature the gate does not
    take: the CFO is refused on the open level (`approval_seat_needed_later`),
    so it is open to nobody unless another CFO exists."""
    levels = _started(_lvl(name="First"), _lvl(A, B, name="Final"))
    assert _open(cfo_shortfalls(levels, (), {A: A}, workspace_cfos={A})) == [
        ("First", OPEN_LEVEL_CFOS_REFUSED)
    ]
    assert cfo_shortfalls(levels, (), {A: A}, workspace_cfos={A, C}) == []
    # A later level the CFO could not clear anyway does not hold them back.
    levels = _started(_lvl(name="First"), _lvl(B, name="Final"))
    assert _names(cfo_shortfalls(levels, (), {}, workspace_cfos={A})) == ["Final"]


def test_an_open_level_is_counted_against_the_signatures_it_still_needs():
    two = _started(_lvl(name="Final", required=2))
    assert _open(cfo_shortfalls(two, (), {}, workspace_cfos={A})) == [
        ("Final", OPEN_LEVEL_CFOS_REFUSED)
    ]
    assert cfo_shortfalls(two, (), {}, workspace_cfos={A, B}) == []
    assert _open(cfo_shortfalls(two, {B}, {}, workspace_cfos={A, B})) == [
        ("Final", OPEN_LEVEL_CFOS_REFUSED)
    ]
    # One signed: one more is needed, and the signer is not counted twice.
    two[0]["approvals"] = [{"user_id": A}]
    assert _names(cfo_shortfalls(two, (), {}, workspace_cfos={A})) == ["Final"]
    assert cfo_shortfalls(two, (), {}, workspace_cfos={A, B}) == []
    # An `all` level with nobody named waits for one signature.
    one = _started(_lvl(name="Final", mode="all"))
    assert cfo_shortfalls(one, (), {}, workspace_cfos={A}) == []
    assert _names(cfo_shortfalls(one, {A}, {}, workspace_cfos={A})) == ["Final"]


def test_a_satisfied_open_level_is_not_short_whoever_is_refused():
    levels = _started(_lvl(name="First"), _lvl(B, name="Final"))
    levels[0]["approvals"] = [{"user_id": A}]
    assert _names(cfo_shortfalls(levels, {A}, {}, workspace_cfos={A})) == ["Final"]


# --- the sentence (§971) --------------------------------------------------------


def _conflict(reason=None, *, cfo=True) -> dict:
    found = {"level": 0, "name": "Final", "blocked_user_ids": []}
    if cfo:
        found[CFO_SHORTFALL] = True
    if reason:
        found["open_level"] = reason
    return found


@pytest.mark.parametrize(
    "conflict, code",
    [
        (_conflict(cfo=False), "approval_chain_conflict"),
        (_conflict(), "approval_chain_cfo_shortfall"),
        (_conflict(OPEN_LEVEL_NO_CFO), "approval_chain_open_level_no_cfo"),
        (_conflict(OPEN_LEVEL_CFOS_REFUSED), "approval_chain_open_level_cfos_refused"),
        # A reason nobody wrote a sentence for still gets the CFO one.
        (_conflict("something_else"), "approval_chain_cfo_shortfall"),
    ],
)
def test_each_kind_of_conflict_has_its_sentence(conflict, code):
    assert sentence_of(conflict) == code
    assert code in SENTENCES
    finding = conflict_finding([conflict])
    assert finding["code"] == f"exception.{code}"
    assert finding["params"] == {"levels": ["Final"]}
    assert "“Final”" in finding["message"]


def test_the_open_level_sentences_offer_the_cfo_role_and_no_delegate():
    for reason in (OPEN_LEVEL_NO_CFO, OPEN_LEVEL_CFOS_REFUSED):
        message = conflict_finding([_conflict(reason)])["message"]
        assert "CFO role" in message
        assert "delegate" not in message
        assert "entered again" not in message


def test_the_dedupe_key_keeps_the_no_cfo_rows_and_tells_the_refused_ones_apart():
    plain = conflict_set_key([_conflict()])
    # A row stored before §971 for a workspace with no CFO is recognised.
    assert conflict_set_key([_conflict(OPEN_LEVEL_NO_CFO)]) == plain
    # The CFOs exist and are refused: another way out, so news.
    assert conflict_set_key([_conflict(OPEN_LEVEL_CFOS_REFUSED)]) != plain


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
    cfo = str(realdb.info("a").users["cfo"])
    assert await workspace_has_active_cfo(org_id) is True
    assert cfo in await workspace_active_cfos(org_id)
    async with _cfo_switched_off(realdb):
        assert await workspace_has_active_cfo(org_id) is False
        assert await workspace_active_cfos(org_id) == set()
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
        assert opened.description_code == "exception.approval_chain_open_level_no_cfo"
        assert opened.description_params["levels"] == ["Final"]
        assert await _rows(realdb, below) == []
        # The manager is refused for the limit, as before.
        resp = await _post(realdb, "ap_manager", over)
        assert resp.status_code == 403, resp.text


@pytest.mark.asyncio
async def test_the_sweep_reports_an_open_level_whose_only_cfo_entered_the_invoice(realdb):
    """§971. The seeded workspace has one CFO (as `_cfo_switched_off` relies
    on); with a second, the level would be open to that one."""
    info = realdb.info("a")
    cfo = info.users["cfo"]
    assert await workspace_active_cfos(info.org_id) == {str(cfo)}
    mine = await _invoice(realdb, uploaded_by=cfo, **_over_limit(_lvl(name="Final")))
    other = await _invoice(realdb, **_over_limit(_lvl(name="Final")))
    below = await _invoice(
        realdb, uploaded_by=cfo, **{**_over_limit(_lvl(name="Final")), "amount": "900.00"}
    )

    for _ in range(2):
        await _escalate_tenant(info.db_name, datetime.now(UTC) + OVERDUE, org_id=info.org_id)
        (opened,) = await _rows(realdb, mine)
    assert opened.description_code == "exception.approval_chain_open_level_cfos_refused"
    assert opened.description_params["levels"] == ["Final"]
    # Somebody else's invoice is open to the CFO; below the limit, to a manager.
    assert await _rows(realdb, other) == []
    assert await _rows(realdb, below) == []
    # Who may approve is unchanged: the CFO who entered it is still refused,
    # and so is the manager, for the limit.
    for role in ("cfo", "ap_manager"):
        resp = await _post(realdb, role, mine)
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

"""A workflow whose approval levels nobody could complete is refused where it is
saved, imported or put in force, and one that could get stuck on some invoices
is stored with a warning (``docs/decisions.md`` §921). Reading one, and
approving an invoice already on it, are as before."""

from __future__ import annotations

import uuid
from itertools import combinations
from random import Random

import pytest

from app.models.workflow import WorkflowDefinition, WorkflowVersion
from app.models.workflow_experiment import WorkflowExperiment
from app.services import approval_chain, workflow_signability
from app.services.workflow_signability import approval_warnings, signability_problems
from tests.test_workflow_approval_schema import _import, _invoice_on, _stored

ANN, BEN, CAT = (str(uuid.UUID(int=n)) for n in (1, 2, 3))
BAND, SHORT, SHARE, MAY = (
    "workflow_level_band_empty",
    "workflow_level_approvers_short",
    "workflow_levels_share_approvers",
    "workflow_levels_may_share_approvers",
)


def _steps(*chain: dict, **config) -> list[dict]:
    step = {"approver_strategy": "chain", "approval_chain": list(chain), **config}
    return [{"number": 2, "type": "approval", "name": "Sign", "enabled": True, "config": step}]


def _level(*people: str, **more) -> dict:
    return {"approver_ids": list(people), **more}


def _rule(value, operator="eq", field="department") -> dict:
    return {"routing_rules": [{"field": field, "operator": operator, "value": value}]}


def _found(findings: list[dict]) -> list[tuple]:
    return [(f["code"], f["params"].get("level", f["params"].get("levels"))) for f in findings]


# ---------------------------------------------------------------------------
# One level by itself
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("level", "refused"),
    [
        (_level(ANN, BEN, required_approvals=3), True),
        (_level(ANN, BEN, required_approvals=2), False),
        # One person named twice is one person.
        (_level(ANN, ANN, required_approvals=2), True),
        # A target joins the level once it escalates; without the hours it never does.
        (
            _level(
                ANN, BEN, required_approvals=3, escalation_hours=4, escalation_to_user_ids=[CAT]
            ),
            False,
        ),
        (_level(ANN, BEN, required_approvals=3, escalation_to_user_ids=[CAT]), True),
        # A target who is already named adds nobody.
        (
            _level(
                ANN, BEN, required_approvals=3, escalation_hours=4, escalation_to_user_ids=[BEN]
            ),
            True,
        ),
        # Open to every approver: how many there are is not the workflow's to say.
        (_level(required_approvals=9), False),
        # The count is not read when everyone must approve.
        (_level(ANN, parallel_mode="all", required_approvals=9), False),
        # A level only some invoices meet still could never clear for them.
        (_level(ANN, required_approvals=2, min_amount="5000", **_rule("IT")), True),
    ],
)
def test_a_level_asking_for_more_approvals_than_it_has_approvers(level, refused):
    assert _found(signability_problems(_steps({}, level))) == ([(SHORT, 2)] if refused else [])


@pytest.mark.parametrize(
    ("low", "high", "refused"),
    [
        ("100", "50", True),
        ("100.01", 100, True),
        ("100", "100.00", False),
        ("9", "10", False),
        (None, "0", False),
        ("5", None, False),
    ],
)
def test_a_band_whose_minimum_is_above_its_maximum(low, high, refused):
    chain = _steps(_level(min_amount=low, max_amount=high))
    assert _found(signability_problems(chain)) == ([(BAND, 1)] if refused else [])


# ---------------------------------------------------------------------------
# The levels together
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("chain", "refused", "warned"),
    [
        ([_level(ANN), _level(ANN)], [(SHARE, [1, 2])], []),
        ([_level(ANN), _level(ANN, BEN)], [], []),
        ([_level(ANN, BEN), _level(ANN, BEN), _level(ANN, BEN)], [(SHARE, [1, 2, 3])], []),
        # Only the levels that clash are named.
        ([_level(ANN), _level(CAT), {}, _level(ANN)], [(SHARE, [1, 4])], []),
        ([_level(ANN, BEN, parallel_mode="all"), _level(BEN)], [(SHARE, [1, 2])], []),
        # The second can escalate to someone else.
        (
            [_level(ANN), _level(ANN, escalation_hours=2, escalation_to_user_ids=[BEN])],
            [],
            [],
        ),
        # Bands that never meet, that meet on one amount, that meet above one.
        ([_level(ANN, max_amount="99"), _level(ANN, min_amount="100")], [], []),
        ([_level(ANN, max_amount="100"), _level(ANN, min_amount="100")], [], [(MAY, [1, 2])]),
        ([_level(ANN), _level(ANN, min_amount="100")], [], [(MAY, [1, 2])]),
        # From zero is every invoice.
        ([_level(ANN), _level(ANN, min_amount="0")], [(SHARE, [1, 2])], []),
        # Each invoice meets one pair or the other, so none can be approved.
        (
            [_level(ANN), _level(ANN, max_amount="100"), _level(ANN, min_amount="100")],
            [(SHARE, [1, 2])],
            [],
        ),
        # Rules that can never both hold, and rules that can.
        ([_level(ANN, **_rule("IT")), _level(ANN, **_rule("HR"))], [], []),
        ([_level(ANN, **_rule("IT")), _level(ANN, **_rule("IT", "ne"))], [], []),
        (
            [_level(ANN, **_rule("IT")), _level(ANN, **_rule(["IT", "HR"], "in"))],
            [],
            [(MAY, [1, 2])],
        ),
        (
            [
                _level(ANN, **_rule("60", "starts_with", "gl_account")),
                _level(ANN, **_rule("60", "ne", "gl_account")),
            ],
            [],
            [(MAY, [1, 2])],
        ),
        (
            [_level(ANN, **_rule("IT")), _level(ANN, **_rule("6000", field="gl_account"))],
            [],
            [(MAY, [1, 2])],
        ),
    ],
)
def test_levels_that_need_more_people_than_they_name(chain, refused, warned):
    assert _found(signability_problems(_steps(*chain))) == refused
    assert _found(approval_warnings(_steps(*chain))) == warned


def test_only_a_chain_in_use_is_judged_and_what_the_schema_refuses_is_left_to_it():
    stuck = [_level(ANN), _level(ANN)]
    assert signability_problems(_steps(*stuck, approver_strategy="manual")) == []
    aliased = [{**_steps(*stuck)[0], "type": "review"}]
    assert _found(signability_problems(aliased)) == [(SHARE, [1, 2])]
    unreadable = [{"approver_ids": None}, {"required_approvals": "2"}, None]
    for steps in (None, {}, [None], *(_steps(*stuck, bad) for bad in unreadable)):
        assert signability_problems(steps) == []
        assert approval_warnings(steps) == []


def test_the_steps_this_app_ships_pass():
    from app.services.workflow_templates import list_templates

    for template in list_templates():
        assert signability_problems(template["steps_config"]["steps"]) == []


def test_too_many_conditions_to_work_through_are_warned_about_never_refused(monkeypatch):
    monkeypatch.setattr(workflow_signability, "_MAX_CASES", 0)
    apart = [_level(ANN, **_rule("IT")), _level(ANN, **_rule("HR"))]
    assert signability_problems(_steps(*apart)) == []
    assert _found(approval_warnings(_steps(*apart))) == [(MAY, [1, 2])]
    # Levels without conditions meet on every invoice, whatever else there is.
    always = _steps(*apart, _level(BEN), _level(BEN))
    assert _found(signability_problems(always)) == [(SHARE, [3, 4])]


def test_work_past_the_bound_is_a_warning_never_a_refusal(monkeypatch):
    """The check runs on the event loop, so one chain's judging is bounded."""
    chain = _steps(_level(ANN), _level(ANN), _level(BEN, min_amount="5"))
    assert _found(signability_problems(chain)) == [(SHARE, [1, 2])]
    monkeypatch.setattr(workflow_signability, "_MAX_WORK", 0)
    assert signability_problems(chain) == []
    assert _found(approval_warnings(chain)) == [(MAY, [1, 2, 3])]


def test_a_hard_chain_is_judged_within_the_bound(monkeypatch):
    """25 levels where all must sign, each with its escalation targets and a
    band of its own: unbounded, this took two seconds."""
    people = [str(uuid.UUID(int=i + 1)) for i in range(20)]
    chain = [
        _level(
            *people[i * 2 % 20 :][:4],
            parallel_mode="all",
            escalation_hours=24,
            escalation_to_user_ids=[people[(i + k) % 20] for k in range(8)],
            min_amount=str(i * 10 + 1),
            max_amount=str(i * 10 + 500),
        )
        for i in range(25)
    ]
    tried: list[list[int]] = []
    share_out = workflow_signability.approval_chain._share_out

    def _counted(needs, count):
        tried.append(count)
        return share_out(needs, count)

    monkeypatch.setattr(workflow_signability.approval_chain, "_share_out", _counted)
    assert approval_warnings(_steps(*chain))
    limit = workflow_signability._MAX_WORK + workflow_signability.approval_chain._MAX_CHOICES
    assert sum(c[0] for c in tried) <= limit + 1


def test_a_refused_chain_is_one_no_order_of_signatures_completes():
    """Random chains of named, unconditional levels, against trying every
    choice of signers: refused exactly when there is none."""
    rng = Random(921)
    people = [ANN, BEN, CAT]

    def signable(chain, used=frozenset()) -> bool:
        if not chain:
            return True
        level, free = chain[0], set(chain[0]["approver_ids"]) - used
        everyone = level["parallel_mode"] == "all"
        needed = len(level["approver_ids"]) if everyone else level["required_approvals"]
        return any(signable(chain[1:], used | {*who}) for who in combinations(sorted(free), needed))

    seen = set()
    for _ in range(400):
        chain = [
            _level(
                *rng.sample(people, rng.randint(1, 3)),
                required_approvals=rng.randint(1, 2),
                parallel_mode=rng.choice(["any", "all"]),
            )
            for _ in range(rng.randint(1, 3))
        ]
        refused = bool(signability_problems(_steps(*chain)))
        assert refused is not signable(chain), chain
        assert approval_warnings(_steps(*chain)) == []
        seen.add(refused)
    assert seen == {True, False}


# ---------------------------------------------------------------------------
# The doors
# ---------------------------------------------------------------------------


def _refused(resp, status: int, code: str, **params) -> None:
    assert resp.status_code == status, resp.text
    detail = resp.json()["detail"]
    assert (detail["code"], detail["params"]) == (code, {"step": 2, **params})
    assert detail["message"]


async def test_create_edit_and_import_refuse_and_store_nothing(realdb):
    me, other = (str(realdb.info("a").users[role]) for role in ("ap_manager", "cfo"))
    cases = [
        (
            _steps(_level(me, other, required_approvals=3)),
            SHORT,
            {"level": 1, "required": 3, "people": 2},
        ),
        (_steps({}, _level(min_amount="9", max_amount="1")), BAND, {"level": 2}),
        (_steps(_level(me), _level(me)), SHARE, {"levels": [1, 2]}),
    ]
    async with realdb.client(key="a", role="admin") as c:
        made = await c.post("/api/workflows", json={"name": "w", "steps": _steps(_level(me))})
        assert made.status_code == 201, made.text
        assert made.json()["approval_warnings"] == []
        url = f"/api/workflows/{made.json()['id']}"
        before = (await c.get("/api/workflows")).json()["total"]
        for steps, code, params in cases:
            created = await c.post("/api/workflows", json={"name": "w", "steps": steps})
            _refused(created, 422, code, **params)
            _refused(await c.patch(url, json={"steps": steps}), 422, code, **params)
            imported = await _import(c, *steps)
            _refused(imported, 422, code, **params)
            assert imported.json()["detail"]["message"] in imported.json()["detail"]["errors"]
        assert (await c.get("/api/workflows")).json()["total"] == before
        assert (await c.get(url)).json()["steps_config"] == made.json()["steps_config"]


async def test_a_workflow_that_may_get_stuck_is_stored_and_says_so(realdb):
    me = str(realdb.info("a").users["ap_manager"])
    steps = _steps(_level(me), _level(me, min_amount="1000"))
    async with realdb.client(key="a", role="admin") as c:
        made = await c.post("/api/workflows", json={"name": "w", "steps": steps})
        imported = await _import(c, *steps)
        assert (made.status_code, imported.status_code) == (201, 201), imported.text
        url = f"/api/workflows/{made.json()['id']}"
        saved = await c.patch(url, json={"steps": steps, "is_active": True})
        for resp in (made, imported, saved, await c.get(url)):
            assert _found(resp.json()["approval_warnings"]) == [(MAY, [1, 2])]
        # The list does not work it out, and does not claim there is nothing.
        listed = (await c.get("/api/workflows")).json()["items"]
        assert {w["approval_warnings"] for w in listed} == {None}


async def test_one_stored_before_the_rule_loads_and_runs_but_is_not_put_in_force(realdb):
    me = str(realdb.info("a").users["ap_manager"])
    # The inverted band is skipped, so an invoice on these steps is approved today.
    steps = {"steps": _steps(_level(me), _level(min_amount="9", max_amount="1"))}
    definition = await _stored(realdb, steps)
    async with realdb.sessionmaker("a")() as s:
        version = WorkflowVersion(
            organization_id=realdb.info("a").org_id,
            definition_id=definition,
            version_number=1,
            steps_config=steps,
        )
        experiment = WorkflowExperiment(
            organization_id=realdb.info("a").org_id,
            name="old",
            workflow_definition_id=definition,
            config_a={"steps": _steps({})},
            config_b=steps,
            status="draft",
            assignments={},
        )
        s.add_all([version, experiment])
        await s.commit()
        version_id, experiment_id = version.id, experiment.id
    async with realdb.client(key="a", role="admin") as c:
        url = f"/api/workflows/{definition}"
        read = await c.get(url)
        assert (read.status_code, read.json()["steps_config"]) == (200, steps)
        assert (await c.get(f"{url}/export")).status_code == 200
        assert (await c.patch(url, json={"name": "renamed"})).status_code == 200
        for resp in (
            await c.patch(url, json={"is_active": True}),
            await c.post(f"{url}/restore/{version_id}"),
            await c.post(f"/api/experiments/{experiment_id}/start"),
        ):
            _refused(resp, 409, BAND, level=2)
        mended = await c.patch(url, json={"steps": _steps(_level(me)), "is_active": True})
        assert mended.status_code == 200, mended.text
    invoice_id = await _invoice_on(realdb, definition, steps)
    async with realdb.client(key="a", role="ap_manager") as c:
        approved = await c.post(f"/api/invoices/{invoice_id}/approve", json={})
    assert approved.status_code == 200, approved.text


async def test_an_active_workflow_with_such_levels_can_be_switched_off(realdb):
    stuck = {"steps": _steps(_level(ANN), _level(ANN))}
    definition = await _stored(realdb, stuck, active=True)
    async with realdb.sessionmaker("a")() as s:
        s.add(
            WorkflowDefinition(
                name="other",
                steps_config={"steps": _steps({})},
                is_active=True,
                organization_id=realdb.info("a").org_id,
            )
        )
        await s.commit()
    async with realdb.client(key="a", role="admin") as c:
        resp = await c.patch(f"/api/workflows/{definition}", json={"is_active": False})
    assert resp.status_code == 200, resp.text


async def test_switching_on_refuses_the_stuck_arm_of_a_running_experiment(realdb):
    definition = await _stored(realdb, {"steps": _steps({})})
    async with realdb.sessionmaker("a")() as s:
        s.add(
            WorkflowExperiment(
                organization_id=realdb.info("a").org_id,
                name="old",
                workflow_definition_id=definition,
                config_a={"steps": _steps({})},
                config_b={"steps": _steps(_level(min_amount="9", max_amount="1"))},
                status="running",
                assignments={},
            )
        )
        await s.commit()
    async with realdb.client(key="a", role="admin") as c:
        resp = await c.patch(f"/api/workflows/{definition}", json={"is_active": True})
        _refused(resp, 409, BAND, level=1)
        assert (await c.get(f"/api/workflows/{definition}")).json()["is_active"] is False


async def test_an_experiments_arm_is_refused_when_saved(realdb):
    definition = await _stored(realdb, {"steps": _steps({})})
    async with realdb.client(key="a", role="admin") as c:
        resp = await c.post(
            "/api/experiments",
            json={
                "name": "x",
                "workflow_definition_id": str(definition),
                "config_a": {"steps": _steps({})},
                "config_b": {"steps": _steps(_level(ANN), _level(ANN))},
            },
        )
    assert resp.status_code == 422 and "different people" in resp.text


def test_the_chains_own_reading_is_the_one_asked():
    """What this module borrows from ``approval_chain``: renamed there, this
    says so before a save fails."""
    for name in ("_ways_to_clear", "_exact_count", "_share_out", "_TooManyChoices", "_to_decimal"):
        assert hasattr(approval_chain, name)


async def test_the_adaptive_threshold_still_applies_onto_such_levels(realdb):
    """It changes one amount on steps already in force, so it does not ask."""
    from tests.test_adaptive_workflows import _seed_clean_vendors, _set_adaptive_min_history

    info = realdb.info("a")
    steps = {"steps": _steps({}, _level(min_amount="9", max_amount="1"))}
    await _set_adaptive_min_history(realdb, info.org_id, 3)
    definition = await _stored(realdb, steps, active=True)
    await _seed_clean_vendors(
        realdb.sessionmaker("a"),
        info.org_id,
        info.users["ap_manager"],
        [("Clean A", 5000, 3), ("Clean B", 3000, 3), ("Clean C", 1000, 3)],
    )
    async with realdb.client(key="a", role="admin") as c:
        resp = await c.post("/api/adaptive/threshold-recommendation/apply", json={})
        assert resp.status_code == 200, resp.text
        stored = (await c.get(f"/api/workflows/{definition}")).json()["steps_config"]["steps"][0]
    assert stored["config"]["auto_approve_below"] is not None

"""The parts of ``docs/decisions.md`` §885 that depend on more than who has
signed: the CFO gate, an ``all`` level's escalation, chains with very many
choices, and stored approval steps no approval can be decided on."""

from __future__ import annotations

import copy
import random
import uuid
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import delete, event, select

from app.models.exception import Exception as APException
from app.models.invoice import Invoice, InvoiceStatus
from app.models.workflow import WorkflowInstance
from app.services.approval_chain import (
    APPROVAL_NOT_NAMED_APPROVER,
    APPROVAL_SEAT_NEEDED_LATER,
    UnreadableApprovalStep,
    _level_satisfied,
    apply_escalation,
    chain_state_of,
    later_level_needing,
    segregation_conflicts,
    specific_approver_ids,
)
from app.services.approval_chain_conflict import find_conflicts, surface_segregation_conflict
from app.services.approval_escalation import _escalate_tenant
from app.services.review import resolve_approval_config
from app.services.workflow_builder import WORKFLOW_APPROVAL_INVALID
from tests.test_approval_seat_needed_later import A, B, C, D, _chain, _instance, _lvl, _started
from tests.test_delegation_all_mode_chain import _approve as _approve_as
from tests.test_delegation_all_mode_chain import _away, people  # noqa: F401
from tests.test_review_actions_parity import _assert_parity, _invoice, _verdict

OVERDUE = timedelta(hours=48)


# --- the CFO gate: the rule -------------------------------------------------


def test_a_seat_without_a_signer_the_cfo_gate_takes_is_no_reserve():
    levels = _started(_lvl(), _lvl(A, B))
    assert later_level_needing(levels, 0, {A}) is None
    assert later_level_needing(levels, 0, {A}, (), {A: A}) == 1
    assert later_level_needing(levels, 0, {A}, (), {A: A, B: B}) is None


def test_a_cfo_standing_in_for_a_later_seat_is_a_reserve_and_can_be_used_up():
    """B is no CFO, but B's delegate C is: C can fill B's seat, once."""
    signers = {A: A, B: C, C: C}
    levels = _started(_lvl(), _lvl(A, B))
    assert later_level_needing(levels, 0, {A}, (), signers) is None
    assert later_level_needing(levels, 0, {A}, {C}, signers) == 1
    assert later_level_needing(levels, 0, {A}, {B}, signers) == 1
    # C may not sign the first level when only B's seat is on the second.
    assert later_level_needing(_started(_lvl(), _lvl(B)), 0, {C}, (), signers) == 1
    # One stand-in for two seats of an `all` level fills one: it cannot clear
    # anyway, so nobody is refused for it.
    both = {A: C, B: C}
    assert later_level_needing(_started(_lvl(), _lvl(A, B, mode="all")), 0, {C}, (), both) is None
    # Two levels resting on one stand-in: no more than one of them clears.
    two_levels = _started(_lvl(), _lvl(A), _lvl(B, D))
    assert later_level_needing(two_levels, 0, {D}, (), {**both, D: D}) == 2


def _cfo_finishes(levels, current, cfos, stand_ins) -> bool:
    """Whether the CFOs, signing for themselves or for whom they stand in, can
    clear the chain in some order, asking no rule of the app but whether a
    level is satisfied."""
    return current >= len(levels) or any(
        _cfo_finishes(*after, cfos, stand_ins)
        for _, after in _cfo_signatures(levels, current, cfos, stand_ins)
    )


def _cfo_signatures(levels, current, cfos, stand_ins):
    """Each signature the gate would take on ``current``: who it uses up, and
    the chain after it."""
    used = {
        uid
        for lvl in levels
        for a in lvl["approvals"]
        for uid in (a["user_id"], a.get("on_behalf_of"))
    }
    named = levels[current]["approver_ids"]
    for who in cfos - used:
        seats = [who] if who in named or not named else []
        seats = seats or [p for p in named if stand_ins.get(p) == who and p not in used]
        for seat in seats:
            after = copy.deepcopy(levels)
            after[current]["approvals"].append(
                {"user_id": who, **({} if seat == who else {"on_behalf_of": seat})}
            )
            done = _level_satisfied(after[current])
            yield {who, seat}, (after, current + 1 if done else current)


def test_under_the_cfo_gate_a_signature_is_refused_exactly_when_nothing_could_follow():
    """Several hundred random chains, CFOs and stand-ins: nobody is refused on
    a chain that could still be completed, nor accepted where that ends it."""
    rng, seen = random.Random(5000), {True: 0, False: 0}
    ids = [str(uuid.UUID(int=n)) for n in range(1, 7)]
    for _ in range(600):
        cfos = set(rng.sample(ids, rng.randint(1, 4)))
        others = [p for p in ids if p not in cfos]
        stand_ins = {p: rng.choice(sorted(cfos)) for p in others if rng.random() < 0.5}
        signers = {p: p for p in cfos} | stand_ins
        levels = _started(
            *(
                _lvl(
                    *rng.sample(ids, rng.randint(0, 3)),
                    mode=rng.choice(["any", "all"]),
                    required=rng.randint(1, 2),
                )
                for _ in range(rng.randint(2, 3))
            )
        )
        if not _cfo_finishes(levels, 0, cfos, stand_ins):
            continue
        for using, after in list(_cfo_signatures(levels, 0, cfos, stand_ins)):
            refused = later_level_needing(levels, 0, using, (), signers) is not None
            if after[1] == 0:
                continue  # level 1 needs more signatures: not only the later levels decide
            assert refused is not _cfo_finishes(*after, cfos, stand_ins), (levels, using, signers)
            seen[refused] += 1
    assert min(seen.values()) > 20, seen


def test_the_conflict_report_leaves_out_seats_the_cfo_gate_empties():
    levels = _started(_lvl(A, B, name="Final"))
    assert segregation_conflicts(levels, {A}) == []
    assert [c["name"] for c in segregation_conflicts(levels, {A}, seat_signers={A: A})] == ["Final"]
    # Nobody refused by segregation: short of a CFO, not a segregation conflict.
    assert segregation_conflicts(levels, {C}, seat_signers={}) == []


@pytest.mark.parametrize("mode", ["any", "all"])
def test_an_escalation_takes_on_nobody_the_cfo_gate_would_refuse(mode):
    instance = _instance(_lvl(A, mode=mode, targets=[B, C]))
    later = datetime.now(UTC) + OVERDUE
    assert apply_escalation(copy.deepcopy(instance), now=later, seat_signers={}) is False
    assert apply_escalation(instance, now=later, seat_signers={C: C}) is True
    ids = chain_state_of(instance.state_data)["levels"][0]["approver_ids"]
    assert C in ids and B not in ids


# --- an `all` level's escalation: every target must then sign ---------------


def _escalated_ids(*levels, **kw) -> list[str] | None:
    instance = _instance(*levels)
    if not apply_escalation(instance, now=datetime.now(UTC) + OVERDUE, **kw):
        return None
    return chain_state_of(instance.state_data)["levels"][0]["approver_ids"]


def test_an_all_level_takes_on_only_targets_the_later_levels_can_spare_together():
    """Level 2 can spare B or C, not both. Taking both on left nobody who could
    finish: each was then refused level 1."""
    assert _escalated_ids(_lvl(A, mode="all", targets=[B, C]), _lvl(B, C)) == [B]
    assert _escalated_ids(_lvl(A, mode="all", targets=[B, C]), _lvl(B, C, D)) == [B, C]
    # `any`: one of them signs, so both may be offered it.
    assert _escalated_ids(_lvl(A, targets=[B, C]), _lvl(B, C)) == [A, B, C]


def test_an_all_level_does_not_take_on_two_targets_with_one_signer():
    signers = {B: D, C: D}
    level = _lvl(A, mode="all", targets=[B, C])
    assert _escalated_ids(level, seat_signers=signers) == [B]


def _finishes(levels: list[dict], current: int) -> bool:
    """Whether some order of signatures the approval ACCEPTS clears the chain."""
    if current >= len(levels):
        return True
    used = {a["user_id"] for lvl in levels for a in lvl["approvals"]}
    for who in levels[current]["approver_ids"]:
        if who in used or later_level_needing(levels, current, {who}) is not None:
            continue
        after = copy.deepcopy(levels)
        after[current]["approvals"].append({"user_id": who})
        if _finishes(after, current + 1 if _level_satisfied(after[current]) else current):
            return True
    return False


def test_an_escalation_never_leaves_a_chain_nobody_can_finish():
    rng, escalated = random.Random(885), 0
    ids = [str(uuid.UUID(int=n)) for n in range(1, 7)]
    for _ in range(500):
        levels = [
            _lvl(ids[0], mode=rng.choice(["any", "all"]), targets=rng.sample(ids[1:], 3)),
            *(
                _lvl(*rng.sample(ids[1:], rng.randint(1, 4)), required=rng.randint(1, 2))
                for _ in range(rng.randint(1, 2))
            ),
        ]
        instance = _instance(*levels)
        started = chain_state_of(instance.state_data)["levels"]
        if not _finishes(copy.deepcopy(started), 0):
            continue
        if apply_escalation(instance, now=datetime.now(UTC) + OVERDUE):
            escalated += 1
            after = chain_state_of(instance.state_data)["levels"]
            assert _finishes(copy.deepcopy(after), 0), (started, after)
    assert escalated > 100


# --- very many choices ------------------------------------------------------


@pytest.mark.parametrize("others", [7, 8, 9, 30])
def test_a_harmful_signature_is_refused_however_many_levels_can_escalate(others):
    """The last level clears by X and Y, or by A in their place. X is taken by
    level 2, so it is A or nobody."""
    ids = [str(uuid.UUID(int=n)) for n in range(100, 200)]
    x, y = ids[:2]
    two_way = [_lvl(ids[2 + i], mode="all", targets=[ids[50 + i]]) for i in range(others)]
    levels = _started(_lvl(), _lvl(x), *two_way, _lvl(x, y, mode="all", targets=[A]))
    assert later_level_needing(levels, 0, {A}) == others + 2
    # One of the unrelated levels' people is still free to sign.
    assert later_level_needing(levels, 0, {ids[2]}) is None


def test_past_the_limit_a_later_seat_holder_is_refused(monkeypatch):
    monkeypatch.setattr("app.services.approval_chain._MAX_CHOICES", 3)
    level = _lvl(A, B, mode="all", targets=[C, D])
    levels = _started(_lvl(), *[level] * 6)
    assert later_level_needing(levels, 0, {A}) == 1
    assert later_level_needing(levels, 0, {str(uuid.uuid4())}) is None


# --- the CFO gate: the doors ------------------------------------------------


def _over_limit(*levels) -> dict:
    return {
        "amount": "5000.00",
        "approval_config": _chain(*levels, require_cfo_above="1000"),
    }


async def _post(realdb, role, invoice_id):
    async with realdb.client(key="a", role=role) as c:
        return await c.post(f"/api/invoices/{invoice_id}/approve", json={})


async def _queued(realdb, role, invoice_id) -> bool:
    async with realdb.client(key="a", role=role) as c:
        resp = await c.get("/api/invoices/ids", params={"awaiting_my_decision": "true"})
    assert resp.status_code == 200, resp.text
    return str(invoice_id) in resp.text


@pytest.mark.asyncio
@pytest.mark.parametrize("amount, refused", [("5000.00", True), ("900.00", False)])
async def test_over_the_limit_the_cfo_may_not_use_up_the_only_cfo_seat(realdb, amount, refused):
    """Level 2 names the CFO and a manager. Over the CFO limit the manager
    cannot sign it, so the CFO is the only one left for it."""
    users = realdb.info("a").users
    row = _over_limit(_lvl(), _lvl(str(users["cfo"]), str(users["ap_manager"]), name="Final"))
    invoice_id = await _invoice(realdb, **{**row, "amount": amount})
    verdict = (await _verdict(realdb, "cfo", invoice_id))["approve"]
    assert (verdict and verdict["code"]) == (APPROVAL_SEAT_NEEDED_LATER if refused else None)
    assert await _queued(realdb, "cfo", invoice_id) is not refused
    _assert_parity(verdict, await _post(realdb, "cfo", invoice_id), amount)


@pytest.mark.asyncio
async def test_a_chain_a_cfo_stand_in_can_finish_is_not_refused(realdb, people):  # noqa: F811
    """Two people name the seats of level 2: the first CFO and a manager who is
    away with another CFO standing in. The first CFO signs level 1, the
    stand-in signs for the manager, and the invoice is approved."""
    from app.models.user import Role, User
    from tests.members import add_member

    b = realdb.info("b")
    async with realdb.control_sessionmaker()() as s:
        role = await s.scalar(
            select(Role.id).where(Role.name == "cfo", Role.organization_id.is_(None))
        )
        user = User(
            id=uuid.uuid4(),
            email=f"cfo-{uuid.uuid4()}@bookkeeping.test",
            full_name="Second CFO",
            is_active=True,
            organization_id=b.org_id,
            must_change_password=False,
        )
        s.add(user)
        await s.flush()
        membership = await add_member(s, user, role_ids=[role])
        await s.commit()
        from app.api.deps import create_access_token

        cfo_two = {
            "user_id": user.id,
            "token": create_access_token(user.id, b.org_id, membership.id),
        }
    away = await people["make"]("away", **_away(cfo_two["user_id"]))
    cfo = b.users["cfo"]

    from tests.test_delegation_all_mode_chain import _invoice_with_all_level

    invoice_id = await _invoice_with_all_level(
        realdb,
        [cfo, away["user_id"]],
        uploaded_by=uuid.uuid4(),
        first_level=[cfo],
        parallel_mode="any",
    )
    async with realdb.sessionmaker("b")() as s:
        instance = await s.scalar(
            select(WorkflowInstance).where(WorkflowInstance.invoice_id == invoice_id)
        )
        steps = copy.deepcopy(instance.steps_config_snapshot)
        steps["steps"][0]["config"]["require_cfo_above"] = "1000"
        instance.steps_config_snapshot = steps
        await s.commit()
    resp = await _approve_as(realdb, realdb.token("b", "cfo"), invoice_id)
    assert resp.status_code == 200, resp.text
    resp = await _approve_as(realdb, cfo_two["token"], invoice_id)
    assert resp.status_code == 200, resp.text
    async with realdb.sessionmaker("b")() as s:
        assert (await s.get(Invoice, invoice_id)).status == InvoiceStatus.approved
    async with realdb.control_sessionmaker()() as s:
        await s.execute(delete(User).where(User.id == cfo_two["user_id"]))
        await s.commit()


@pytest.mark.asyncio
async def test_the_report_and_the_sweep_read_the_cfo_gate(realdb):
    """The CFO entered the invoice, so only a manager is left on the level, and
    over the limit no manager can sign it. Neither can the escalation target."""
    users = realdb.info("a").users
    level = _lvl(
        str(users["cfo"]), str(users["ap_manager"]), name="Final", targets=[str(users["admin"])]
    )
    for amount, reported in (("5000.00", True), ("900.00", False)):
        row = {**_over_limit(level), "amount": amount}
        invoice_id = await _invoice(realdb, uploaded_by=users["cfo"], **row)
        async with realdb.sessionmaker("a")() as s:
            invoice = await s.get(Invoice, invoice_id)
            instance = await s.scalar(
                select(WorkflowInstance).where(WorkflowInstance.invoice_id == invoice_id)
            )
            config = await resolve_approval_config(s, invoice, instance)
            found = await find_conflicts(
                s, invoice, instance, approval_config=config, org_settings=None
            )
            assert bool(found) is reported, amount
            row = await surface_segregation_conflict(s, invoice, instance)
            assert (row is not None) is reported
            await s.rollback()

        info = realdb.info("a")
        await _escalate_tenant(info.db_name, datetime.now(UTC) + OVERDUE, org_id=info.org_id)
        async with realdb.sessionmaker("a")() as s:
            instance = await s.scalar(
                select(WorkflowInstance).where(WorkflowInstance.invoice_id == invoice_id)
            )
            opened = await s.scalar(
                select(APException.id).where(
                    APException.invoice_id == invoice_id,
                    APException.exception_type == "approval_chain_conflict",
                )
            )
            assert bool(chain_state_of(instance.state_data)) is not reported
            assert (opened is not None) is reported


@pytest.mark.asyncio
async def test_a_page_asks_who_holds_the_cfo_role_once(realdb):
    """The control-plane reads do not grow with the rows."""
    from tests import conftest

    control_engine = conftest._sweep_control_engine
    users = realdb.info("a").users
    statements: list[str] = []

    def record(_conn, _cursor, statement, *_):
        statements.append(statement)

    counts = []
    event.listen(control_engine.sync_engine, "before_cursor_execute", record)
    try:
        for _ in range(2):
            for _ in range(3):
                await _invoice(
                    realdb, **_over_limit(_lvl(), _lvl(str(users["cfo"]), str(users["ap_manager"])))
                )
            statements.clear()
            async with realdb.client(key="a", role="cfo") as c:
                resp = await c.get(
                    "/api/invoices", params={"include": "review_actions", "page_size": 50}
                )
            assert resp.status_code == 200, resp.text
            counts.append(len(statements))
    finally:
        event.remove(control_engine.sync_engine, "before_cursor_execute", record)
    assert counts[0] == counts[1] > 0


# --- stored steps no approval can be decided on -----------------------------


@pytest.mark.parametrize(
    "config, expected",
    [
        ({}, []),
        ({"approver_ids": []}, []),
        ({"approver_ids": [A]}, [A]),
        ({"approver_id": A}, [A]),
        ({"approver_ids": [], "approver_id": A}, [A]),
        ({"approver_ids": None, "approver_id": A}, [A]),
        ({"approver_ids": [B], "approver_id": A}, [B]),
    ],
)
def test_who_a_named_approver_step_names(config, expected):
    assert specific_approver_ids(config) == expected


BAD_LISTS = [None, 0, False, "", {}, "abc", 5, {"id": "x"}]


@pytest.mark.parametrize("value", BAD_LISTS)
def test_an_approver_list_that_is_no_list_is_never_read_as_nobody(value):
    with pytest.raises(UnreadableApprovalStep):
        specific_approver_ids({"approver_ids": value})


def test_the_older_single_approver_does_not_excuse_an_unreadable_list():
    with pytest.raises(UnreadableApprovalStep):
        specific_approver_ids({"approver_ids": "abc", "approver_id": A})


async def _assert_refused_everywhere(realdb, invoice_id, field, level):
    verdict = await _verdict(realdb, "ap_manager", invoice_id)
    assert verdict["approve"]["code"] == WORKFLOW_APPROVAL_INVALID, verdict
    assert verdict["approve"]["params"] == {"step": 1, "level": level, "field": field}
    assert verdict["reject"] is None
    resp = await _post(realdb, "ap_manager", invoice_id)
    assert resp.status_code == 409, resp.text
    _assert_parity(verdict["approve"], resp, (field, level))
    # The list, its verdicts and the queue still answer.
    async with realdb.client(key="a", role="ap_manager") as c:
        page = await c.get("/api/invoices", params={"include": "review_actions", "page_size": 50})
        bulk = await c.post(
            "/api/invoices/bulk/status", json={"ids": [str(invoice_id)], "status": "approved"}
        )
    assert page.status_code == 200 and str(invoice_id) in page.text, page.text[:300]
    assert bulk.json()["skipped"][0]["code"] == WORKFLOW_APPROVAL_INVALID, bulk.text
    assert await _queued(realdb, "ap_manager", invoice_id) is False
    async with realdb.sessionmaker("a")() as s:
        assert (await s.get(Invoice, invoice_id)).status == InvoiceStatus.ready_for_review


@pytest.mark.asyncio
async def test_a_named_approver_step_with_an_unreadable_list_opens_to_nobody(realdb):
    for value in BAD_LISTS[:5]:
        config = {"approver_strategy": "specific", "approver_ids": value}
        invoice_id = await _invoice(realdb, approval_config=config)
        await _assert_refused_everywhere(realdb, invoice_id, "approver_ids", None)
    # The two documented forms still open and still name.
    open_step = await _invoice(
        realdb, approval_config={"approver_strategy": "specific", "approver_ids": []}
    )
    assert (await _verdict(realdb, "ap_manager", open_step))["approve"] is None
    legacy = {"approver_strategy": "specific", "approver_ids": None}
    legacy["approver_id"] = str(realdb.info("a").users["cfo"])
    named = await _invoice(realdb, approval_config=legacy)
    assert (await _verdict(realdb, "cfo", named))["approve"] is None
    verdict = await _verdict(realdb, "ap_manager", named)
    assert verdict["approve"]["code"] == APPROVAL_NOT_NAMED_APPROVER


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "levels, field, level",
    [
        ([{"approver_ids": None}], "approver_ids", 1),
        ([{"approver_ids": []}, {"approver_ids": "abc"}], "approver_ids", 2),
        ([{"approver_ids": [], "required_approvals": None}], "required_approvals", 1),
        ([{}, {"approver_ids": [], "required_approvals": "2"}], "required_approvals", 2),
        # `all` counts nobody, so an odd count there stops nothing (below).
        # The first level does not apply to this amount: numbered as configured.
        ([{"min_amount": 9000}, {"approver_ids": 0}], "approver_ids", 2),
        ("abc", "approval_chain", None),
        (["abc"], "approval_chain", 1),
        ([{"routing_rules": "abc"}], "routing_rules", 1),
        ([{"min_amount": "NaN"}], "min_amount", 1),
    ],
)
async def test_a_stored_chain_that_cannot_be_read_is_refused_not_an_error(
    realdb, levels, field, level
):
    config = {"approver_strategy": "chain", "approval_chain": levels}
    invoice_id = await _invoice(realdb, approval_config=config)
    await _assert_refused_everywhere(realdb, invoice_id, field, level)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "state, field, level",
    [
        ([{"approver_ids": None, "required": 1}], "approver_ids", 1),
        ([{"approver_ids": [], "required": None}], "required_approvals", 1),
        ([{"approver_ids": [], "approvals": None}], "approval_chain", 1),
        ([{"approver_ids": "abc", "required": 1, "level": 0}], "approver_ids", 1),
        (["abc"], "approval_chain", 1),
        ("abc", "approval_chain", None),
    ],
)
async def test_a_started_chain_that_cannot_be_read_is_refused_not_an_error(
    realdb, state, field, level
):
    level = level and level + 1  # numbered as configured, by `routing`
    invoice_id = await _invoice(realdb, approval_config=_chain(_lvl()))
    async with realdb.sessionmaker("a")() as s:
        instance = await s.scalar(
            select(WorkflowInstance).where(WorkflowInstance.invoice_id == invoice_id)
        )
        # `routing` as a chain the sweep started carries it: re-routing copies a
        # started level's approvers over, and must not read these as nobody.
        chain = {"levels": state, "current_level": 0, "routing": [1]}
        instance.state_data = {"approval_levels": chain if state != "abc" else state}
        await s.commit()
    await _assert_refused_everywhere(realdb, invoice_id, field, level)


@pytest.mark.asyncio
async def test_a_value_the_approval_never_reads_refuses_nobody(realdb):
    levels = [{"parallel_mode": "all", "approver_ids": [], "required_approvals": None}]
    levels[0]["escalation_to_user_ids"] = "abc"
    invoice_id = await _invoice(
        realdb, approval_config={"approver_strategy": "chain", "approval_chain": levels}
    )
    assert (await _verdict(realdb, "ap_manager", invoice_id))["approve"] is None
    assert (await _post(realdb, "ap_manager", invoice_id)).status_code == 200


@pytest.mark.asyncio
async def test_correcting_an_invoice_whose_signed_chain_cannot_restart_is_refused(realdb):
    """The edit discards the signatures and starts the chain again on the new
    figures; a level it cannot start answers the same refusal, not a 500."""
    invoice_id = await _invoice(
        realdb,
        approval_config={
            "approver_strategy": "chain",
            "approval_chain": [{"approver_ids": []}, {"approver_ids": "abc"}],
        },
    )
    signed = _started(_lvl(), _lvl())
    signed[0]["approvals"] = [{"user_id": A}]
    async with realdb.sessionmaker("a")() as s:
        instance = await s.scalar(
            select(WorkflowInstance).where(WorkflowInstance.invoice_id == invoice_id)
        )
        instance.state_data = {"approval_levels": {"levels": signed, "current_level": 1}}
        await s.commit()
    async with realdb.client(key="a", role="ap_manager") as c:
        resp = await c.patch(f"/api/invoices/{invoice_id}", json={"amount": "77.00"})
    assert resp.status_code == 409, resp.text
    assert resp.json()["detail"]["code"] == WORKFLOW_APPROVAL_INVALID
    assert resp.json()["detail"]["params"]["level"] == 2


@pytest.mark.asyncio
async def test_an_error_that_is_no_stored_value_is_not_dressed_as_a_refusal(realdb, monkeypatch):
    def broken(*_a, **_k):
        raise ValueError("a bug")

    monkeypatch.setattr("app.services.approval_chain.ensure_chain_routed", broken)
    invoice_id = await _invoice(realdb, approval_config=_chain(_lvl()))
    with pytest.raises(ValueError, match="a bug"):
        await _post(realdb, "ap_manager", invoice_id)

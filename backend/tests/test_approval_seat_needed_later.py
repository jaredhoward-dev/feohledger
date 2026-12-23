"""A signature a later chain level needs is refused at the earlier one
(``approval_seat_needed_later``, ``docs/decisions.md`` §885).

One person signs one level of a chain. On a chain whose first level names
nobody, a named approver of a later level could sign the first and leave the
later one waiting for someone it does not name. The rule is pure
(``approval_chain.later_level_needing``) and checked first, DB-free, including
against every possible order of signatures; then through the doors that approve,
the verdicts the page reads and the "awaiting my decision" queue (``realdb``).
"""

from __future__ import annotations

import copy
import itertools
import random
import uuid
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from sqlalchemy import select

from app.models.invoice import Invoice, InvoiceStatus
from app.models.workflow import AuditLog, WorkflowInstance
from app.services.approval_chain import (
    APPROVAL_LEVEL_REUSE,
    APPROVAL_SEAT_NEEDED_LATER,
    _share_out,
    advance_approval_chain,
    apply_escalation,
    chain_state_of,
    init_chain_state,
    later_level_needing,
    segregation_conflicts,
    started_level,
)
from tests.test_delegation_all_mode_chain import _approve as _approve_as
from tests.test_delegation_all_mode_chain import (
    _away,
    _invoice_with_all_level,
    _state,
    people,  # noqa: F401 — fixture
)
from tests.test_review_actions_parity import _assert_parity, _invoice, _verdict

A, B, C, D = (str(uuid.UUID(int=n)) for n in range(1, 5))


def _lvl(*approvers, name="", mode="any", required=1, targets=(), hours=None) -> dict:
    return {
        "name": name,
        "approver_ids": list(approvers),
        "parallel_mode": mode,
        "required_approvals": required,
        "escalation_hours": hours or (24 if targets else None),
        "escalation_to_user_ids": list(targets),
    }


def _started(*levels) -> list[dict]:
    return [started_level(level, i) for i, level in enumerate(levels)]


def _instance(*levels) -> SimpleNamespace:
    instance = SimpleNamespace(state_data={})
    init_chain_state(instance, list(levels))
    return instance


def _refusal(instance, actor, **kw) -> dict | None:
    try:
        advance_approval_chain(instance, uuid.UUID(actor), **kw)
    except HTTPException as exc:
        assert exc.status_code == 403
        return exc.detail
    return None


# --- the rule ---------------------------------------------------------------


@pytest.mark.parametrize(
    "later, signer_needed",
    [
        ([_lvl(A)], True),
        ([_lvl(B)], False),
        # `any` needs `required`; `all` needs every seat.
        ([_lvl(A, B)], False),
        ([_lvl(A, B, required=2)], True),
        ([_lvl(A, B, C, required=2)], False),
        ([_lvl(A, B, mode="all")], True),
        # An escalation target can stand in, in both modes, or be the one needed.
        ([_lvl(A, targets=[C])], False),
        ([_lvl(A, B, mode="all", targets=[C])], False),
        ([_lvl(A, targets=[A])], True),
        ([{**_lvl(A, targets=[C]), "escalation_hours": None}], True),
        # A level that names nobody asks for nobody in particular.
        ([_lvl()], False),
        ([_lvl(), _lvl(A)], True),
        # A level that cannot clear anyway is not the signature's doing.
        ([_lvl(A, required=2)], False),
        ([_lvl(B, required=2), _lvl(A)], True),
    ],
)
def test_who_a_later_level_needs(later, signer_needed):
    found = later_level_needing(_started(_lvl(), *later), 0, {A})
    assert (found is not None) is signer_needed


def test_two_later_levels_cannot_both_rest_on_the_same_person():
    """Each level alone still has B; together they do not."""
    levels = _started(_lvl(), _lvl(A, B), _lvl(B))
    assert later_level_needing(levels, 0, {A}) == 1
    assert later_level_needing(levels, 0, {B}) == 2
    assert later_level_needing(levels, 0, {C}) is None
    # A third approver on either level frees both.
    assert later_level_needing(_started(_lvl(), _lvl(A, B, C), _lvl(B)), 0, {A}) is None


def test_someone_segregation_refuses_fills_no_later_seat():
    levels = _started(_lvl(), _lvl(A, B))
    assert later_level_needing(levels, 0, {A}) is None
    assert later_level_needing(levels, 0, {A}, {B}) == 1
    # Nor does a refused escalation target.
    levels = _started(_lvl(), _lvl(A, targets=[C]))
    assert later_level_needing(levels, 0, {A}, {C}) == 1


def test_a_person_who_already_signed_an_earlier_level_is_no_reserve():
    levels = _started(_lvl(), _lvl(), _lvl(A, B))
    levels[0]["approvals"] = [{"user_id": B}]
    assert later_level_needing(levels, 1, {A}) == 2


def test_a_delegate_uses_up_the_delegators_seat_and_their_own():
    levels = _started(_lvl(A), _lvl(A, C, mode="all"), _lvl(D))
    assert later_level_needing(levels, 0, {D, A}) == 1
    assert later_level_needing(_started(_lvl(A, B), _lvl(D)), 0, {D, A}) == 1
    assert later_level_needing(_started(_lvl(A, B), _lvl(C)), 0, {D, A}) is None


@pytest.mark.parametrize("approver_ids", [None, 0, False, "abc", {"id": A}])
def test_a_later_approver_list_that_is_no_list_is_refused_not_guessed_at(approver_ids):
    levels = _started(_lvl(), _lvl(A, B))
    levels[1]["approver_ids"] = approver_ids
    assert later_level_needing(levels, 0, {C}) == 1


@pytest.mark.parametrize("count", [None, "2", "two", [], float("nan"), float("inf")])
def test_a_later_count_that_is_no_number_refuses_whoever_holds_a_seat_there(count):
    levels = _started(_lvl(), _lvl(A, B, C, required=count))
    assert later_level_needing(levels, 0, {A}) == 1
    assert later_level_needing(levels, 0, {D}) is None


@pytest.mark.parametrize("count, needed", [(0, False), (-1, False), (1.5, True), (10**12, False)])
def test_an_odd_number_is_read_as_the_level_will_compare_it(count, needed):
    levels = _started(_lvl(), _lvl(A, B, required=count))
    assert (later_level_needing(levels, 0, {A}) is not None) is needed


def test_many_levels_with_two_ways_to_clear_stay_quick():
    """A and B clear one such level and C a second; without A only C is left."""
    level = _lvl(A, B, mode="all", targets=[C])
    assert later_level_needing(_started(_lvl(), *[level] * 40), 0, {A}) == 1
    assert _share_out([]) == {}


def _completable(levels: list[dict], current: int, refused: set[str]) -> bool:
    """Whether SOME order of signatures clears ``levels``: every eligible
    signer tried at every step. ``any`` levels, no escalation."""
    if current >= len(levels):
        return True
    level = levels[current]
    used = {a["user_id"] for lvl in levels for a in lvl["approvals"]}
    if len(level["approvals"]) >= level["required"]:
        return _completable(levels, current + 1, refused)
    for who in level["approver_ids"] or [A, B, C, D, "spare-1", "spare-2", "spare-3"]:
        if who in used or who in refused:
            continue
        level["approvals"].append({"user_id": who})
        done = _completable(levels, current, refused)
        level["approvals"].pop()
        if done:
            return True
    return False


def test_the_rule_agrees_with_trying_every_order_of_signatures():
    """On chains that can be completed, a signature is refused exactly when no
    order of later signatures completes the chain after it. So the refusal is
    never premature, and always leaves the chain someone to sign it."""
    rng = random.Random(885)
    people_, seen = [A, B, C, D], {True: 0, False: 0}
    for _ in range(400):
        levels = _started(
            _lvl(),
            *(
                _lvl(*rng.sample(people_, rng.randint(1, 3)), required=rng.randint(1, 2))
                for _ in range(rng.randint(1, 3))
            ),
        )
        refused = set(rng.sample(people_, rng.randint(0, 1)))
        if not _completable(copy.deepcopy(levels), 0, refused):
            continue
        for who in people_:
            if who in refused:
                continue
            after = copy.deepcopy(levels)
            after[0]["approvals"].append({"user_id": who})
            completable = _completable(after, 0, refused)
            needed = later_level_needing(levels, 0, {who}, refused)
            assert (needed is None) is completable, (levels, who, refused)
            seen[completable] += 1
    assert min(seen.values()) > 50, seen


# --- the approval -----------------------------------------------------------


def test_the_refusal_names_the_level_and_writes_nothing():
    instance = _instance(_lvl(name="Anyone"), _lvl(A, name="Finance sign-off"))
    before = copy.deepcopy(instance.state_data)
    detail = _refusal(instance, A)
    assert detail["code"] == APPROVAL_SEAT_NEEDED_LATER
    assert detail["params"] == {"level": "Finance sign-off"}
    assert "Finance sign-off" in detail["message"]
    assert "reject the invoice" in detail["message"]
    assert instance.state_data == before

    # Someone else signs the first level, and A the one that names them.
    assert _refusal(instance, B) is None
    assert advance_approval_chain(instance, uuid.UUID(A)) is True


def test_an_unnamed_level_is_named_by_its_place():
    assert _refusal(_instance(_lvl(), _lvl(A)), A)["params"] == {"level": "Level 2"}


def test_a_named_level_refuses_too_and_the_only_signer_is_told_why():
    """A is the only one who can sign either level: no chain rule can clear
    it. A is told so at the first level, before a signature is spent."""
    instance = _instance(_lvl(A), _lvl(A, name="CFO"))
    assert _refusal(instance, A)["params"] == {"level": "CFO"}
    assert not any(lvl["approvals"] for lvl in chain_state_of(instance.state_data)["levels"])


def test_level_reuse_is_still_its_own_refusal():
    instance = _instance(_lvl(), _lvl(A, B), _lvl(A, B, C))
    assert _refusal(instance, A) is None
    assert _refusal(instance, A)["code"] == APPROVAL_LEVEL_REUSE


def test_a_delegate_is_refused_for_the_delegator_a_later_level_needs():
    instance = _instance(_lvl(A, B), _lvl(A, name="CFO"))
    assert _refusal(instance, D, on_behalf_of=A)["code"] == APPROVAL_SEAT_NEEDED_LATER
    assert _refusal(instance, D, on_behalf_of=B) is None


# --- escalation and the conflict report agree -------------------------------


def _escalated(instance, **kw) -> bool:
    return apply_escalation(instance, now=datetime.now(UTC) + timedelta(hours=48), **kw)


@pytest.mark.parametrize("mode", ["any", "all"])
def test_an_escalation_never_brings_in_someone_a_later_level_needs(mode):
    """`all` mode would replace B with C, who the approval then refuses."""
    instance = _instance(_lvl(B, mode=mode, targets=[C]), _lvl(C))
    assert _escalated(instance) is False
    assert chain_state_of(instance.state_data)["levels"][0]["approver_ids"] == [B]

    instance = _instance(_lvl(B, mode=mode, targets=[C, D]), _lvl(C))
    assert _escalated(instance) is True
    ids = chain_state_of(instance.state_data)["levels"][0]["approver_ids"]
    assert D in ids and C not in ids


def test_a_level_only_a_later_seat_holder_could_rescue_is_reported():
    levels = _started(_lvl(B, name="First", targets=[C]), _lvl(C))
    assert [c["name"] for c in segregation_conflicts(levels, {B})] == ["First"]
    levels = _started(_lvl(B, name="First", targets=[C]), _lvl(C, D))
    assert segregation_conflicts(levels, {B}) == []


# --- the doors, the verdict and the queue -----------------------------------


def _chain(*levels, **config) -> dict:
    return {"approver_strategy": "chain", "approval_chain": list(levels), **config}


async def _signatures(realdb, invoice_id, key="a") -> tuple[InvoiceStatus, int, int]:
    async with realdb.sessionmaker(key)() as s:
        invoice = await s.get(Invoice, invoice_id)
        instance = (
            await s.execute(
                select(WorkflowInstance).where(WorkflowInstance.invoice_id == invoice_id)
            )
        ).scalar_one()
        audits = (
            await s.scalars(
                select(AuditLog).where(
                    AuditLog.entity_id == invoice_id,
                    AuditLog.action.in_(["invoice.approval_step", "invoice.approved"]),
                )
            )
        ).all()
        levels = chain_state_of(instance.state_data).get("levels") or []
        return invoice.status, sum(len(lvl["approvals"]) for lvl in levels), len(audits)


@pytest.mark.asyncio
async def test_the_verdict_and_the_queue_say_what_approve_does(realdb):
    """Before anyone signs: the CFO, whom level 2 needs, is refused level 1 and
    does not see it as theirs; a manager is offered it, signs, and it is then
    the CFO's turn."""
    cfo = str(realdb.info("a").users["cfo"])
    invoice_id = await _invoice(
        realdb, approval_config=_chain(_lvl(name="Anyone"), _lvl(cfo, name="CFO sign-off"))
    )

    async def queued(role) -> bool:
        async with realdb.client(key="a", role=role) as c:
            resp = await c.get("/api/invoices/ids", params={"awaiting_my_decision": "true"})
        assert resp.status_code == 200, resp.text
        return str(invoice_id) in resp.text

    verdict = await _verdict(realdb, "cfo", invoice_id)
    assert verdict["approve"]["code"] == APPROVAL_SEAT_NEEDED_LATER
    assert verdict["approve"]["params"] == {"level": "CFO sign-off"}
    # Sending it back stays open to them, the way out when nobody else can sign.
    assert verdict["reject"] is None
    assert (await queued("cfo"), await queued("ap_manager")) == (False, True)
    async with realdb.client(key="a", role="cfo") as c:
        resp = await c.post(f"/api/invoices/{invoice_id}/approve", json={})
    assert resp.status_code == 403, resp.text
    _assert_parity(verdict["approve"], resp, "needed later")
    assert await _signatures(realdb, invoice_id) == (InvoiceStatus.ready_for_review, 0, 0)

    assert (await _verdict(realdb, "ap_manager", invoice_id))["approve"] is None
    async with realdb.client(key="a", role="ap_manager") as c:
        resp = await c.post(f"/api/invoices/{invoice_id}/approve", json={})
    assert resp.status_code == 200, resp.text
    assert (await queued("cfo"), await queued("ap_manager")) == (True, False)
    assert (await _verdict(realdb, "cfo", invoice_id))["approve"] is None
    async with realdb.client(key="a", role="cfo") as c:
        resp = await c.post(f"/api/invoices/{invoice_id}/approve", json={})
    assert resp.status_code == 200, resp.text
    status, signed, _ = await _signatures(realdb, invoice_id)
    assert (status, signed) == (InvoiceStatus.approved, 2)


@pytest.mark.asyncio
@pytest.mark.parametrize("opted_out", [False, True])
async def test_the_uploader_is_no_reserve_unless_segregation_is_off(realdb, opted_out):
    """Level 2 names the CFO and the admin who entered the invoice. Only the
    CFO can sign it, so the CFO may not sign level 1; with segregation off the
    admin can, and the CFO may."""
    users = realdb.info("a").users
    invoice_id = await _invoice(
        realdb,
        uploaded_by=users["admin"],
        approval_config=_chain(
            _lvl(),
            _lvl(str(users["cfo"]), str(users["admin"])),
            require_segregation=not opted_out,
        ),
    )
    verdict = await _verdict(realdb, "cfo", invoice_id)
    code = verdict["approve"] and verdict["approve"]["code"]
    assert code == (None if opted_out else APPROVAL_SEAT_NEEDED_LATER)
    async with realdb.client(key="a", role="cfo") as c:
        resp = await c.post(f"/api/invoices/{invoice_id}/approve", json={})
    _assert_parity(verdict["approve"], resp, opted_out)


@pytest.mark.asyncio
async def test_a_stand_in_for_two_signs_for_the_one_no_later_level_needs(realdb, people):  # noqa: F811
    """D stands in for X and Z on the first level; the second needs X. The
    configured order would pick X's seat, which D may not use up, so D signs
    for Z. Standing in for X alone, D is refused."""
    x = await people["make"]("xavier", **_away(people["d"]))
    z = await people["make"]("zeno", **_away(people["d"]))
    for first, expected in (([x, z], 200), ([x], 403)):
        invoice_id = await _invoice_with_all_level(
            realdb,
            [x["user_id"]],
            uploaded_by=uuid.uuid4(),
            first_level=[p["user_id"] for p in first],
        )
        resp = await _approve_as(realdb, people["d_token"], invoice_id)
        assert resp.status_code == expected, resp.text
        _inv, approvals, _rows = await _state(realdb, invoice_id)
        if expected == 200:
            assert [a["on_behalf_of"] for a in approvals] == [str(z["user_id"])]
        else:
            assert resp.json()["detail"]["code"] == APPROVAL_SEAT_NEEDED_LATER
            assert approvals == []


@pytest.mark.asyncio
async def test_the_service_an_exception_agent_approves_through_refuses(realdb):
    """An agent approves by calling ``review.approve_invoice`` as the person who
    ran it. The coordinator turns any refusal from there into an escalation
    (``test_exception_agent_approval_refusal``)."""
    from app.services import review

    cfo = realdb.info("a").users["cfo"]
    invoice_id = await _invoice(realdb, approval_config=_chain(_lvl(), _lvl(str(cfo))))
    async with realdb.sessionmaker("a")() as s:
        invoice = await s.get(Invoice, invoice_id)
        with pytest.raises(HTTPException) as refused:
            await review.approve_invoice(
                s,
                invoice,
                actor_id=cfo,
                actor_name="AI agent",
                actor_roles={"cfo"},
            )
        await s.rollback()
    assert refused.value.detail["code"] == APPROVAL_SEAT_NEEDED_LATER


def test_every_seat_combination_is_shared_out_once_per_person():
    """`_share_out` moves people between seats rather than giving up."""
    for order in itertools.permutations([{A}, {A, B}, {B, C}]):
        needs = [(i, [[frozenset(p)]]) for i, p in enumerate(order)]
        signs = _share_out(needs)
        assert sorted(signs) == [A, B, C]
        assert all(who in order[idx] for who, idx in signs.items())
    assert _share_out([(0, [[frozenset({A})]]), (1, [[frozenset({A})]])]) is None

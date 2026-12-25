"""``docs/decisions.md`` §922: two ways a chain level used to stop with nothing
said.

* A signature that leaves its own level impossible to clear, because the level's
  escalation needs the same person, is refused with
  ``approval_wait_for_escalation`` when waiting would clear it.
* A level past the CFO limit with too few seats a CFO can sign opens an
  ``approval_chain_conflict`` row with a sentence of its own.
"""

from __future__ import annotations

import copy
import random
import uuid
from collections import Counter
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from sqlalchemy import select, update

from app.config import settings
from app.models.exception import Exception as APException
from app.models.invoice import Invoice, InvoiceStatus
from app.models.workflow import WorkflowDefinition, WorkflowInstance
from app.services import approval_chain
from app.services.approval_chain import (
    APPROVAL_WAIT_FOR_ESCALATION,
    cfo_shortfalls,
    chain_state_of,
    refuse_before_escalation,
    segregation_conflicts,
)
from app.services.approval_chain_conflict import find_conflicts, surface_segregation_conflict
from app.services.approval_escalation import _escalate_tenant
from app.services.email_action_token import (
    ACTION_APPROVE,
    CHANNEL_EMAIL,
    build_action_token,
    digest_of_invoice,
)
from app.services.payment_gates import PAYMENT_BLOCKING_EXCEPTION_TYPES
from app.services.review import (
    APPROVAL_CFO_REQUIRED,
    _escalation_will_come,
    resolve_approval_config,
)
from tests.test_approval_chain_every_order import (
    DONE,
    PEOPLE,
    _finished_without_waiting,
    _World,
)
from tests.test_approval_seat_needed_later import A, B, C, D, _instance, _lvl, _started
from tests.test_approval_seat_signers_and_stored_steps import _over_limit, _post
from tests.test_delegation_all_mode_chain import (
    _approve,
    _away,
    _invoice_with_all_level,
    _state,
    people,  # noqa: F401 — fixture
)
from tests.test_review_actions_parity import _invoice

OVERDUE = timedelta(hours=48)


# --- the refusal: the rule --------------------------------------------------


class _Lookup:
    """Everybody in ``able`` can approve; ``delegates`` are in force."""

    def __init__(self, able, delegates=()) -> None:
        self.able, self.away = set(able), dict(delegates)

    async def approvers(self, ids, _organization_id) -> set[str]:
        return {i for i in ids if i in self.able}

    async def delegates(self, ids, _organization_id) -> dict[str, str]:
        return {i: self.away[i] for i in ids if i in self.away}


def _told_to_wait(
    instance, actor, *, behalf=None, refused=(), able=(A, B, C, D), delegates=(), signers=None
) -> dict | None:
    invoice = SimpleNamespace(
        organization_id="o", uploaded_by_id=None, segregation_actor_ids=list(refused)
    )
    before = copy.deepcopy(instance.state_data)
    try:
        _finished_without_waiting(
            refuse_before_escalation(
                None,
                instance,
                invoice,
                uuid.UUID(actor),
                {},
                on_behalf_of=behalf,
                seat_signers=signers,
                receipt_recorder_ids=(),
                inspection_recorder_ids=(),
                approvers=_Lookup(able, delegates),
            )
        )
    except HTTPException as exc:
        assert exc.status_code == 403
        assert exc.detail["code"] == APPROVAL_WAIT_FOR_ESCALATION
        return exc.detail["params"]
    finally:
        assert instance.state_data == before
    return None


def test_a_target_who_stands_in_for_another_seat_is_told_to_wait():
    """B entered the invoice, so only the escalation to C can fill B's seat; C
    stands in for A, and may sign the level once."""
    level = _lvl(A, B, mode="all", name="Directors", targets=[C])
    assert _told_to_wait(_instance(level), C, behalf=A, refused=[B]) == {"level": "Directors"}
    # A signs as themselves: C is still there for B's seat.
    assert _told_to_wait(_instance(level), A, refused=[B]) is None


def test_an_any_level_two_short_is_the_same():
    level = _lvl(A, B, required=2, targets=[C])
    assert _told_to_wait(_instance(level), C, behalf=A, refused=[B]) == {"level": "Level 1"}
    # One signature is enough, or a third person is on the level.
    assert _told_to_wait(_instance({**level, "required_approvals": 1}), C, behalf=A) is None
    third = _lvl(A, B, D, required=2, targets=[C])
    assert _told_to_wait(_instance(third), C, behalf=A, refused=[B]) is None


def test_a_seat_whose_holder_has_left_counts_as_one_nobody_fills():
    level = _lvl(A, B, mode="all", targets=[C])
    assert _told_to_wait(_instance(level), C, behalf=A, able=[A, C]) is not None
    # Everybody is still here: B signs, and no escalation is needed.
    assert _told_to_wait(_instance(level), C, behalf=A) is None


def test_the_escalation_may_run_through_the_person_under_the_cfo_gate():
    """A is a CFO on the level and stands in for the target, C, who is not.
    B is no CFO, so the level clears only once C has replaced both seats."""
    level = _lvl(A, B, mode="all", targets=[C])
    assert _told_to_wait(_instance(level), A, signers={A: A, C: A}) is not None
    # Another CFO stands in for the target: nothing is lost by A signing.
    assert _told_to_wait(_instance(level), A, signers={A: A, C: D, D: D}) is None


@pytest.mark.parametrize(
    "why, level, kw",
    [
        ("no escalation", _lvl(A, B, mode="all"), {}),
        ("no hours", {**_lvl(A, B, mode="all", targets=[C]), "escalation_hours": None}, {}),
        ("hours the sweep cannot read", _lvl(A, B, mode="all", targets=[C], hours="24"), {}),
        ("another target can do it", _lvl(A, B, mode="all", targets=[C, D]), {}),
        ("the level names nobody", _lvl(targets=[C]), {}),
        # Waiting is no use either: the only target is refused too.
        ("the target is refused", _lvl(A, B, mode="all", targets=[C]), {"refused": [B, C]}),
    ],
)
def test_anything_less_than_certain_leaves_the_signature_alone(why, level, kw):
    assert _told_to_wait(_instance(level), C, behalf=A, **{"refused": [B], **kw}) is None, why


def test_no_promise_when_a_later_level_could_not_clear_afterwards():
    """Waiting would clear this level, but the next one is out of reach either
    way; and a person the next level needs gets that level's own refusal."""
    level = _lvl(A, B, mode="all", targets=[C])
    kw = {"behalf": A, "refused": [B]}
    assert _told_to_wait(_instance(level, _lvl(D)), C, **kw) is not None
    assert _told_to_wait(_instance(level, _lvl(B)), C, **kw) is None
    assert _told_to_wait(_instance(level, _lvl(C)), C, **kw) is None


def test_after_the_escalation_nobody_is_told_to_wait():
    instance = _instance(_lvl(A, B, mode="all", targets=[C]))
    late = datetime.now(UTC) + OVERDUE
    assert approval_chain.apply_escalation(instance, now=late, ineligible=[B])
    assert _told_to_wait(instance, C, refused=[B]) is None


def test_the_refusal_is_true_on_random_chains():
    """Whoever is told to wait would have made the chain impossible to finish,
    and it can still be finished without that signature."""
    seen = Counter()
    # Few random chains put anybody in this place, so the seeds are counted together.
    for seed in range(3):
        _walk(random.Random(seed), seen)
    assert seen["told"] > 20, seen
    assert not seen["missed"], seen


def _walk(rng: random.Random, seen: Counter) -> None:
    for _ in range(1500):
        world = _World(rng)
        state = copy.deepcopy(world.first.state_data)
        for _step in range(4):
            nexts = []
            for person in PEOPLE:
                after = world.sign(state, person)
                if after != DONE and not isinstance(after, dict):
                    continue
                named = [
                    a
                    for lvl in (chain_state_of(after)["levels"] if after != DONE else ())
                    for a in lvl["approvals"]
                    if a["user_id"] == person
                ]
                if after == DONE:
                    continue
                told = _told_to_wait(
                    SimpleNamespace(state_data=copy.deepcopy(state)),
                    person,
                    behalf=named[0].get("on_behalf_of"),
                    able=PEOPLE,
                    delegates=world.delegates,
                    signers=world.signers,
                )
                if told:
                    seen["told"] += 1
                    assert world.finishable(state), (state, person)
                    assert not world.finishable(after), (state, person)
                elif world.finishable(state) and not world.finishable(after):
                    seen["missed"] += 1
                else:
                    nexts.append(after)
            if not nexts:
                break
            state = rng.choice(nexts)


_CHAIN_STEP = {"approver_strategy": "chain"}
_CHAIN_STEPS = {"steps": [{"type": "approval", "config": _CHAIN_STEP}]}


def _in(status: InvoiceStatus) -> SimpleNamespace:
    return SimpleNamespace(status=status)


def test_the_sweep_has_to_be_coming(monkeypatch):
    instance = SimpleNamespace(state="active", steps_config_snapshot=_CHAIN_STEPS)
    review = _in(InvoiceStatus.ready_for_review)
    monkeypatch.setattr(settings, "approval_escalation_enabled", False)
    assert not _escalation_will_come(instance, review, _CHAIN_STEP)
    monkeypatch.setattr(settings, "approval_escalation_enabled", True)
    assert _escalation_will_come(instance, review, _CHAIN_STEP)
    assert _escalation_will_come(instance, review, _CHAIN_STEP, changed_fields=["description"])
    # The refusal takes the correction back, and the chain it routed with it.
    assert not _escalation_will_come(instance, review, _CHAIN_STEP, changed_fields=["amount"])
    assert not _escalation_will_come(
        SimpleNamespace(state="active", steps_config_snapshot=None), review, _CHAIN_STEP
    )
    instance.state = "completed"
    assert not _escalation_will_come(instance, review, _CHAIN_STEP)


def test_an_instance_answers_from_its_own_frozen_steps(monkeypatch):
    """Never from the config the caller resolved, which for an instance with
    nothing frozen is the live definition's."""
    monkeypatch.setattr(settings, "approval_escalation_enabled", True)
    review = _in(InvoiceStatus.ready_for_review)
    single = {"steps": [{"type": "approval", "config": {"approver_strategy": "single"}}]}
    frozen_single = SimpleNamespace(state="active", steps_config_snapshot=single)
    assert not _escalation_will_come(frozen_single, review, _CHAIN_STEP)
    frozen_chain = SimpleNamespace(state="active", steps_config_snapshot=_CHAIN_STEPS)
    assert _escalation_will_come(frozen_chain, review, {"approver_strategy": "single"})
    assert _escalation_will_come(frozen_chain, review, {})


def test_without_an_instance_the_active_workflow_answers(monkeypatch):
    """The sweep's next tick gives an invoice in review its instance from the
    active workflow (decisions §941), so its steps say whether to wait
    (decisions §972)."""
    review = _in(InvoiceStatus.ready_for_review)
    monkeypatch.setattr(settings, "approval_escalation_enabled", True)
    assert _escalation_will_come(None, review, _CHAIN_STEP)
    assert _escalation_will_come(None, review, _CHAIN_STEP, changed_fields=["description"])
    assert not _escalation_will_come(None, review, _CHAIN_STEP, changed_fields=["amount"])
    # No active workflow, or one whose approval step is no chain: the sweep
    # gives such an invoice nothing.
    assert not _escalation_will_come(None, review, {})
    assert not _escalation_will_come(None, review, {"approver_strategy": "single"})
    # Nor an invoice outside review.
    for status in InvoiceStatus:
        if status is not InvoiceStatus.ready_for_review:
            assert not _escalation_will_come(None, _in(status), _CHAIN_STEP), status
    monkeypatch.setattr(settings, "approval_escalation_enabled", False)
    assert not _escalation_will_come(None, review, _CHAIN_STEP)


# --- the refusal: the doors -------------------------------------------------


async def _short_level(realdb, people) -> uuid.UUID:  # noqa: F811
    """An ``all`` level naming X, who is away with D standing in, and somebody
    who has left; its escalation goes to D."""
    x = await people["make"]("xavier", **_away(people["d"]))
    invoice_id = await _invoice_with_all_level(
        realdb, [x["user_id"], uuid.uuid4()], uploaded_by=uuid.uuid4()
    )
    async with realdb.sessionmaker("b")() as s:
        instance = await s.scalar(
            select(WorkflowInstance).where(WorkflowInstance.invoice_id == invoice_id)
        )
        steps = copy.deepcopy(instance.steps_config_snapshot)
        steps["steps"][0]["config"]["approval_chain"][0].update(
            escalation_hours=24, escalation_to_user_ids=[str(people["d"])]
        )
        instance.steps_config_snapshot = steps
        await s.commit()
    return invoice_id


@pytest.fixture
def sweep_on(monkeypatch):
    monkeypatch.setattr(settings, "approval_escalation_enabled", True)


@pytest.mark.asyncio
async def test_told_to_wait_then_approved_after_the_escalation(realdb, people, sweep_on):  # noqa: F811
    invoice_id = await _short_level(realdb, people)
    c = realdb.client(key="b", role="ap_manager")
    async with c:
        verdict = (await c.get(f"/api/invoices/{invoice_id}/review-actions")).json()
    resp = await _approve(realdb, people["d_token"], invoice_id)
    assert resp.status_code == 403, resp.text
    detail = resp.json()["detail"]
    assert detail["code"] == APPROVAL_WAIT_FOR_ESCALATION
    assert detail["params"] == {"level": "Directors"}
    assert "“Directors”" in detail["message"]
    assert verdict["approve"] == detail
    # Sending it back stays open.
    assert verdict["reject"] is None
    inv, approvals, rows = await _state(realdb, invoice_id)
    assert (inv.status, approvals, rows) == (InvoiceStatus.ready_for_review, [], [])

    b = realdb.info("b")
    await _escalate_tenant(b.db_name, datetime.now(UTC) + OVERDUE, org_id=b.org_id)
    resp = await _approve(realdb, people["d_token"], invoice_id)
    assert resp.status_code == 200, resp.text
    inv, approvals, _rows = await _state(realdb, invoice_id)
    assert inv.status != InvoiceStatus.ready_for_review
    assert len(approvals) == 1


@pytest.mark.asyncio
async def test_with_the_sweep_off_nobody_is_told_to_wait(realdb, people, monkeypatch):  # noqa: F811
    monkeypatch.setattr(settings, "approval_escalation_enabled", False)
    invoice_id = await _short_level(realdb, people)
    resp = await _approve(realdb, people["d_token"], invoice_id)
    assert resp.status_code == 200, resp.text


@pytest.mark.asyncio
async def test_bulk_approve_and_the_email_link_say_so_too(
    realdb,
    people,  # noqa: F811
    sweep_on,
    monkeypatch,
):
    """Bulk skips the row with the code; the email page prints the sentence and
    keeps the link usable, so the same mail works after the escalation. Chat
    buttons approve nothing at all (decisions §668)."""
    monkeypatch.setattr(settings, "email_action_signing_key", "wait-key")
    invoice_id = await _short_level(realdb, people)
    async with realdb.client(key="b", role="ap_manager") as c:
        resp = await c.post(
            "/api/invoices/bulk/status", json={"ids": [str(invoice_id)], "status": "approved"}
        )
    assert resp.status_code == 200, resp.text
    (skip,) = resp.json()["skipped"]
    assert (skip["id"], skip["code"]) == (str(invoice_id), APPROVAL_WAIT_FOR_ESCALATION)
    assert skip["params"] == {"level": "Directors"}

    b = realdb.info("b")
    async with realdb.sessionmaker("b")() as s:
        facts = digest_of_invoice(await s.get(Invoice, invoice_id), review_round=0)
    token = build_action_token(
        tenant_slug=b.slug,
        invoice_id=invoice_id,
        facts=facts,
        actor_id=people["d"],
        action=ACTION_APPROVE,
        signing_key="wait-key",
        ttl_hours=168,
        channel=CHANNEL_EMAIL,
    )
    async with realdb.client(key="b", role=None) as c:
        resp = await c.post(f"/api/invoices/email-action/{token}/confirm")
        assert "Wait until the level has escalated, then approve." in resp.text
        _inv, approvals, _rows = await _state(realdb, invoice_id)
        assert approvals == []
        await _escalate_tenant(b.db_name, datetime.now(UTC) + OVERDUE, org_id=b.org_id)
        resp = await c.post(f"/api/invoices/email-action/{token}/confirm")
    assert "has been approved" in resp.text
    assert (await _state(realdb, invoice_id))[0].status != InvoiceStatus.ready_for_review


# --- the refusal: an invoice stored without its workflow ---------------------


async def _instances(realdb, invoice_id: uuid.UUID) -> list[WorkflowInstance]:
    async with realdb.sessionmaker("b")() as s:
        return list(
            (
                await s.execute(
                    select(WorkflowInstance).where(WorkflowInstance.invoice_id == invoice_id)
                )
            ).scalars()
        )


async def _stored_without_instance(realdb, invoice_id: uuid.UUID) -> None:
    """Leave ``invoice_id`` as an invoice stored before every path froze its
    workflow is (decisions §891): no instance, and the steps it had are the
    active workflow of the workspace."""
    async with realdb.sessionmaker("b")() as s:
        instance = await s.scalar(
            select(WorkflowInstance).where(WorkflowInstance.invoice_id == invoice_id)
        )
        definition = await s.get(WorkflowDefinition, instance.definition_id)
        definition.steps_config = copy.deepcopy(instance.steps_config_snapshot)
        definition.is_active = True
        await s.delete(instance)
        await s.commit()


@pytest.mark.asyncio
async def test_without_an_instance_told_to_wait_then_approved_after_the_escalation(
    realdb,
    people,  # noqa: F811
    sweep_on,
):
    """The sweep's next tick reaches such an invoice (decisions §941), so the
    signature its escalation needs is refused before that tick too (decisions
    §972). The refusal leaves no instance behind; the sweep creates it."""
    invoice_id = await _short_level(realdb, people)
    await _stored_without_instance(realdb, invoice_id)
    c = realdb.client(key="b", role="ap_manager")
    async with c:
        verdict = (await c.get(f"/api/invoices/{invoice_id}/review-actions")).json()
    assert await _instances(realdb, invoice_id) == []

    resp = await _approve(realdb, people["d_token"], invoice_id)
    assert resp.status_code == 403, resp.text
    detail = resp.json()["detail"]
    assert detail["code"] == APPROVAL_WAIT_FOR_ESCALATION
    assert detail["params"] == {"level": "Directors"}
    assert verdict["approve"] == detail
    assert verdict["reject"] is None
    assert await _instances(realdb, invoice_id) == []
    async with realdb.sessionmaker("b")() as s:
        assert (await s.get(Invoice, invoice_id)).status == InvoiceStatus.ready_for_review

    b = realdb.info("b")
    await _escalate_tenant(b.db_name, datetime.now(UTC) + OVERDUE, org_id=b.org_id)
    assert len(await _instances(realdb, invoice_id)) == 1
    resp = await _approve(realdb, people["d_token"], invoice_id)
    assert resp.status_code == 200, resp.text
    inv, approvals, _rows = await _state(realdb, invoice_id)
    assert inv.status != InvoiceStatus.ready_for_review
    assert len(approvals) == 1


@pytest.mark.asyncio
async def test_without_an_instance_and_no_escalating_level_nobody_is_told_to_wait(
    realdb,
    people,  # noqa: F811
    sweep_on,
):
    """The same level with no escalation set on it: waiting would bring nobody,
    so the signature is accepted as it is for an invoice with its instance."""
    x = await people["make"]("xavier", **_away(people["d"]))
    invoice_id = await _invoice_with_all_level(
        realdb, [x["user_id"], uuid.uuid4()], uploaded_by=uuid.uuid4()
    )
    await _stored_without_instance(realdb, invoice_id)
    async with realdb.client(key="b", role="ap_manager") as c:
        verdict = (await c.get(f"/api/invoices/{invoice_id}/review-actions")).json()
    assert verdict["approve"] is None
    resp = await _approve(realdb, people["d_token"], invoice_id)
    assert resp.status_code == 200, resp.text
    assert len(await _instances(realdb, invoice_id)) == 1


@pytest.mark.asyncio
async def test_without_an_instance_and_the_sweep_off_nobody_is_told_to_wait(
    realdb,
    people,  # noqa: F811
    monkeypatch,
):
    monkeypatch.setattr(settings, "approval_escalation_enabled", False)
    invoice_id = await _short_level(realdb, people)
    await _stored_without_instance(realdb, invoice_id)
    resp = await _approve(realdb, people["d_token"], invoice_id)
    assert resp.status_code == 200, resp.text


# --- a level short of a CFO: the rule ---------------------------------------


def _names(found) -> list[str]:
    return [c["name"] for c in found]


@pytest.mark.parametrize(
    "level, short",
    [
        (_lvl(B), True),
        (_lvl(A, B), False),
        (_lvl(A, B, required=2), True),
        (_lvl(A, B, mode="all"), True),
        # An escalation to a CFO rescues it; one to a manager does not.
        (_lvl(B, targets=[A]), False),
        (_lvl(B, targets=[C]), True),
        # D is away with the CFO standing in.
        (_lvl(D), False),
        # Open to every approver, a CFO included.
        (_lvl(), False),
        # Too few approvers with or without the limit: not about the CFO.
        (_lvl(B, required=2), False),
    ],
)
def test_which_levels_are_short_of_a_cfo(level, short):
    levels = _started({**level, "name": "Final"})
    assert _names(cfo_shortfalls(levels, (), {A: A, D: A})) == (["Final"] if short else [])
    assert cfo_shortfalls(levels, (), None) == []
    # It was not a segregation conflict, and is not one now.
    assert segregation_conflicts(levels, (), seat_signers={A: A, D: A}) == []


def test_the_seats_without_a_cfo_are_the_ones_named():
    levels = _started(_lvl(A, B, C, mode="all", name="Final"))
    (found,) = cfo_shortfalls(levels, (), {A: A})
    assert found == {"level": 0, "name": "Final", "blocked_user_ids": [B, C]}


def test_a_cfo_segregation_refuses_leaves_the_level_short():
    """The only CFO is the escalation target and entered the invoice: nobody
    named on the level is refused, so segregation reports nothing."""
    levels = _started(_lvl(B, name="Final", targets=[A]))
    assert segregation_conflicts(levels, {A}, seat_signers={A: A}) == []
    assert _names(cfo_shortfalls(levels, {A}, {A: A})) == ["Final"]


# --- a level short of a CFO: the report -------------------------------------


async def _rows(realdb, invoice_id) -> list[APException]:
    async with realdb.sessionmaker("a")() as s:
        return list(
            await s.scalars(
                select(APException).where(
                    APException.invoice_id == invoice_id,
                    APException.exception_type == "approval_chain_conflict",
                )
            )
        )


@pytest.mark.asyncio
@pytest.mark.parametrize("segregation", [True, False])
async def test_the_sweep_reports_a_level_short_of_a_cfo_once(realdb, segregation):
    """Nobody on the level is involved in the invoice, and the manager named
    there is refused for the CFO limit."""
    users, info = realdb.info("a").users, realdb.info("a")
    row = _over_limit(_lvl(str(users["ap_manager"]), name="Final"))
    row["approval_config"]["require_segregation"] = segregation
    invoice_id = await _invoice(realdb, **row)
    resp = await _post(realdb, "ap_manager", invoice_id)
    assert resp.json()["detail"]["code"] == APPROVAL_CFO_REQUIRED

    for _ in range(2):
        await _escalate_tenant(info.db_name, datetime.now(UTC) + OVERDUE, org_id=info.org_id)
        (opened,) = await _rows(realdb, invoice_id)
    assert opened.description_code == "exception.approval_chain_cfo_shortfall"
    assert opened.description_params["levels"] == ["Final"]
    assert "“Final”" in opened.description
    assert "involved in creating" not in opened.description
    assert str(users["ap_manager"]) not in str(opened.description_params)
    assert opened.raised_by_user_id is None
    assert opened.exception_type not in PAYMENT_BLOCKING_EXCEPTION_TYPES

    # Closed by a person, it stays closed while nothing changed.
    async with realdb.sessionmaker("a")() as s:
        await s.execute(
            update(APException).where(APException.id == opened.id).values(status="dismissed")
        )
        await s.commit()
    await _escalate_tenant(info.db_name, datetime.now(UTC) + OVERDUE, org_id=info.org_id)
    assert len(await _rows(realdb, invoice_id)) == 1
    # And the manager may still not approve.
    resp = await _post(realdb, "ap_manager", invoice_id)
    assert resp.json()["detail"]["code"] == APPROVAL_CFO_REQUIRED


@pytest.mark.asyncio
async def test_below_the_limit_or_with_a_cfo_named_nothing_is_reported(realdb):
    users, info = realdb.info("a").users, realdb.info("a")
    manager, cfo = str(users["ap_manager"]), str(users["cfo"])
    below = {**_over_limit(_lvl(manager)), "amount": "900.00"}
    ids = [
        await _invoice(realdb, **below),
        await _invoice(realdb, **_over_limit(_lvl(manager, cfo))),
        await _invoice(realdb, **_over_limit(_lvl(manager, targets=[cfo]))),
    ]
    await _escalate_tenant(info.db_name, datetime.now(UTC), org_id=info.org_id)
    for invoice_id in ids:
        assert await _rows(realdb, invoice_id) == []


@pytest.mark.asyncio
async def test_a_cfos_signature_that_leaves_the_next_level_short_reports_it(realdb):
    """The CFO signs the first level; the second names only a manager."""
    users = realdb.info("a").users
    invoice_id = await _invoice(
        realdb, **_over_limit(_lvl(), _lvl(str(users["ap_manager"]), name="Final"))
    )
    resp = await _post(realdb, "cfo", invoice_id)
    assert resp.status_code == 200, resp.text
    (opened,) = await _rows(realdb, invoice_id)
    assert opened.description_code == "exception.approval_chain_cfo_shortfall"


@pytest.mark.asyncio
async def test_each_kind_of_strand_is_a_row_with_its_own_way_out(realdb):
    """Level 1's CFO entered the invoice: somebody else entering it would mend
    that. Level 2 names no CFO, and level 3 both an involved manager and no
    CFO: entering it again would change nothing there."""
    users = realdb.info("a").users
    cfo, manager = str(users["cfo"]), str(users["ap_manager"])
    row = _over_limit(
        _lvl(cfo, name="First"),
        _lvl(manager, name="Second"),
        _lvl(manager, cfo, mode="all", name="Third"),
    )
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
        assert [(c["name"], c.get("cfo_shortfall", False)) for c in found] == [
            ("First", False),
            ("Second", True),
            ("Third", True),
        ]
        assert await surface_segregation_conflict(s, invoice, instance) is not None
        assert await surface_segregation_conflict(s, invoice, instance) is None
        await s.commit()
    by_code = {
        r.description_code: r.description_params["levels"] for r in await _rows(realdb, invoice_id)
    }
    assert by_code == {
        "exception.approval_chain_conflict": ["First"],
        "exception.approval_chain_cfo_shortfall": ["Second", "Third"],
    }

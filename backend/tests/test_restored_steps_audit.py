"""A restore of replaced approval steps is audited once, and only when it stands
(decisions §1008).

``POST /invoices/{id}/approve`` and ``/complete`` put back the steps an admin
replaced (§945) before the gates that read them. The attempt can then be refused,
or stop to ask for an exchange rate or the anomaly answer and run again. In
``lambda`` audit mode a row is on the queue at once, out of a rollback's reach,
so the tests capture every row as it is handed over, in both modes. Real
Postgres; SQS, the FX provider and the model are fakes.
"""

from __future__ import annotations

import copy
import json
import uuid
from decimal import Decimal
from types import SimpleNamespace

import pytest
from sqlalchemy import func, select

from app.models.invoice import Invoice, InvoiceStatus
from app.models.notification import EVENT_INVOICE_ASSIGNED, Notification
from app.models.workflow import AuditLog, WorkflowInstance
from app.models.workflow_experiment import WorkflowExperiment
from app.services import audit, audit_dispatch
from app.services.approval_steps_repair import REPLACED_STEPS_KEY, STEPS_RESTORED_ACTION
from app.services.workflow_engine import CREATED_LATE_KEY, create_workflow_instance
from tests import test_exception_agents_outside_answers as agents
from tests.test_approval_seat_needed_later import _chain, _lvl
from tests.test_invoice_save_outside_answers import (
    CLEAN,
    _model,
    _platform_claude,  # noqa: F401 — an autouse fixture
    _provider,
    _set,
    _setup,
)

EXPERIMENT_ACTION = "invoice.experiment_assigned"


@pytest.fixture(params=["local", "lambda"])
def sent(request, monkeypatch) -> list[dict]:
    """Every audit row as it is handed over: to the session in ``local`` mode,
    to a fake queue, which no rollback empties, in ``lambda``."""
    rows: list[dict] = []
    if request.param == "local":
        log_action = audit.log_action

        async def _log(db, **kwargs):
            rows.append(json.loads(json.dumps(kwargs, default=str)))
            return await log_action(db, **kwargs)

        monkeypatch.setattr(audit, "log_action", _log)
        return rows

    def _one(**kwargs):
        rows.append(json.loads(kwargs["MessageBody"]))

    def _many(**kwargs):
        rows.extend(json.loads(entry["MessageBody"]) for entry in kwargs["Entries"])
        return {"Successful": [{"Id": entry["Id"]} for entry in kwargs["Entries"]]}

    client = SimpleNamespace(send_message=_one, send_message_batch=_many)
    monkeypatch.setattr(audit_dispatch.settings, "audit_mode", "lambda")
    monkeypatch.setattr(audit_dispatch, "_sqs_client", lambda: client)
    return rows


def _actions(sent) -> list[str]:
    return [row["action"] for row in sent]


def _steps(config) -> dict:
    return {"steps": [{"number": 1, "type": "approval", "enabled": True, "config": config}]}


async def _replaced(mk, invoice_id, old_config, *, new_config=None) -> None:
    """The invoice runs on steps an admin put in place of ``old_config``'s, which
    can be read again as it now stands."""
    async with mk() as s:
        instance = await s.scalar(
            select(WorkflowInstance).where(WorkflowInstance.invoice_id == invoice_id)
        )
        if instance is None:
            instance = await create_workflow_instance(s, await s.get(Invoice, invoice_id))
        instance.steps_config_snapshot = _steps(new_config or {})
        instance.state_data = {
            REPLACED_STEPS_KEY: {
                "steps": _steps(old_config),
                "definition_id": str(instance.definition_id),
            }
        }
        await s.commit()


async def _instance(mk, invoice_id) -> WorkflowInstance | None:
    async with mk() as s:
        return await s.scalar(
            select(WorkflowInstance).where(WorkflowInstance.invoice_id == invoice_id)
        )


async def _post(realdb, invoice_id, door, *, role="ap_manager", **body):
    async with realdb.client(key="a", role=role) as c:
        return await c.post(f"/api/invoices/{invoice_id}/{door}", json=body)


def _code(resp) -> str:
    return resp.json()["detail"]["code"]


async def _assert_still_replaced(mk, invoice_id) -> None:
    instance = await _instance(mk, invoice_id)
    assert REPLACED_STEPS_KEY in instance.state_data
    assert instance.steps_config_snapshot == _steps({})


def _assert_audited_once(sent, invoice_id, actor_id, old_config, before: str) -> None:
    """One row, naming who and which steps, ahead of the decision it allowed."""
    [row] = [r for r in sent if r["action"] == STEPS_RESTORED_ACTION]
    assert (row["entity_id"], row["actor_id"]) == (str(invoice_id), str(actor_id))
    assert row["details"]["new_steps"] == _steps(old_config)
    assert row["details"]["previous_steps"] == _steps({})
    actions = _actions(sent)
    assert actions.count(before) == 1
    assert actions.index(STEPS_RESTORED_ACTION) < actions.index(before)


#: Door → the status it starts from, a body that makes it ask, and its own row.
DOORS = {
    "approve": (InvoiceStatus.ready_for_review, {"amount": "640.25"}, "invoice.approved"),
    "complete": (InvoiceStatus.new, {}, "invoice.submitted_for_review"),
}
both = pytest.mark.parametrize("door", list(DOORS))


@both
async def test_a_restore_is_audited_once_by_the_attempt_that_stands(
    realdb, monkeypatch, sent, door
):
    """The rate and the model are both asked: the first attempt is rolled back,
    and has told the trail nothing."""
    status, body, decided = DOORS[door]
    mk, invoice_id = await _setup(realdb, status=status)
    manager = realdb.info("a").users["ap_manager"]
    old = {"approver_strategy": "specific", "approver_ids": [str(manager)]}
    await _replaced(mk, invoice_id, old)
    during_ask: list[list[str]] = []

    async def during(_n):
        during_ask.append(_actions(sent))
        await _assert_still_replaced(mk, invoice_id)

    asked = _provider(monkeypatch, during=during)
    fake = _model(monkeypatch, CLEAN, during=during)
    resp = await _post(realdb, invoice_id, door, **body)
    assert resp.status_code == 200, resp.text
    assert (asked, len(fake.calls)) == ([("EUR", "USD")], 1)
    assert during_ask == [[], []]
    _assert_audited_once(sent, invoice_id, manager, old, decided)
    instance = await _instance(mk, invoice_id)
    assert instance.steps_config_snapshot == _steps(old)
    assert REPLACED_STEPS_KEY not in instance.state_data


async def test_a_restore_a_correction_brings_about_is_audited_once(realdb, monkeypatch, sent):
    """The second place ``approve_invoice`` puts steps back: after the checks."""
    mk, invoice_id = await _setup(realdb, rule=False)
    manager = realdb.info("a").users["ap_manager"]
    old = _chain(_lvl(str(manager)), {"min_amount": 10000, "parallel_mode": "ALL"})
    await _replaced(mk, invoice_id, old)
    await _set(mk, invoice_id, amount=Decimal("20000.00"))
    _provider(monkeypatch)
    resp = await _post(realdb, invoice_id, "approve", amount="640.25")
    assert resp.status_code == 200, resp.text
    _assert_audited_once(sent, invoice_id, manager, old, "invoice.approved")


@both
async def test_an_invoice_moved_during_the_ask_leaves_no_row(realdb, monkeypatch, sent, door):
    status, body, _decided = DOORS[door]
    mk, invoice_id = await _setup(realdb, status=status, rule=False)
    await _replaced(mk, invoice_id, {})
    moved = {
        "approve": {"description": "Theirs"},
        "complete": {"status": InvoiceStatus.approved},
    }[door]

    async def during(_n):
        await _set(mk, invoice_id, **moved)

    asked = _provider(monkeypatch, during=during)
    resp = await _post(realdb, invoice_id, door, **body)
    stale = {"approve": "invoice_stale_approval", "complete": "invoice_stale_edit"}[door]
    assert (resp.status_code, _code(resp)) == (409, stale)
    assert asked == [("EUR", "USD")]
    assert sent == []
    await _assert_still_replaced(mk, invoice_id)


@pytest.mark.parametrize(
    "gate", ["not named", "cfo limit", "chain level", "seat needed later", "corrected"]
)
async def test_an_approval_the_old_steps_refuse_leaves_no_row(realdb, sent, gate):
    """Each gate still reads the steps put back, and its refusal undoes them."""
    mk, invoice_id = await _setup(realdb, currency="USD", rule=False)
    users = realdb.info("a").users
    manager, cfo = str(users["ap_manager"]), str(users["cfo"])
    named_cfo = {"approver_strategy": "specific", "approver_ids": [cfo]}
    old, code = {
        "not named": (named_cfo, "approval_not_named_approver"),
        "cfo limit": ({"require_cfo_above": "1"}, "approval_cfo_required"),
        "chain level": (_chain(_lvl(cfo)), "approval_not_named_approver"),
        "seat needed later": (
            _chain(_lvl(manager, cfo), _lvl(manager)),
            "approval_seat_needed_later",
        ),
        "corrected": (
            _chain(_lvl(cfo), {"min_amount": 10000, "parallel_mode": "ALL"}),
            "approval_not_named_approver",
        ),
    }[gate]
    await _replaced(mk, invoice_id, old)
    body = {}
    if gate == "corrected":
        await _set(mk, invoice_id, amount=Decimal("20000.00"))
        body = {"amount": "640.25"}
    resp = await _post(realdb, invoice_id, "approve", **body)
    assert resp.status_code in (403, 409), resp.text
    assert _code(resp) == code
    assert STEPS_RESTORED_ACTION not in _actions(sent)
    await _assert_still_replaced(mk, invoice_id)


@pytest.mark.parametrize("why", ["fields", "clerk"])
async def test_a_submit_refused_after_the_restore_leaves_no_row(realdb, sent, why):
    mk, invoice_id = await _setup(realdb, currency="USD", rule=False, status=InvoiceStatus.new)
    await _replaced(mk, invoice_id, {})
    role, expected = "ap_manager", 422
    if why == "fields":
        await _set(mk, invoice_id, invoice_number="")
    else:
        # The steps put back have no approval, so a clerk may not close it.
        async with mk() as s:
            instance = await s.scalar(
                select(WorkflowInstance).where(WorkflowInstance.invoice_id == invoice_id)
            )
            state = copy.deepcopy(instance.state_data)
            state[REPLACED_STEPS_KEY]["steps"]["steps"][0]["enabled"] = False
            instance.state_data = state
            await s.commit()
        role, expected = "ap_clerk", 403
    resp = await _post(realdb, invoice_id, "complete", role=role)
    assert resp.status_code == expected, resp.text
    assert sent == []
    await _assert_still_replaced(mk, invoice_id)


@both
async def test_an_invoice_given_its_workflow_here_is_in_no_experiment(
    realdb, monkeypatch, sent, door
):
    """One stored without an instance joins no experiment (§891), so neither
    attempt has an assignment to audit."""
    from tests.test_workflow_experiments import _payload, _seed_definition

    status, body, decided = DOORS[door]
    mk, invoice_id = await _setup(realdb, status=status)
    definition_id, _ = await _seed_definition(mk, realdb.info("a").org_id)
    async with realdb.client(key="a", role="admin") as c:
        made = await c.post("/api/experiments", json=_payload(definition_id))
        experiment_id = made.json()["id"]
        started = await c.post(f"/api/experiments/{experiment_id}/start")
        assert started.status_code == 200, started.text
    sent.clear()
    during_ask: list[list[str]] = []

    async def during(_n):
        during_ask.append(_actions(sent))
        assert await _instance(mk, invoice_id) is None

    _provider(monkeypatch, during=during)
    _model(monkeypatch, CLEAN, during=during)
    resp = await _post(realdb, invoice_id, door, **body)
    assert resp.status_code == 200, resp.text
    assert during_ask == [[], []]
    assert _actions(sent).count(decided) == 1
    assert EXPERIMENT_ACTION not in _actions(sent)
    instance = await _instance(mk, invoice_id)
    assert instance.definition_id == definition_id
    assert instance.state_data[CREATED_LATE_KEY] is True
    async with mk() as s:
        experiment = await s.get(WorkflowExperiment, uuid.UUID(experiment_id))
        assert not experiment.assignments


async def test_whoever_else_the_restored_level_names_is_told_once(realdb, sent):
    """The approval signs one of two seats: the other approver, whom the
    replacement never named, is asked, on the level as signed."""
    mk, invoice_id = await _setup(realdb, currency="USD", rule=False)
    users = realdb.info("a").users
    old = _chain(_lvl(str(users["ap_manager"]), str(users["cfo"]), mode="all"))
    await _replaced(mk, invoice_id, old)
    resp = await _post(realdb, invoice_id, "approve")
    assert resp.status_code == 200, resp.text
    assert resp.json()["status"] == "ready_for_review"
    _assert_audited_once(sent, invoice_id, users["ap_manager"], old, "invoice.approval_step")
    async with mk() as s:
        told = await s.scalars(
            select(Notification.recipient_user_id).where(
                Notification.entity_id == invoice_id,
                Notification.event_type == EVENT_INVOICE_ASSIGNED,
            )
        )
        assert list(told) == [users["cfo"]]


@pytest.mark.parametrize("agent", ["amount_mismatch_v1", "gl_coding_v1", "missing_po_v1"])
@pytest.mark.parametrize("allowed", [True, False], ids=["approves", "refused"])
async def test_an_agent_that_approves(realdb, monkeypatch, sent, agent, allowed):
    """It asks once, then approves under the steps put back or escalates."""
    linking = agent == "missing_po_v1"
    mk, invoice_id, exc_id = await (agents._setup if linking else agents._correctable)(
        realdb, agent
    )
    users = realdb.info("a").users
    named = users["ap_manager" if allowed else "cfo"]
    old = {"approver_strategy": "specific", "approver_ids": [str(named)]}
    await _replaced(mk, invoice_id, old)
    during_ask: list[list[str]] = []

    async def during(_n):
        during_ask.append(_actions(sent))

    agents._provider(monkeypatch, during=during)
    agents._model(monkeypatch, agents.CLEAN)
    decision = await agents._run(realdb, mk, exc_id, agents._settings())
    # A correcting agent the steps name nobody for is refused before it asks.
    assert during_ask == ([[]] if allowed or linking else [])
    if allowed:
        assert decision.action_taken == "auto_resolved"
        _assert_audited_once(sent, invoice_id, users["ap_manager"], old, "invoice.approved")
        return
    assert decision.action_taken == "escalated"
    assert "invoice.approved" not in _actions(sent)
    await _assert_still_replaced(mk, invoice_id)
    if not linking:  # its own link restores, through the edit door's helper
        assert STEPS_RESTORED_ACTION not in _actions(sent)


async def test_the_local_trail_holds_what_was_handed_over(realdb, monkeypatch):
    mk, invoice_id = await _setup(realdb)
    await _replaced(mk, invoice_id, {})
    _provider(monkeypatch)
    _model(monkeypatch, CLEAN)
    resp = await _post(realdb, invoice_id, "approve", amount="640.25")
    assert resp.status_code == 200, resp.text
    async with mk() as s:
        stored = await s.scalar(
            select(func.count())
            .select_from(AuditLog)
            .where(AuditLog.entity_id == invoice_id, AuditLog.action == STEPS_RESTORED_ACTION)
        )
    assert stored == 1

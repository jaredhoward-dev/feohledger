"""No outside call while an exception agent holds a lock (decisions §982).

The ``missing_po`` and ``multi_po_split`` resolvers link an invoice to its
purchase order(s) and re-check it, and ``amount_mismatch`` and ``gl_coding``
approve with a correction, which re-checks it too (§994). That can need an
exchange rate and the LLM anomaly rule's answer; the rationale's optional
wording is a model call too.
The coordinator holds the payments', the invoice's and the exception's locks
throughout, so it ends its transaction, asks, and judges again from the top.
Real Postgres; the provider and the model are fakes that can look at, and
change, the database while they "think".
"""

from __future__ import annotations

import json
import uuid
from datetime import UTC, date, datetime
from decimal import Decimal
from unittest.mock import AsyncMock

import pytest
from sqlalchemy import delete, select, text

from app.config import settings
from app.models.agent_decision import AgentDecision
from app.models.entity import Entity
from app.models.exception import Exception as APException
from app.models.gl_account import GLAccount
from app.models.invoice import Invoice, InvoiceStatus
from app.models.organization import Organization
from app.models.procurement import GoodsReceipt, GRLineItem, POLineItem, PurchaseOrder
from app.models.vendor import Vendor
from app.models.workflow import AuditLog
from app.services import audit_dispatch, claude_client, fx_adapters, outside_answers
from app.services.exception_agents import ExceptionNotActionable, llm_rationale, run_agent
from app.services.fx_adapters import FXRate
from app.services.workflow_engine import create_workflow_instance
from tests.claude_fakes import install_fake_claude, make_message

FLAGGED = {"is_anomaly": True, "reason": "Not what they bill for.", "confidence": 0.9}
CLEAN = {"is_anomaly": False, "reason": None, "confidence": 0.9}
RATE = Decimal("1.10000000")

#: Resolver → the open purchase orders that make it the one to act.
POS = {
    "missing_po_v1": [Decimal("1000.00")],
    "multi_po_split_v1": [Decimal("600.00"), Decimal("400.00")],
}
both = pytest.mark.parametrize("agent", list(POS))


@pytest.fixture(autouse=True)
def _platform_claude(monkeypatch):
    monkeypatch.setattr(claude_client, "platform_claude_configured", lambda: True)


def _model(monkeypatch, *replies, during=None):
    """Fake Claude. ``during(n)`` is awaited inside the n-th call (1-based)."""
    fake = install_fake_claude(monkeypatch, [make_message(json_payload=r) for r in replies])
    create, seen = fake.messages.create, {"calls": 0}

    async def _create(**kwargs):
        seen["calls"] += 1
        if during is not None:
            await during(seen["calls"])
        return await create(**kwargs)

    monkeypatch.setattr(fake.messages, "create", _create, raising=False)
    return fake


def _provider(monkeypatch, *, during=None):
    """Fake FX provider; returns the list of pairs it was asked for."""
    asked: list[tuple[str, str]] = []

    class _Fx:
        async def get_rate(self, source, target):
            asked.append((source, target))
            if during is not None:
                await during(len(asked))
            return FXRate(source, target, RATE, datetime.now(UTC), "fake")

    monkeypatch.setattr(fx_adapters, "get_fx_adapter", lambda _cfg: _Fx())
    return asked


def _settings(*, rule=True):
    return {
        "reporting_currency": "USD",
        # The queue holds one open `fraud_flag` per invoice: without this the
        # round 1000.00 would take the row the model's finding is looked for in.
        "fraud_rules": {"llm_anomaly_enabled": rule, "round_amount_enabled": False},
        "exception_agents": {"autonomy_level": "balanced"},
    }


async def _setup(realdb, agent, *, currency="EUR", uploader=None):
    """An unlinked invoice (no vendor either: the agent's link sets it) with an
    open ``po_mismatch``, and one approved bill for the model to compare."""
    mk, org_id = realdb.sessionmaker("a"), realdb.info("a").org_id
    async with mk() as s:
        entity_id = (
            await s.execute(select(Entity.id).where(Entity.is_default.is_(True)).limit(1))
        ).scalar_one()
        vendor = Vendor(organization_id=org_id, name="Outside Agents Co", entity_id=entity_id)
        s.add(vendor)
        await s.flush()
        for i, total in enumerate(POS[agent]):
            s.add(
                PurchaseOrder(
                    organization_id=org_id,
                    entity_id=entity_id,
                    po_number=f"PO-OUT-{i}",
                    vendor_id=vendor.id,
                    total=total,
                    currency=currency,
                    status="open",
                )
            )

        def bill(**fields):
            return Invoice(
                organization_id=org_id,
                entity_id=entity_id,
                vendor_name="Outside Agents Co",
                currency=currency,
                **fields,
            )

        invoice = bill(
            invoice_number="OUT-1",
            amount=Decimal("1000.00"),
            invoice_date=date.today(),
            status=InvoiceStatus.ready_for_review,
            po_number="PO-DOES-NOT-EXIST",
            uploaded_by_id=uploader,
        )
        old = bill(
            invoice_number="OLD-1",
            amount=Decimal("512.34"),
            vendor_id=vendor.id,
            status=InvoiceStatus.approved,
        )
        s.add_all([old, invoice])
        await s.flush()
        await create_workflow_instance(s, invoice)
        exc = APException(
            organization_id=org_id,
            invoice_id=invoice.id,
            exception_type="po_mismatch",
            severity="error",
            description="Referenced PO not found",
            status="open",
        )
        s.add(exc)
        await s.commit()
        return mk, invoice.id, exc.id


async def _run(realdb, mk, exc_id, org_settings):
    async with mk() as s:
        result = await run_agent(
            s,
            exception=await s.get(APException, exc_id),
            actor_id=realdb.info("a").users["ap_manager"],
            org_settings=org_settings,
            actor_roles={"ap_manager"},
        )
        return result.decision


async def _change(mk, statement):
    """Another session's committed write. An agent still holding the row would
    make it wait, so the wait is bounded."""
    async with mk() as s:
        await s.execute(text("SET LOCAL lock_timeout = '5s'"))
        await statement(s)
        await s.commit()


def _amount(invoice_id, value):
    async def write(s):
        (await s.get(Invoice, invoice_id)).amount = Decimal(value)

    return write


async def _state(mk, invoice_id, exc_id):
    async with mk() as s:
        invoice = await s.get(Invoice, invoice_id)
        exc = await s.get(APException, exc_id)
        decisions = (
            (await s.execute(select(AgentDecision).where(AgentDecision.exception_id == exc_id)))
            .scalars()
            .all()
        )
        actions = (
            (
                await s.execute(
                    select(AuditLog.action).where(AuditLog.entity_id.in_([invoice_id, exc_id]))
                )
            )
            .scalars()
            .all()
        )
        return invoice, exc, decisions, sorted(actions)


async def _assert_nothing_held(mk, invoice_id, exc_id):
    """Both rows are free (NOWAIT raises if not), and no other session of this
    database is sitting in a transaction."""
    async with mk() as s:
        for model, row_id in ((Invoice, invoice_id), (APException, exc_id)):
            await s.execute(select(model.id).where(model.id == row_id).with_for_update(nowait=True))
        open_elsewhere = await s.scalar(
            text(
                "SELECT count(*) FROM pg_stat_activity WHERE datname = current_database() "
                "AND pid <> pg_backend_pid() AND state LIKE 'idle in transaction%'"
            )
        )
        await s.rollback()
    assert open_elsewhere == 0


def _assert_escalated_untouched(invoice, exc, decisions, actions):
    assert invoice.status == InvoiceStatus.ready_for_review
    assert (invoice.po_number, invoice.vendor_id) == ("PO-DOES-NOT-EXIST", None)
    assert invoice.split_po_ids in (None, [])
    assert exc.status == "escalated"
    assert [d.action_taken for d in decisions] == ["escalated"]
    assert actions.count("exception.escalated") == 1
    assert "invoice.approved" not in actions


@both
async def test_nothing_is_held_while_the_rate_and_the_model_are_asked(realdb, monkeypatch, agent):
    """Through the route, whose own copy of the exception must survive the
    rollback between the attempts."""
    mk, invoice_id, exc_id = await _setup(realdb, agent)
    async with realdb.control_sessionmaker()() as s:
        org = await s.get(Organization, realdb.info("a").org_id)
        org.settings = {**(org.settings or {}), **_settings()}
        await s.commit()
    free: list[str] = []
    sent: list[str] = []

    # What `lambda` audit mode would already have sent, out of a rollback's reach.
    from app.services import audit

    log_action = audit.log_action

    async def _log(db, **kwargs):
        sent.append(kwargs["action"])
        return await log_action(db, **kwargs)

    monkeypatch.setattr(audit, "log_action", _log)
    assert audit_dispatch.settings.audit_mode == "local"

    async def probe(name):
        await _assert_nothing_held(mk, invoice_id, exc_id)
        assert sent == []
        free.append(name)

    asked = _provider(monkeypatch, during=lambda _n: probe("rate"))
    fake = _model(monkeypatch, FLAGGED, during=lambda _n: probe("model"))

    async with realdb.client(key="a", role="ap_manager") as c:
        resp = await c.post(f"/api/exceptions/{exc_id}/agent-resolve")
    assert resp.status_code == 200, resp.text
    assert resp.json()["exception"] == {"id": str(exc_id), "status": "resolved"}
    assert resp.json()["decision"]["action_taken"] == "auto_resolved"

    # The callers swallow errors, so the probes must be seen to have passed.
    assert free == ["rate", "model"]
    assert asked == [("EUR", "USD")]
    # The model was asked about the invoice as linked: before the link it has
    # no vendor, and so no history to be shown.
    assert "512.34" in json.dumps(fake.calls[0]["messages"])

    invoice, exc, decisions, actions = await _state(mk, invoice_id, exc_id)
    assert invoice.status == InvoiceStatus.approved
    assert invoice.vendor_id is not None
    assert set(invoice.po_number.split(",")) == {f"PO-OUT-{i}" for i in range(len(POS[agent]))}
    assert invoice.reporting_amount == Decimal("1100.00")
    assert exc.status == "resolved"
    assert [d.agent_type for d in decisions] == [agent]
    assert actions.count("invoice.approved") == 1
    assert actions.count("exception.resolved") == 1
    async with mk() as s:
        [hold] = (
            (
                await s.execute(
                    select(APException).where(
                        APException.invoice_id == invoice_id,
                        APException.description_code == "llm_anomaly",
                    )
                )
            )
            .scalars()
            .all()
        )
    assert (hold.status, hold.exception_type) == ("open", "fraud_flag")


@both
async def test_nothing_to_ask_is_one_attempt(realdb, monkeypatch, agent):
    mk, invoice_id, exc_id = await _setup(realdb, agent, currency="USD")
    asked, fake = _provider(monkeypatch), _model(monkeypatch)
    decision = await _run(realdb, mk, exc_id, _settings(rule=False))
    assert decision.action_taken == "auto_resolved"
    assert (asked, fake.calls) == ([], [])


@both
async def test_an_invoice_changed_during_the_ask_is_judged_again_from_the_top(
    realdb, monkeypatch, agent
):
    """The new amount fits no purchase order, so the link of the first attempt
    must not be made on the strength of it."""
    mk, invoice_id, exc_id = await _setup(realdb, agent)
    _provider(monkeypatch, during=lambda _n: _change(mk, _amount(invoice_id, "5000.00")))
    _model(monkeypatch, CLEAN)
    decision = await _run(realdb, mk, exc_id, _settings())
    assert decision.action_taken == "escalated"
    state = await _state(mk, invoice_id, exc_id)
    _assert_escalated_untouched(*state)
    assert state[0].amount == Decimal("5000.00")


@both
async def test_a_purchase_order_closed_during_the_ask_is_not_linked(realdb, monkeypatch, agent):
    mk, invoice_id, exc_id = await _setup(realdb, agent)

    async def close(s):
        for po in (await s.execute(select(PurchaseOrder))).scalars():
            po.status = "closed"

    asked = _provider(monkeypatch, during=lambda _n: _change(mk, close))
    _model(monkeypatch, CLEAN)
    await _run(realdb, mk, exc_id, _settings())
    assert asked == [("EUR", "USD")]
    _assert_escalated_untouched(*await _state(mk, invoice_id, exc_id))


@both
async def test_a_new_amount_still_in_tolerance_is_asked_about_again(realdb, monkeypatch, agent):
    mk, invoice_id, exc_id = await _setup(realdb, agent)

    async def during(n):
        if n == 1:
            await _change(mk, _amount(invoice_id, "1001.00"))

    asked = _provider(monkeypatch)
    fake = _model(monkeypatch, FLAGGED, CLEAN, during=during)
    decision = await _run(realdb, mk, exc_id, _settings())
    assert decision.action_taken == "auto_resolved"
    assert asked == [("EUR", "USD")]  # the rate is about the pair, not the amount
    assert len(fake.calls) == 2
    invoice, _exc, decisions, _actions = await _state(mk, invoice_id, exc_id)
    assert (invoice.amount, invoice.reporting_amount) == (Decimal("1001.00"), Decimal("1101.10"))
    assert len(decisions) == 1
    async with mk() as s:  # the first answer's finding went with it
        assert not (
            await s.execute(
                select(APException.id).where(APException.description_code == "llm_anomaly")
            )
        ).all()


@both
async def test_answers_that_never_settle_escalate_and_never_approve(realdb, monkeypatch, agent):
    mk, invoice_id, exc_id = await _setup(realdb, agent)
    limit = outside_answers.OUTSIDE_ASK_ATTEMPTS
    _provider(monkeypatch)
    fake = _model(
        monkeypatch,
        *[CLEAN] * (limit + 1),
        during=lambda n: _change(mk, _amount(invoice_id, 1000 + n)),
    )
    decision = await _run(realdb, mk, exc_id, _settings())
    assert decision.action_taken == "escalated"
    assert "kept changing" in decision.rationale
    assert len(fake.calls) == limit
    state = await _state(mk, invoice_id, exc_id)
    _assert_escalated_untouched(*state)
    assert "kept changing" in state[1].resolution


@both
async def test_a_question_that_cannot_be_put_escalates(realdb, monkeypatch, agent):
    mk, invoice_id, exc_id = await _setup(realdb, agent)
    _provider(monkeypatch)
    config = AsyncMock(side_effect=RuntimeError("control plane away"))
    monkeypatch.setattr("app.services.llm_fraud_detection.resolve_anomaly_llm_config", config)
    decision = await _run(realdb, mk, exc_id, _settings())
    assert decision.action_taken == "escalated"
    assert "could not be completed" in decision.rationale
    assert config.await_count == 1
    _assert_escalated_untouched(*await _state(mk, invoice_id, exc_id))


@both
async def test_a_refused_run_asks_nothing(realdb, monkeypatch, agent):
    """The uploader's own run: refused on their segregation, before any call."""
    uploader = realdb.info("a").users["ap_manager"]
    mk, invoice_id, exc_id = await _setup(realdb, agent, uploader=uploader)
    asked, fake = _provider(monkeypatch), _model(monkeypatch)
    await _run(realdb, mk, exc_id, _settings())
    assert (asked, fake.calls) == ([], [])
    _assert_escalated_untouched(*await _state(mk, invoice_id, exc_id))


@both
async def test_a_link_that_would_not_match_cleanly_asks_nothing(realdb, monkeypatch, agent):
    """Half the goods in: the linked invoice is a partial receipt, for a person."""
    mk, invoice_id, exc_id = await _setup(realdb, agent)

    async def receive_half(s):
        po = (await s.execute(select(PurchaseOrder).limit(1))).scalar_one()
        s.add(POLineItem(po_id=po.id, description="Widget", quantity=Decimal("10")))
        receipt = GoodsReceipt(
            gr_number=f"GR-{uuid.uuid4().hex[:8]}",
            po_id=po.id,
            status="received",
            organization_id=po.organization_id,
            entity_id=po.entity_id,
        )
        s.add(receipt)
        await s.flush()
        s.add(GRLineItem(gr_id=receipt.id, description="Widget", quantity_received=Decimal("5")))

    await _change(mk, receive_half)
    asked, fake = _provider(monkeypatch), _model(monkeypatch)
    await _run(realdb, mk, exc_id, _settings())
    assert (asked, fake.calls) == ([], [])
    _assert_escalated_untouched(*await _state(mk, invoice_id, exc_id))


@pytest.mark.parametrize("gone", ["resolved", "deleted"])
async def test_a_row_settled_by_someone_else_during_the_ask_is_left_alone(
    realdb, monkeypatch, gone
):
    mk, invoice_id, exc_id = await _setup(realdb, "missing_po_v1")

    async def settle_row(s):
        if gone == "deleted":
            await s.execute(delete(APException).where(APException.id == exc_id))
        else:
            (await s.get(APException, exc_id)).status = "resolved"

    _provider(monkeypatch, during=lambda _n: _change(mk, settle_row))
    _model(monkeypatch, CLEAN)
    with pytest.raises(ExceptionNotActionable) as refused:
        await _run(realdb, mk, exc_id, _settings())
    assert refused.value.status == gone
    invoice, _exc, decisions, actions = await _state(mk, invoice_id, exc_id)
    assert invoice.status == InvoiceStatus.ready_for_review
    assert invoice.po_number == "PO-DOES-NOT-EXIST"
    assert decisions == []
    assert "invoice.approved" not in actions


@both
async def test_the_rationale_is_worded_once_with_nothing_held(realdb, monkeypatch, agent):
    """The rate makes the resolver run again; the wording is not paid for twice."""
    monkeypatch.setattr(llm_rationale.settings, "exception_agent_rationale_enabled", True)
    mk, invoice_id, exc_id = await _setup(realdb, agent)
    free: list[int] = []

    async def probe(n):
        await _assert_nothing_held(mk, invoice_id, exc_id)
        free.append(n)

    asked = _provider(monkeypatch)
    _model(monkeypatch, {"rationale": "Linked to its order."}, during=probe)
    decision = await _run(realdb, mk, exc_id, _settings(rule=False))
    assert (decision.action_taken, decision.rationale) == ("auto_resolved", "Linked to its order.")
    assert free == [1]
    assert asked == [("EUR", "USD")]


async def test_a_rationale_that_keeps_changing_falls_back_to_the_template(realdb, monkeypatch):
    """The wording decides nothing, so it never stops the run."""
    monkeypatch.setattr(llm_rationale.settings, "exception_agent_rationale_enabled", True)
    mk, invoice_id, exc_id = await _setup(realdb, "missing_po_v1", currency="USD")
    limit = outside_answers.OUTSIDE_ASK_ATTEMPTS
    fake = _model(
        monkeypatch,
        *[{"rationale": "About an older amount."}] * (limit + 1),
        during=lambda n: _change(mk, _amount(invoice_id, 1000 + n)),
    )
    decision = await _run(realdb, mk, exc_id, _settings(rule=False))
    assert decision.action_taken == "auto_resolved"
    assert decision.rationale.startswith("Linked invoice to purchase order")
    assert str(1000 + limit) in decision.rationale
    assert len(fake.calls) == limit


async def test_a_rationale_whose_settings_cannot_be_read_uses_the_template(monkeypatch):
    monkeypatch.setattr(settings, "exception_agent_rationale_enabled", True)
    monkeypatch.setattr(
        llm_rationale, "_resolve_config", AsyncMock(side_effect=RuntimeError("store away"))
    )
    with llm_rationale.rationales_asked_by_caller() as asked:
        question = llm_rationale.RationaleQuestion(uuid.uuid4(), "The template.", "{}")
        await asked.ask(question, org_settings={})
        assert asked.answers == {question: "The template."}


# ---------------------------------------------------------------------------
# The agents that approve with a correction (decisions §994): the ask is inside
# `review.approve_invoice`, which raises through the resolver's savepoint.
# ---------------------------------------------------------------------------

correcting = pytest.mark.parametrize("agent", ["amount_mismatch_v1", "gl_coding_v1"])


async def _correctable(realdb, agent, *, currency="EUR", uploader=None):
    """An invoice one correction from approval: 10.00 over its purchase order,
    or without the GL code its vendor's approved bills carry."""
    mk, org_id = realdb.sessionmaker("a"), realdb.info("a").org_id
    over_po = agent == "amount_mismatch_v1"
    async with mk() as s:
        entity_id = (
            await s.execute(select(Entity.id).where(Entity.is_default.is_(True)).limit(1))
        ).scalar_one()
        vendor = Vendor(organization_id=org_id, name="Outside Agents Co", entity_id=entity_id)
        s.add_all([vendor, GLAccount(organization_id=org_id, code="6100", name="Hosting")])
        await s.flush()

        def bill(**fields):
            return Invoice(
                organization_id=org_id,
                entity_id=entity_id,
                vendor_name="Outside Agents Co",
                vendor_id=vendor.id,
                currency=currency,
                **fields,
            )

        if over_po:
            s.add(
                PurchaseOrder(
                    organization_id=org_id,
                    entity_id=entity_id,
                    po_number="PO-OUT-0",
                    vendor_id=vendor.id,
                    total=Decimal("1000.00"),
                    currency=currency,
                    status="open",
                )
            )
        invoice = bill(
            invoice_number="OUT-1",
            amount=Decimal("1010.00"),
            invoice_date=date.today(),
            status=InvoiceStatus.ready_for_review,
            po_number="PO-OUT-0" if over_po else None,
            uploaded_by_id=uploader,
        )
        s.add_all(
            bill(
                invoice_number=f"OLD-{i}",
                amount=Decimal("512.34") + i,
                gl_account="6100",
                status=InvoiceStatus.approved,
            )
            for i in range(12)
        )
        s.add(invoice)
        await s.flush()
        await create_workflow_instance(s, invoice)
        exc = APException(
            organization_id=org_id,
            invoice_id=invoice.id,
            exception_type="po_mismatch" if over_po else "missing_data",
            severity="error",
            description="One correction away",
            status="open",
        )
        s.add(exc)
        await s.commit()
        return mk, invoice.id, exc.id


def _assert_not_corrected(invoice, exc, decisions, actions):
    assert (invoice.status, invoice.gl_account) == (InvoiceStatus.ready_for_review, None)
    assert invoice.approved_by is None
    assert exc.status == "escalated"
    assert [d.action_taken for d in decisions] == ["escalated"]
    assert "invoice.approved" not in actions


@correcting
async def test_nothing_is_held_while_a_correcting_agent_asks(realdb, monkeypatch, agent):
    mk, invoice_id, exc_id = await _correctable(realdb, agent)
    free: list[str] = []
    sent: list[str] = []
    from app.services import audit

    log_action = audit.log_action

    async def _log(db, **kwargs):
        sent.append(kwargs["action"])
        return await log_action(db, **kwargs)

    monkeypatch.setattr(audit, "log_action", _log)

    async def probe(name):
        await _assert_nothing_held(mk, invoice_id, exc_id)
        assert sent == []
        free.append(name)

    asked = _provider(monkeypatch, during=lambda _n: probe("rate"))
    fake = _model(monkeypatch, FLAGGED, during=lambda _n: probe("model"))
    decision = await _run(realdb, mk, exc_id, _settings())
    assert (decision.action_taken, decision.agent_type) == ("auto_resolved", agent)
    assert free == ["rate", "model"]
    assert asked == [("EUR", "USD")]
    assert len(fake.calls) == 1

    invoice, exc, decisions, actions = await _state(mk, invoice_id, exc_id)
    over_po = agent == "amount_mismatch_v1"
    assert invoice.status == InvoiceStatus.approved
    assert invoice.amount == Decimal("1000.00" if over_po else "1010.00")
    assert invoice.reporting_amount == Decimal("1100.00" if over_po else "1111.00")
    assert invoice.gl_account == (None if over_po else "6100")
    assert (exc.status, len(decisions)) == ("resolved", 1)
    assert actions.count("invoice.approved") == 1
    assert "llm_anomaly" in json.dumps(invoice.warnings)


@correcting
async def test_a_correction_that_no_longer_holds_after_the_ask_is_not_made(
    realdb, monkeypatch, agent
):
    """The order's total, or the coding the vendor's bills agree on, moved."""
    mk, invoice_id, exc_id = await _correctable(realdb, agent)

    async def move(s):
        if agent == "amount_mismatch_v1":
            (await s.execute(select(PurchaseOrder))).scalar_one().total = Decimal("5000.00")
        else:
            old = await s.execute(select(Invoice).where(Invoice.gl_account == "6100"))
            for i, bill in enumerate(old.scalars()):
                bill.gl_account = f"70{i:02}"

    asked = _provider(monkeypatch, during=lambda _n: _change(mk, move))
    _model(monkeypatch, CLEAN)
    decision = await _run(realdb, mk, exc_id, _settings())
    assert decision.action_taken == "escalated"
    assert asked == [("EUR", "USD")]
    state = await _state(mk, invoice_id, exc_id)
    _assert_not_corrected(*state)
    assert state[0].amount == Decimal("1010.00")


@correcting
async def test_a_correcting_agent_whose_answers_never_settle_escalates(realdb, monkeypatch, agent):
    mk, invoice_id, exc_id = await _correctable(realdb, agent)
    limit = outside_answers.OUTSIDE_ASK_ATTEMPTS
    _provider(monkeypatch)

    def reprice(n):
        async def write(s):
            # All of them: the model is shown only the latest few.
            old = await s.execute(select(Invoice).where(Invoice.invoice_number != "OUT-1"))
            for i, bill in enumerate(old.scalars()):
                bill.amount = Decimal(600 + 20 * n + i)

        return write

    fake = _model(monkeypatch, *[CLEAN] * (limit + 1), during=lambda n: _change(mk, reprice(n)))
    decision = await _run(realdb, mk, exc_id, _settings())
    assert decision.action_taken == "escalated"
    assert "kept changing" in decision.rationale
    assert len(fake.calls) == limit
    state = await _state(mk, invoice_id, exc_id)
    _assert_not_corrected(*state)
    assert state[0].amount == Decimal("1010.00")


async def test_a_correcting_run_its_uploader_triggers_asks_nothing(realdb, monkeypatch):
    uploader = realdb.info("a").users["ap_manager"]
    mk, invoice_id, exc_id = await _correctable(realdb, "amount_mismatch_v1", uploader=uploader)
    asked, fake = _provider(monkeypatch), _model(monkeypatch)
    await _run(realdb, mk, exc_id, _settings())
    assert (asked, fake.calls) == ([], [])
    _assert_not_corrected(*await _state(mk, invoice_id, exc_id))

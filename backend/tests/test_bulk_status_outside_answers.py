"""No outside call while a bulk status change holds its invoices (decisions §980).

``POST /invoices/bulk/status`` locks the whole selection in one transaction and
re-derives each moved row's warnings, which can need an exchange rate and the
LLM anomaly rule's answer. Both are asked with nothing held; a row whose checks
get no answer in time is skipped and reported, and the others still move. Real
Postgres; the provider and the model are fakes that can look at, and change,
the database while they "think".
"""

from __future__ import annotations

import asyncio
import json
import uuid
from decimal import Decimal

import pytest
from sqlalchemy import select, text

from app.api import invoices as invoices_api
from app.models.entity import Entity
from app.models.invoice import Invoice, InvoiceStatus
from app.models.organization import Organization
from app.models.payment import Payment
from app.models.vendor import Vendor
from app.models.workflow import AuditLog
from app.services import bulk_outside_answers, claude_client, outside_answers, workflow_engine
from app.services.bulk_outside_answers import BatchAnswers
from app.services.outside_answers import OutsideQuestions
from tests.test_invoice_save_outside_answers import (
    CLEAN,
    FLAGGED,
    RATES,
    _assert_nothing_held,
    _holds,
    _invoice,
    _model,
    _provider,
    _set,
)

#: The three moves that re-derive a row's warnings: from, to, the audit action.
MOVES = [
    (InvoiceStatus.failed, "new", "invoice.manual_entry_started"),
    (InvoiceStatus.rejected, "ready_for_review", "invoice.resubmitted"),
    (InvoiceStatus.new, "ready_for_review", "invoice.bulk_status_change"),
]


@pytest.fixture(autouse=True)
def _platform_claude(monkeypatch):
    monkeypatch.setattr(claude_client, "platform_claude_configured", lambda: True)


async def _setup(realdb, *rows, rule=True):
    """One invoice per ``(status, currency)`` in ``rows``, ids in lock order,
    beside one approved bill for the model to compare them with."""
    mk, info = realdb.sessionmaker("a"), realdb.info("a")
    async with realdb.control_sessionmaker()() as s:
        org = await s.get(Organization, info.org_id)
        org.settings = {
            **(org.settings or {}),
            "reporting_currency": "USD",
            "fraud_rules": {"llm_anomaly_enabled": rule},
        }
        await s.commit()
    ids = sorted(uuid.uuid4() for _ in rows)
    async with mk() as s:
        entity_id = (
            await s.execute(select(Entity.id).where(Entity.is_default.is_(True)).limit(1))
        ).scalar_one()
        vendor = Vendor(organization_id=info.org_id, name="Batch Co", entity_id=entity_id)
        s.add(vendor)
        await s.flush()
        bills = [(uuid.uuid4(), "OLD-1", InvoiceStatus.approved, "USD")]
        bills += [
            (invoice_id, f"BATCH-{n}", status, currency)
            for n, (invoice_id, (status, currency)) in enumerate(zip(ids, rows, strict=True), 1)
        ]
        s.add_all(
            Invoice(
                id=invoice_id,
                organization_id=info.org_id,
                entity_id=entity_id,
                vendor_id=vendor.id,
                vendor_name="Batch Co",
                invoice_number=number,
                amount=Decimal("512.34"),
                currency=currency,
                status=status,
            )
            for invoice_id, number, status, currency in bills
        )
        await s.commit()
    return mk, ids


async def _bulk(realdb, ids, status, *, role="ap_manager", **extra):
    async with realdb.client(key="a", role=role) as c:
        resp = await c.post(
            "/api/invoices/bulk/status",
            json={"ids": [str(i) for i in ids], "status": status, **extra},
        )
    assert resp.status_code == 200, resp.text
    return resp.json()


def _codes(body):
    return {s["id"]: s["code"] for s in body["skipped"]}


async def _actions(mk, invoice_id):
    async with mk() as s:
        rows = await s.execute(select(AuditLog.action).where(AuditLog.entity_id == invoice_id))
        return list(rows.scalars())


@pytest.mark.parametrize(("source", "target", "action"), MOVES)
async def test_no_row_is_held_while_the_batch_asks(realdb, monkeypatch, source, target, action):
    mk, ids = await _setup(realdb, (source, "EUR"), (source, "EUR"), (source, "GBP"))
    # One call at a time, so a probe never meets another probe's lock.
    monkeypatch.setattr(bulk_outside_answers, "BATCH_ASK_CONCURRENCY", 1)
    free: list[str] = []

    async def probe(name):
        for invoice_id in ids:
            await _assert_nothing_held(mk, invoice_id)
        free.append(name)

    async def while_rate(_n):
        await probe("rate")

    async def while_model(_n):
        await probe("model")

    asked = _provider(monkeypatch, during=while_rate)
    fake = _model(monkeypatch, FLAGGED, FLAGGED, FLAGGED, during=while_model)
    # In lambda mode this sends the row at once, so an attempt that is rolled
    # back must not have reached it.
    audited: list[tuple[uuid.UUID, str]] = []
    dispatch = workflow_engine.dispatch_audit

    async def _dispatch(db, **kwargs):
        audited.append((kwargs["entity_id"], kwargs["action"]))
        return await dispatch(db, **kwargs)

    monkeypatch.setattr(workflow_engine, "dispatch_audit", _dispatch)

    body = await _bulk(realdb, ids, target)
    assert (body["updated"], body["skipped"]) == (3, [])
    # Both callers swallow errors, so the probes must be seen to have passed.
    assert sorted(free) == ["model"] * 3 + ["rate"] * 2
    # A pair is read once for the batch.
    assert sorted(asked) == [("EUR", "USD"), ("GBP", "USD")]
    assert len(fake.calls) == 3
    assert [a for a in audited if a[1] == action] == [(i, action) for i in ids]
    for invoice_id, currency in zip(ids, ("EUR", "EUR", "GBP"), strict=True):
        invoice = await _invoice(mk, invoice_id)
        assert invoice.status.value == target
        assert invoice.reporting_amount == (invoice.amount * RATES[currency]).quantize(
            Decimal("0.01")
        )
        assert len(await _holds(mk, invoice_id)) == 1


async def test_a_row_that_never_settles_is_skipped_and_the_rest_move(realdb, monkeypatch):
    new = InvoiceStatus.new
    mk, ids = await _setup(realdb, (new, "USD"), (new, "USD"), (new, "USD"))
    monkeypatch.setattr(bulk_outside_answers, "BATCH_ASK_CONCURRENCY", 1)

    async def during(n):
        await _set(mk, ids[1], amount=Decimal(1000 + n))

    limit = outside_answers.OUTSIDE_ASK_ATTEMPTS
    fake = _model(monkeypatch, *[CLEAN] * 9, during=during)
    body = await _bulk(realdb, ids, "ready_for_review")
    assert body["updated"] == 2
    assert _codes(body) == {str(ids[1]): "invoice_checks_unsettled"}
    assert body["skipped"][0]["invoice_number"] == "BATCH-2"
    # The settled rows are not asked about again: three, then only the second.
    assert len(fake.calls) == 3 + (limit - 1)
    assert [(await _invoice(mk, i)).status.value for i in ids] == [
        "ready_for_review",
        "new",
        "ready_for_review",
    ]
    assert await _actions(mk, ids[1]) == []


async def test_a_changed_row_is_judged_on_the_bill_it_is_moved_with(realdb, monkeypatch):
    new = InvoiceStatus.new
    mk, ids = await _setup(realdb, (new, "EUR"), (new, "USD"))
    monkeypatch.setattr(bulk_outside_answers, "BATCH_ASK_CONCURRENCY", 1)

    async def during(n):
        if n == 1:
            await _set(mk, ids[0], currency="GBP", amount=Decimal("111.11"))

    asked = _provider(monkeypatch)
    fake = _model(monkeypatch, FLAGGED, CLEAN, CLEAN, during=during)
    body = await _bulk(realdb, ids, "ready_for_review")
    assert body["updated"] == 2
    assert asked == [("EUR", "USD"), ("GBP", "USD")]
    assert "111.11" in json.dumps(fake.calls[2]["messages"])
    invoice = await _invoice(mk, ids[0])
    assert invoice.reporting_amount == Decimal("144.44")
    assert await _holds(mk, ids[0]) == []  # the finding about the euro bill went with it


async def test_a_row_someone_else_moved_is_not_moved_a_different_way(realdb, monkeypatch):
    """The caller resubmitted a rejected bill; it must not be submitted afresh
    from the draft another person took it to meanwhile."""
    rejected = InvoiceStatus.rejected
    mk, ids = await _setup(realdb, (rejected, "EUR"), (rejected, "EUR"), rule=False)

    async def during(_n):
        await _set(mk, ids[0], status=InvoiceStatus.new)

    _provider(monkeypatch, during=during)
    body = await _bulk(realdb, ids, "ready_for_review")
    assert body["updated"] == 1
    assert _codes(body) == {str(ids[0]): "invoice_checks_unsettled"}
    assert (await _invoice(mk, ids[0])).status is InvoiceStatus.new
    assert await _actions(mk, ids[0]) == []


async def test_a_payment_made_during_the_ask_still_blocks_the_close(realdb, monkeypatch):
    """The whole-batch claim read is made again under the lock that decides."""
    approved = InvoiceStatus.approved
    mk, ids = await _setup(realdb, (approved, "EUR"), (approved, "EUR"), rule=False)

    async def during(_n):
        async with mk() as s:
            # A batch still holding the row would wait here for good.
            await s.execute(text("SET LOCAL lock_timeout = '5s'"))
            invoice = await s.get(Invoice, ids[0])
            s.add(
                Payment(
                    invoice_id=invoice.id,
                    entity_id=invoice.entity_id,
                    amount=invoice.amount,
                    method="ach",
                    status="pending",
                )
            )
            await s.commit()

    asked = _provider(monkeypatch, during=during)
    body = await _bulk(realdb, ids, "done")
    assert asked == [("EUR", "USD")]
    assert body["updated"] == 1
    assert _codes(body) == {str(ids[0]): "payment_blocks_completion"}
    assert (await _invoice(mk, ids[0])).status is approved


@pytest.mark.parametrize(
    ("role", "source", "target", "code"),
    [
        ("ap_clerk", InvoiceStatus.ready_for_review, "new", "invoice_entry_window_closed"),
        ("ap_manager", InvoiceStatus.paid, "new", "invoice_status_immutable"),
        ("ap_manager", InvoiceStatus.pending, "new", "invoice_still_extracting"),
        ("ap_manager", InvoiceStatus.ready_for_review, "done", "invoice_not_completable"),
        # The engine's own refusal, made when the row is moved.
        ("ap_manager", InvoiceStatus.ready_for_review, "pending", "invoice_transition_invalid"),
    ],
)
async def test_a_refused_row_asks_nothing(realdb, monkeypatch, role, source, target, code):
    _mk, ids = await _setup(realdb, (source, "EUR"))
    asked, fake = _provider(monkeypatch), _model(monkeypatch, CLEAN)
    body = await _bulk(realdb, ids, target, role=role)
    assert _codes(body) == {str(ids[0]): code}
    assert (asked, fake.calls) == ([], [])


async def test_a_row_that_fails_outright_costs_only_itself(realdb, monkeypatch):
    new = InvoiceStatus.new
    mk, ids = await _setup(realdb, (new, "USD"), (new, "USD"), (new, "USD"), rule=False)
    refresh = invoices_api.refresh_warnings

    async def _refresh(db, invoice, **kwargs):
        if invoice.id == ids[1]:
            raise RuntimeError("unexpected")
        return await refresh(db, invoice, **kwargs)

    monkeypatch.setattr(invoices_api, "refresh_warnings", _refresh)
    body = await _bulk(realdb, ids, "ready_for_review")
    assert body["updated"] == 2
    [skip] = body["skipped"]
    assert (skip["id"], skip["code"]) == (str(ids[1]), "invoice_bulk_refused")
    assert skip["invoice_number"] == "BATCH-2"
    assert skip["params"] == {"status": "ready_for_review"}
    # The transition it had made is gone with its audit row; the others stand.
    assert [(await _invoice(mk, i)).status.value for i in ids] == [
        "ready_for_review",
        "new",
        "ready_for_review",
    ]
    assert await _actions(mk, ids[1]) == []
    assert "invoice.bulk_status_change" in await _actions(mk, ids[2])


async def test_a_row_out_of_time_is_skipped_and_an_answered_one_moves(realdb, monkeypatch):
    new = InvoiceStatus.new
    mk, ids = await _setup(realdb, (new, "USD"), (new, "USD"))
    monkeypatch.setattr(bulk_outside_answers, "BATCH_ASK_CONCURRENCY", 1)
    monkeypatch.setattr(bulk_outside_answers, "BATCH_ASK_SECONDS", 1.0)

    async def during(n):
        if n == 2:
            await asyncio.Event().wait()  # never answers; the time bound ends it

    fake = _model(monkeypatch, CLEAN, CLEAN, during=during)
    body = await _bulk(realdb, ids, "ready_for_review")
    assert body["updated"] == 1
    assert _codes(body) == {str(ids[1]): "invoice_checks_unsettled"}
    assert len(fake.calls) == 1  # no second round once the time is spent
    assert (await _invoice(mk, ids[1])).status is new


async def test_the_calls_in_flight_are_bounded_and_one_failure_is_its_own(monkeypatch):
    running = peak = 0
    full = asyncio.Event()
    rows = [uuid.uuid4() for _ in range(bulk_outside_answers.BATCH_ASK_CONCURRENCY + 3)]

    async def _ask(questions, *, org_settings, known):
        nonlocal running, peak
        running += 1
        peak = max(peak, running)
        if running == bulk_outside_answers.BATCH_ASK_CONCURRENCY:
            full.set()
        await full.wait()
        running -= 1
        if questions.anomaly_facts == rows[0]:
            raise RuntimeError("one row's own failure")
        return outside_answers.OutsideAnswers(anomaly=questions.anomaly_facts)

    monkeypatch.setattr(bulk_outside_answers, "ask_outside", _ask)
    answers = BatchAnswers({})
    org_id = uuid.uuid4()
    await answers.ask({i: OutsideQuestions(org_id, anomaly_facts=i) for i in rows})
    assert peak == bulk_outside_answers.BATCH_ASK_CONCURRENCY
    assert set(answers._known) == set(rows[1:])


async def test_a_bulk_approval_asks_nothing(realdb, monkeypatch):
    """Approving re-derives no warnings, so nothing is asked and the version the
    approver saw is judged once, under the only lock taken."""
    review = InvoiceStatus.ready_for_review
    mk, ids = await _setup(realdb, (review, "EUR"), (review, "EUR"))
    asked, fake = _provider(monkeypatch), _model(monkeypatch, CLEAN)
    seen = {str(i): (await _invoice(mk, i)).updated_at.isoformat() for i in ids}
    await _set(mk, ids[1], description="Edited since")
    body = await _bulk(realdb, ids, "approved", expected_updated_at=seen)
    assert body["updated"] == 1
    assert _codes(body) == {str(ids[1]): "invoice_stale_approval"}
    assert (asked, fake.calls) == ([], [])

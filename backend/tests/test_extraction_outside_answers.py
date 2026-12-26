"""No outside call while a read holds the invoice, and no read paid for twice
(decisions §981).

``run_extraction`` can need an exchange rate and the LLM anomaly rule's answer
once the figures are on the invoice. Both are asked with the row unlocked and no
tenant transaction open; the read's result is held in memory and applied again.
A worker has nobody to refuse, so answers that never settle land the invoice
with a person, the check visibly not done. Real Postgres throughout; the
document reader, the rate provider and the model are fakes that can look at, and
change, the database while they "think".
"""

from __future__ import annotations

import uuid
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from sqlalchemy import func, inspect, select

from app.api.enrichment import _dispute_input
from app.models.entity import Entity
from app.models.exception import Exception as APException
from app.models.invoice import Invoice, InvoiceExtractionResult, InvoiceLineItem, InvoiceStatus
from app.models.usage import ExtractionUsage
from app.models.vendor import Vendor
from app.models.workflow import AuditLog, WorkflowInstance
from app.services import claude_client, exception_service, outside_answers
from app.services.duplicate_detection import DuplicateMatch
from app.services.extraction import run_extraction
from app.services.extraction_adapters.base import (
    ExtractedField,
    ExtractedLineItem,
    ExtractionResult,
)
from app.services.invoice_warnings import (
    ANOMALY_CHECK_UNFINISHED,
    AnomalyAnswer,
    anomaly_facts,
    refresh_warnings,
)
from app.services.llm_fraud_detection import AnomalyResult
from app.services.outside_answers import OutsideAnswers
from app.services.vendor_risk_scoring import _open_fraud_flag_count
from tests.test_invoice_save_outside_answers import (
    CLEAN,
    FLAGGED,
    RATES,
    _assert_nothing_held,
    _invoice,
    _model,
    _provider,
    _set,
)

# Structuring off: the vendor's earlier bill would join the capped amount.
ORG = {
    "reporting_currency": "USD",
    "fraud_rules": {"llm_anomaly_enabled": True, "structuring_enabled": False},
}
VENDOR = "Outside Co"
AMOUNT = Decimal("512.34")


@pytest.fixture(autouse=True)
def _outside(monkeypatch):
    monkeypatch.setattr(claude_client, "platform_claude_configured", lambda: True)
    monkeypatch.setattr(
        "app.services.storage._get_object",
        AsyncMock(return_value=(b"%PDF-1.4 scanned, no text layer", "application/pdf")),
    )


class _Reader:
    """The paid read. ``docked`` makes its totals disagree, so self-correction
    lowers its confidences."""

    provider_name = "mock"

    def __init__(self, *, docked=False):
        self.calls = 0
        self.docked = docked

    async def extract(self, **_kwargs):
        self.calls += 1

        def f(value):
            return ExtractedField(value, 0.95)

        return ExtractionResult(
            success=True,
            overall_confidence=0.95,
            vendor_name=f(VENDOR),
            invoice_number=f("READ-1"),
            amount=f(str(AMOUNT)),
            currency=f("EUR"),
            subtotal=f("400.00" if self.docked else str(AMOUNT)),
            tax_amount=f("0"),
            line_items=[
                ExtractedLineItem(
                    line_number=1,
                    description=f("Hosting"),
                    quantity=f("1"),
                    unit_price=f(str(AMOUNT)),
                    total=f(str(AMOUNT)),
                )
            ],
            provider="mock",
        )


def _old_bill(info, entity_id, vendor_id):
    return Invoice(
        organization_id=info.org_id,
        entity_id=entity_id,
        vendor_id=vendor_id,
        vendor_name=VENDOR,
        invoice_number=f"OLD-{uuid.uuid4().hex[:8]}",
        amount=Decimal("480.00"),
        currency="EUR",
        status=InvoiceStatus.approved,
    )


async def _setup(realdb, *, status=InvoiceStatus.pending, cap="600.00"):
    """An unread upload from no employee, whose policy approves any read up to
    ``cap`` US dollars, and a vendor with one approved bill."""
    mk, info = realdb.sessionmaker("a"), realdb.info("a")
    async with realdb.client(key="a", role="admin") as c:
        created = await c.post(
            "/api/invoices",
            json={
                "invoice_number": "UPLOADED",
                "vendor": VENDOR,
                "amount": "1.00",
                "currency": "USD",
            },
        )
        assert created.status_code == 201, created.text
        invoice_id = uuid.UUID(created.json()["id"])
    async with mk() as s:
        invoice = await s.get(Invoice, invoice_id)
        entity_id = (await s.execute(select(Entity.id).where(Entity.is_default))).scalar_one()
        vendor = await s.scalar(select(Vendor).where(Vendor.name == VENDOR))
        if vendor is None:
            vendor = Vendor(organization_id=info.org_id, name=VENDOR, entity_id=entity_id)
            s.add(vendor)
            await s.flush()
        vendor.status = "active"
        s.add(_old_bill(info, entity_id, vendor.id))
        invoice.vendor_id = vendor.id
        invoice.uploaded_by_id = None
        invoice.file_key = "invoices/test.pdf"
        invoice.status = status
        instance = await s.scalar(
            select(WorkflowInstance).where(WorkflowInstance.invoice_id == invoice_id)
        )
        instance.steps_config_snapshot = {
            "steps": [
                {
                    "number": 1,
                    "type": "extraction",
                    "enabled": True,
                    "config": {"auto_approve_enabled": True, "auto_approve_threshold": 0.0},
                },
                {
                    "number": 2,
                    "type": "approval",
                    "enabled": True,
                    "config": {"required": True, "max_invoice_amount": cap},
                },
                {"number": 3, "type": "erp_export", "enabled": False, "config": {}},
            ]
        }
        await s.commit()
    return mk, invoice_id


async def _read(monkeypatch, mk, invoice_id, reader, *, seen=None):
    monkeypatch.setattr(
        "app.services.extraction_adapters.get_extraction_adapter", lambda _config: reader
    )
    async with mk() as s:
        invoice = await s.get(Invoice, invoice_id)
        if seen is not None:
            seen["invoice"] = invoice
        await run_extraction(s, invoice, org_settings=ORG)


async def _stored(mk, model, invoice_id):
    async with mk() as s:
        return await s.scalar(
            select(func.count()).select_from(model).where(model.invoice_id == invoice_id)
        )


async def _holds(mk, invoice_id):
    """Every fraud hold on the bill, whatever its finding and status."""
    async with mk() as s:
        rows = await s.execute(
            select(APException).where(
                APException.invoice_id == invoice_id,
                APException.exception_type == "fraud_flag",
            )
        )
        return list(rows.scalars())


async def _landed(mk, invoice_id):
    """The one audit row that says how the read ended."""
    async with mk() as s:
        rows = await s.execute(
            select(AuditLog).where(
                AuditLog.entity_id == invoice_id,
                AuditLog.action.in_(["invoice.auto_approved", "invoice.extraction_completed"]),
            )
        )
        return rows.scalars().one()


async def _assert_read_kept_once(mk, invoice_id, reader):
    assert reader.calls == 1
    assert await _stored(mk, ExtractionUsage, invoice_id) == 1
    assert await _stored(mk, InvoiceExtractionResult, invoice_id) == 1
    assert await _stored(mk, InvoiceLineItem, invoice_id) == 1


@pytest.mark.parametrize(
    ("cap", "status"), [("600.00", "approved"), ("550.00", "ready_for_review")]
)
async def test_nothing_is_held_while_the_answers_are_awaited(realdb, monkeypatch, cap, status):
    """512.34 EUR is 563.57 USD: the cap only decides right on the rate that was
    awaited."""
    mk, invoice_id = await _setup(realdb, cap=cap)
    free: list[str] = []
    seen: dict = {}

    async def probe(name):
        await _assert_nothing_held(mk, invoice_id)
        # The lease keeper takes a missing status for a read that has decided.
        assert inspect(seen["invoice"]).dict.get("status") == InvoiceStatus.pending
        free.append(name)

    async def while_rate(_n):
        await probe("rate")

    async def while_model(_n):
        await probe("model")

    asked = _provider(monkeypatch, during=while_rate)
    fake = _model(monkeypatch, CLEAN, during=while_model)
    reader = _Reader()
    await _read(monkeypatch, mk, invoice_id, reader, seen=seen)

    # Both callers swallow errors, so the probes must be seen to have passed.
    assert free == ["rate", "model"]
    assert asked == [("EUR", "USD")]
    assert len(fake.calls) == 1
    await _assert_read_kept_once(mk, invoice_id, reader)
    invoice = await _invoice(mk, invoice_id)
    assert (invoice.amount, invoice.currency) == (AMOUNT, "EUR")
    assert invoice.reporting_amount == (AMOUNT * RATES["EUR"]).quantize(Decimal("0.01"))
    assert invoice.status.value == status
    assert (await _landed(mk, invoice_id)).details["auto_approve_suppressed"] is None


async def test_the_finding_awaited_is_raised_and_the_read_is_docked_once(realdb, monkeypatch):
    mk, invoice_id = await _setup(realdb)
    _provider(monkeypatch)
    _model(monkeypatch, FLAGGED)
    # Raising it audits at once, so a pass that is rolled back must not have.
    monkeypatch.setattr(
        "app.services.duplicate_detection.find_semantic_duplicates",
        AsyncMock(return_value=[DuplicateMatch(uuid.uuid4(), 0.99, VENDOR, "OLD", "1.00")]),
    )
    raised: list[str] = []
    create = exception_service.create_exception

    async def _create(db, **kwargs):
        raised.append(kwargs["description_code"])
        return await create(db, **kwargs)

    monkeypatch.setattr(exception_service, "create_exception", _create)

    reader = _Reader(docked=True)
    await _read(monkeypatch, mk, invoice_id, reader)

    await _assert_read_kept_once(mk, invoice_id, reader)
    assert len([code for code in raised if "duplicate" in code]) == 1
    [hold] = await _holds(mk, invoice_id)
    assert (hold.status, hold.exception_type) == ("open", "fraud_flag")
    async with mk() as s:
        stored = await s.scalar(
            select(InvoiceExtractionResult).where(InvoiceExtractionResult.invoice_id == invoice_id)
        )
    penalties = stored.priors_metadata["self_correction"]["penalties"]
    # A second pass over a field already docked would show here, and lower the
    # confidence auto-approve is judged on.
    from app.services.extraction_self_correction import CONFIDENCE_PENALTY

    assert stored.priors_metadata["self_correction"]["violations"]
    assert penalties["amount"] == -CONFIDENCE_PENALTY
    invoice = await _invoice(mk, invoice_id)
    codes = [w["code"] for w in invoice.warnings if w["type"].startswith("self_correction")]
    assert len(codes) == len(set(codes))


async def test_a_check_that_never_settles_lands_the_read_with_a_person(realdb, monkeypatch):
    mk, invoice_id = await _setup(realdb)
    info = realdb.info("a")

    async def another_approval(_n):
        async with mk() as s:
            invoice = await s.get(Invoice, invoice_id)
            s.add(_old_bill(info, invoice.entity_id, invoice.vendor_id))
            await s.commit()

    asked = _provider(monkeypatch)
    limit = outside_answers.OUTSIDE_ASK_ATTEMPTS
    fake = _model(monkeypatch, *[CLEAN] * (limit + 1), during=another_approval)
    reader = _Reader()
    await _read(monkeypatch, mk, invoice_id, reader)

    assert len(fake.calls) == limit
    assert asked == [("EUR", "USD")]
    await _assert_read_kept_once(mk, invoice_id, reader)
    invoice = await _invoice(mk, invoice_id)
    assert invoice.status == InvoiceStatus.ready_for_review
    assert invoice.approved_by is None
    # The answer that did settle is used.
    assert invoice.reporting_fx_rate == RATES["EUR"]
    [hold] = await _holds(mk, invoice_id)
    assert (hold.status, hold.exception_type) == ("open", "fraud_flag")
    assert hold.description_code == ANOMALY_CHECK_UNFINISHED
    landed = await _landed(mk, invoice_id)
    assert landed.details["auto_approve_suppressed"] == "outside_checks_unsettled"
    assert landed.details["outside_checks_unsettled"] is True


@pytest.mark.parametrize("other", ["round_amount", "llm_anomaly"])
async def test_clearing_another_flag_does_not_release_an_unfinished_check(realdb, other):
    """One row per type would let a verdict on another ``fraud_flag``, open
    beside this one or cleared before it, stand in for the check."""
    mk, invoice_id = await _setup(realdb, status=InvoiceStatus.ready_for_review)
    amount = Decimal("5000.00") if other == "round_amount" else AMOUNT

    async def refresh(answer, **kw):
        async with mk() as s:
            invoice = await s.get(Invoice, invoice_id)
            invoice.amount = amount
            if answer is not None:
                vendor = await s.get(Vendor, invoice.vendor_id)
                facts = await anomaly_facts(s, invoice, vendor)
                kw["ahead"] = OutsideAnswers(anomaly=AnomalyAnswer(facts, *answer), settled=True)
            await refresh_warnings(s, invoice, org_settings=ORG, **kw)
            await s.commit()

    async def clear(code):
        [row] = [h for h in await _holds(mk, invoice_id) if h.description_code == code]
        async with realdb.client(key="a", role="admin") as c:
            resp = await c.post(
                f"/api/exceptions/{row.id}/resolve",
                json={"action": "dismiss", "resolution": "Expected"},
            )
        assert resp.status_code == 200, resp.text

    async def still_open():
        return [h.description_code for h in await _holds(mk, invoice_id) if h.status == "open"]

    unfinished = (None, True)
    if other == "llm_anomaly":
        await refresh((AnomalyResult(is_anomaly=True, reason="Odd."),))
        await clear("llm_anomaly")
        await refresh(unfinished)
    else:
        await refresh(unfinished)
        assert set(await still_open()) == {"round_amount", ANOMALY_CHECK_UNFINISHED}
        await clear("round_amount")
    assert await still_open() == [ANOMALY_CHECK_UNFINISHED]
    # A receipt's re-match carries it: the same one row, the same warning.
    await refresh(None, keep_outside_answers=True)
    assert await still_open() == [ANOMALY_CHECK_UNFINISHED]
    codes = [w["code"] for w in (await _invoice(mk, invoice_id)).warnings]
    assert codes.count(ANOMALY_CHECK_UNFINISHED) == 1
    # A person's verdict on it holds, as on any finding.
    await clear(ANOMALY_CHECK_UNFINISHED)
    await refresh(None, keep_outside_answers=True)
    assert await still_open() == []


async def test_a_check_that_cannot_be_asked_does_not_fail_the_read(realdb, monkeypatch):
    mk, invoice_id = await _setup(realdb)
    _provider(monkeypatch)
    config = AsyncMock(side_effect=RuntimeError("control plane away"))
    monkeypatch.setattr("app.services.llm_fraud_detection.resolve_anomaly_llm_config", config)
    reader = _Reader()
    await _read(monkeypatch, mk, invoice_id, reader)

    assert config.await_count == 1
    await _assert_read_kept_once(mk, invoice_id, reader)
    assert (await _invoice(mk, invoice_id)).status == InvoiceStatus.ready_for_review
    [hold] = await _holds(mk, invoice_id)
    assert (hold.status, hold.description_code) == ("open", ANOMALY_CHECK_UNFINISHED)
    # The rate was read before the question that failed, and is kept.
    invoice = await _invoice(mk, invoice_id)
    assert invoice.reporting_fx_rate == RATES["EUR"]
    # Our failure is not the vendor's.
    async with mk() as s:
        assert await _open_fraud_flag_count(s, invoice.vendor_id) == 0
        counted = await _dispute_input(s, vendor_id=invoice.vendor_id, entity_id=None)
    assert counted["exception_invoices"] == 0


@pytest.mark.parametrize(
    ("before", "after"),
    [
        (InvoiceStatus.pending, InvoiceStatus.failed),
        # A direct call on a triaged invoice, approved while the answer was awaited.
        (InvoiceStatus.ready_for_review, InvoiceStatus.approved),
    ],
)
async def test_an_invoice_moved_meanwhile_is_left_alone(realdb, monkeypatch, before, after):
    mk, invoice_id = await _setup(realdb, status=before)

    async def during(_n):
        await _set(mk, invoice_id, status=after, amount=Decimal("77.00"), vendor_name="Keyed Co")

    _provider(monkeypatch, during=during)
    _model(monkeypatch, CLEAN)
    reader = _Reader()
    await _read(monkeypatch, mk, invoice_id, reader)

    invoice = await _invoice(mk, invoice_id)
    assert (invoice.status, invoice.amount) == (after, Decimal("77.00"))
    assert (invoice.vendor_name, invoice.invoice_number) == ("Keyed Co", "UPLOADED")
    assert await _stored(mk, InvoiceExtractionResult, invoice_id) == 0
    assert await _stored(mk, InvoiceLineItem, invoice_id) == 0
    async with mk() as s:
        failures = await s.scalar(
            select(func.count())
            .select_from(APException)
            .where(
                APException.invoice_id == invoice_id,
                APException.exception_type == "extraction_failed",
            )
        )
    assert failures == 0
    # The provider was paid, so the meter row is kept.
    assert reader.calls == 1
    assert await _stored(mk, ExtractionUsage, invoice_id) == 1


@pytest.mark.parametrize("moved", [False, True])
async def test_a_paused_read_asks_with_nothing_held(realdb, monkeypatch, moved):
    mk, invoice_id = await _setup(realdb)
    await _set(mk, invoice_id, currency="EUR", amount=AMOUNT)
    free: list[int] = []

    async def during(n):
        await _assert_nothing_held(mk, invoice_id)
        free.append(n)
        if moved:
            await _set(mk, invoice_id, status=InvoiceStatus.failed)

    asked = _provider(monkeypatch, during=during)
    _model(monkeypatch, CLEAN)
    paused = SimpleNamespace(
        allowed=False,
        reason="allowance_reached",
        used=100,
        allowance=SimpleNamespace(included=100),
    )
    monkeypatch.setattr(
        "app.services.billing.ai_invoice_meter.check_ai_read", AsyncMock(return_value=paused)
    )
    reader = _Reader()
    await _read(monkeypatch, mk, invoice_id, reader)

    assert (reader.calls, free, asked) == (0, [1], [("EUR", "USD")])
    invoice = await _invoice(mk, invoice_id)
    notices = [w for w in invoice.warnings or [] if w["type"] == "ai_reading_paused"]
    if moved:
        assert (invoice.status, notices) == (InvoiceStatus.failed, [])
        return
    assert invoice.status == InvoiceStatus.new
    assert len(notices) == 1
    assert invoice.reporting_fx_rate == RATES["EUR"]

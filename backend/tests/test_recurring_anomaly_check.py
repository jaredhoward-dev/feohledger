"""The LLM anomaly rule on a generated invoice (decisions §886).

The model is asked BEFORE the template's row is locked, and its answer is used
only if every fact it was shown is unchanged once the lock is held. Real
Postgres throughout; the model is a fake that can look at, and change, the
database while it "thinks".
"""

from __future__ import annotations

import asyncio
import json
import uuid
from datetime import UTC, date, datetime
from decimal import Decimal

import pytest
from sqlalchemy import func, select, text

from app.models.entity import Entity
from app.models.exception import Exception as APException
from app.models.invoice import Invoice, InvoiceStatus
from app.models.organization import Organization
from app.models.recurring_invoice import (
    CADENCE_MONTHLY,
    CADENCE_QUARTERLY,
    STATUS_ACTIVE,
    STATUS_PAUSED,
    RecurringInvoiceTemplate,
)
from app.models.vendor import Vendor
from app.services import (
    claude_client,
    exception_lifecycle,
    fx_adapters,
    invoice_warnings,
    outside_answers,
)
from app.services import recurring_invoices as svc
from app.services.fx_adapters import FXRate
from app.services.outside_answers import OUTSIDE_ASK_ATTEMPTS
from app.services.payment_gates import (
    ERP_EXPORT_BLOCKING_EXCEPTION_TYPES,
    PAYMENT_BLOCKING_EXCEPTION_TYPES,
)
from app.utils.dates import utc_today
from tests.claude_fakes import api_status_error, install_fake_claude, make_message

ON = {"fraud_rules": {"llm_anomaly_enabled": True}}
SWEEP_DAY = date(2026, 3, 1)
FLAGGED = {"is_anomaly": True, "reason": "Not what they bill for.", "confidence": 0.9}
CLEAN = {"is_anomaly": False, "reason": None, "confidence": 0.9}


@pytest.fixture(autouse=True)
def _platform_claude(monkeypatch):
    monkeypatch.setattr(claude_client, "platform_claude_configured", lambda: True)


def _model(monkeypatch, *replies, during=None):
    """Fake Claude. ``during(n)`` is awaited inside the n-th call (1-based)."""
    fake = install_fake_claude(monkeypatch, [_reply(r) for r in replies])
    create = fake.messages.create
    seen = {"calls": 0}

    async def _create(**kwargs):
        seen["calls"] += 1
        if during is not None:
            await during(seen["calls"])
        return await create(**kwargs)

    monkeypatch.setattr(fake.messages, "create", _create, raising=False)
    return fake


def _reply(r):
    return make_message(json_payload=r) if isinstance(r, dict) else r


async def _setup(mk, org_id, *, start=SWEEP_DAY, approved=1, status=STATUS_ACTIVE):
    """A vendor with approved history and a due template billing from it."""
    async with mk() as s:
        entity_id = (
            await s.execute(select(Entity.id).where(Entity.is_default.is_(True)).limit(1))
        ).scalar_one()
        vendor = Vendor(organization_id=org_id, name="Anomaly Co", entity_id=entity_id)
        s.add(vendor)
        await s.flush()
        for n in range(approved):
            s.add(_approved(org_id, entity_id, vendor.id, f"OLD-{n}"))
        template = RecurringInvoiceTemplate(
            organization_id=org_id,
            entity_id=entity_id,
            name="Anomaly rent",
            vendor_id=vendor.id,
            vendor_name=vendor.name,
            amount=Decimal("512.34"),
            currency="USD",
            cadence=CADENCE_MONTHLY,
            day_of_period=1,
            start_date=start,
            status=status,
            next_run_on=start,
        )
        s.add(template)
        await s.commit()
        return template.id, vendor.id, entity_id


def _approved(org_id, entity_id, vendor_id, number):
    return Invoice(
        organization_id=org_id,
        entity_id=entity_id,
        vendor_id=vendor_id,
        vendor_name="Anomaly Co",
        invoice_number=number,
        amount=Decimal("512.34"),
        currency="USD",
        status=InvoiceStatus.approved,
    )


async def _invoices(mk, template_id):
    async with mk() as s:
        rows = await s.execute(
            select(Invoice)
            .where(Invoice.recurring_template_id == template_id)
            .order_by(Invoice.recurring_period_key)
        )
        return list(rows.scalars())


async def _holds(mk, invoice_id):
    async with mk() as s:
        rows = await s.execute(
            select(APException).where(
                APException.invoice_id == invoice_id,
                APException.description_code == "llm_anomaly",
            )
        )
        return list(rows.scalars())


async def _set_amount(mk, template_id, amount):
    async with mk() as s:
        template = await s.get(RecurringInvoiceTemplate, template_id)
        template.amount = Decimal(amount)
        await s.commit()


async def _assert_nothing_held(mk, template_id):
    """Every row free (NOWAIT raises if not), and no other session of this
    database sitting in a transaction that has read or written."""
    async with mk() as s:
        await s.execute(
            select(RecurringInvoiceTemplate.id)
            .where(RecurringInvoiceTemplate.id == template_id)
            .with_for_update(nowait=True)
        )
        open_elsewhere = (
            await s.execute(
                text(
                    "SELECT count(*) FROM pg_stat_activity WHERE datname = current_database() "
                    "AND pid <> pg_backend_pid() AND state LIKE 'idle in transaction%'"
                )
            )
        ).scalar_one()
        await s.rollback()
    assert open_elsewhere == 0


async def _turn_on(realdb):
    async with realdb.control_sessionmaker()() as s:
        org = await s.get(Organization, realdb.info("a").org_id)
        org.settings = {**(org.settings or {}), **ON}
        await s.commit()


def _month_start():
    return utc_today().replace(day=1)


def _asked_about(fake, n=0):
    return json.dumps(fake.calls[n]["messages"])


# --- no lock, no transaction while the model answers ----------------------- #


async def test_sweep_holds_nothing_while_the_model_answers_and_the_finding_lands(
    realdb, monkeypatch
):
    mk, info = realdb.sessionmaker("a"), realdb.info("a")
    tid, _, _ = await _setup(mk, info.org_id)
    probed = []

    async def during(_n):
        await _assert_nothing_held(mk, tid)
        probed.append(True)

    fake = _model(monkeypatch, FLAGGED, during=during)
    outcome = await svc._sweep_tenant(info.db_name, SWEEP_DAY, org_settings=ON)

    # detect_anomaly swallows errors, so the probe must be seen to have passed.
    assert probed == [True]
    assert (outcome.generated, outcome.template_failures) == (1, 0)
    [invoice] = await _invoices(mk, tid)
    assert "llm_anomaly" in {w.get("code") for w in invoice.warnings}
    # Written with the invoice, and of a type that stops a push and a payment.
    [hold] = await _holds(mk, invoice.id)
    assert hold.status == "open"
    assert hold.exception_type in ERP_EXPORT_BLOCKING_EXCEPTION_TYPES
    assert hold.exception_type in PAYMENT_BLOCKING_EXCEPTION_TYPES
    assert len(fake.calls) == 1

    # The next tick has nothing due: no second question, invoice or finding.
    await svc._sweep_tenant(info.db_name, SWEEP_DAY, org_settings=ON)
    assert len(fake.calls) == 1
    assert len(await _invoices(mk, tid)) == 1
    assert len(await _holds(mk, invoice.id)) == 1


async def test_generate_now_holds_nothing_while_the_model_answers(realdb, monkeypatch):
    mk, info = realdb.sessionmaker("a"), realdb.info("a")
    tid, _, _ = await _setup(mk, info.org_id, start=_month_start())
    await _turn_on(realdb)
    probed = []

    async def during(_n):
        await _assert_nothing_held(mk, tid)
        probed.append(True)

    fake = _model(monkeypatch, FLAGGED, during=during)
    async with realdb.client(key="a", role="ap_manager") as c:
        first = await c.post(f"/api/recurring/{tid}/generate-now")
        again = await c.post(f"/api/recurring/{tid}/generate-now")
    assert probed == [True]
    assert first.status_code == 201, first.text
    assert again.status_code == 200, again.text  # already raised: not asked again
    assert len(fake.calls) == 1
    [invoice] = await _invoices(mk, tid)
    assert len(await _holds(mk, invoice.id)) == 1


async def test_a_back_filling_resume_holds_nothing_while_the_model_answers(realdb, monkeypatch):
    mk, info = realdb.sessionmaker("a"), realdb.info("a")
    tid, _, _ = await _setup(mk, info.org_id, start=_month_start(), status=STATUS_PAUSED)
    await _turn_on(realdb)
    async with mk() as s:
        template = await s.get(RecurringInvoiceTemplate, tid)
        svc.record_generation_skip(
            template,
            period_key=svc.period_key_for(CADENCE_MONTHLY, _month_start()),
            reason=svc.SKIP_GENERATION_FAILED,
            at=datetime.now(UTC),
        )
        await s.commit()
    probed = []

    async def during(_n):
        await _assert_nothing_held(mk, tid)
        probed.append(True)

    _model(monkeypatch, FLAGGED, during=during)
    async with realdb.client(key="a", role="ap_manager") as c:
        resp = await c.post(f"/api/recurring/{tid}/resume", json={"backfill_failed_period": True})
    assert resp.status_code == 200, resp.text
    assert resp.json()["status"] == STATUS_ACTIVE
    assert probed == [True]
    [invoice] = await _invoices(mk, tid)
    assert len(await _holds(mk, invoice.id)) == 1


# --- facts that change while the model answers ------------------------------ #


async def test_an_answer_about_an_edited_template_is_discarded_and_asked_again(realdb, monkeypatch):
    mk, info = realdb.sessionmaker("a"), realdb.info("a")
    tid, _, _ = await _setup(mk, info.org_id)

    async def during(n):
        if n == 1:
            await _set_amount(mk, tid, "777.77")

    fake = _model(monkeypatch, FLAGGED, CLEAN, during=during)
    outcome = await svc._sweep_tenant(info.db_name, SWEEP_DAY, org_settings=ON)

    assert (outcome.generated, outcome.template_failures) == (1, 0)
    assert len(fake.calls) == 2
    assert "777.77" in _asked_about(fake, 1)
    [invoice] = await _invoices(mk, tid)
    assert invoice.amount == Decimal("777.77")
    assert await _holds(mk, invoice.id) == []  # the first answer's finding went with it


async def test_a_cadence_change_is_another_bill_even_on_the_same_run_date(realdb, monkeypatch):
    """Same date and figures, another period: the number says which."""
    mk, info = realdb.sessionmaker("a"), realdb.info("a")
    start = date(2026, 4, 1)
    tid, _, _ = await _setup(mk, info.org_id, start=start)

    async def during(n):
        if n == 1:
            async with mk() as s:
                (await s.get(RecurringInvoiceTemplate, tid)).cadence = CADENCE_QUARTERLY
                await s.commit()

    fake = _model(monkeypatch, CLEAN, CLEAN, during=during)
    await svc._sweep_tenant(info.db_name, start, org_settings=ON)
    assert len(fake.calls) == 2
    [invoice] = await _invoices(mk, tid)
    assert invoice.recurring_period_key == "2026-Q2"
    assert "2026-Q2" in invoice.invoice_number
    assert invoice.invoice_number in _asked_about(fake, 1)


async def test_a_changed_approved_history_is_asked_about_again(realdb, monkeypatch):
    mk, info = realdb.sessionmaker("a"), realdb.info("a")
    tid, vendor_id, entity_id = await _setup(mk, info.org_id)

    async def during(n):
        if n == 1:
            async with mk() as s:
                s.add(_approved(info.org_id, entity_id, vendor_id, "APPROVED-MEANWHILE"))
                await s.commit()

    fake = _model(monkeypatch, CLEAN, FLAGGED, during=during)
    outcome = await svc._sweep_tenant(info.db_name, SWEEP_DAY, org_settings=ON)
    assert outcome.generated == 1
    assert "APPROVED-MEANWHILE" not in _asked_about(fake, 0)
    assert "APPROVED-MEANWHILE" in _asked_about(fake, 1)
    [invoice] = await _invoices(mk, tid)
    assert len(await _holds(mk, invoice.id)) == 1


async def test_a_template_that_keeps_changing_stays_due_for_the_next_sweep(realdb, monkeypatch):
    mk, info = realdb.sessionmaker("a"), realdb.info("a")
    tid, _, _ = await _setup(mk, info.org_id)

    async def during(n):
        if n <= OUTSIDE_ASK_ATTEMPTS:
            await _set_amount(mk, tid, f"60{n}.00")

    fake = _model(monkeypatch, *[CLEAN] * (OUTSIDE_ASK_ATTEMPTS + 1), during=during)
    outcome = await svc._sweep_tenant(info.db_name, SWEEP_DAY, org_settings=ON)
    assert (outcome.generated, outcome.template_failures) == (0, 1)
    assert len(fake.calls) == OUTSIDE_ASK_ATTEMPTS
    assert await _invoices(mk, tid) == []
    async with mk() as s:
        template = await s.get(RecurringInvoiceTemplate, tid)
        assert template.next_run_on == SWEEP_DAY
        assert template.status == STATUS_ACTIVE

    outcome = await svc._sweep_tenant(info.db_name, SWEEP_DAY, org_settings=ON)
    assert outcome.generated == 1
    assert len(await _invoices(mk, tid)) == 1


async def test_generate_now_answers_a_coded_refusal_when_the_template_keeps_changing(
    realdb, monkeypatch
):
    mk, info = realdb.sessionmaker("a"), realdb.info("a")
    tid, _, _ = await _setup(mk, info.org_id, start=_month_start())
    await _turn_on(realdb)

    async def during(n):
        await _set_amount(mk, tid, f"60{n}.00")

    _model(monkeypatch, *[CLEAN] * OUTSIDE_ASK_ATTEMPTS, during=during)
    async with realdb.client(key="a", role="ap_manager") as c:
        resp = await c.post(f"/api/recurring/{tid}/generate-now")
    assert resp.status_code == 503, resp.text
    detail = resp.json()["detail"]
    assert detail["code"] == "recurring_generation_failed"
    assert detail["params"]["period_key"] == svc.period_key_for(CADENCE_MONTHLY, _month_start())
    assert detail["params"]["error_class"] == "OutsideAnswerOutdated"
    assert await _invoices(mk, tid) == []


async def test_generate_one_refuses_to_run_unasked_with_the_rule_on(realdb, monkeypatch):
    """A caller that forgot to ask must not call the model under its lock."""
    mk, info = realdb.sessionmaker("a"), realdb.info("a")
    tid, _, _ = await _setup(mk, info.org_id)
    fake = _model(monkeypatch, CLEAN)
    async with mk() as s:
        template = await s.get(RecurringInvoiceTemplate, tid, with_for_update=True)
        with pytest.raises(invoice_warnings.AnomalyAnswerOutdated):
            await svc.generate_one(s, template, run_on=SWEEP_DAY, org_settings=ON)
        await s.rollback()
    assert fake.calls == []


# --- failure, races, catch-up, rule off ------------------------------------- #


@pytest.mark.parametrize("failure", [api_status_error(529), RuntimeError("timed out")])
async def test_a_model_failure_still_generates_the_invoice(realdb, monkeypatch, failure):
    mk, info = realdb.sessionmaker("a"), realdb.info("a")
    tid, _, _ = await _setup(mk, info.org_id)
    _model(monkeypatch, failure)
    outcome = await svc._sweep_tenant(info.db_name, SWEEP_DAY, org_settings=ON)
    assert (outcome.generated, outcome.template_failures) == (1, 0)
    [invoice] = await _invoices(mk, tid)
    assert await _holds(mk, invoice.id) == []


async def test_racing_generations_both_ask_but_raise_one_invoice(realdb, monkeypatch):
    """Two sweeps and a generate-now, all waiting on the model at once."""
    mk, info = realdb.sessionmaker("a"), realdb.info("a")
    tid, _, _ = await _setup(mk, info.org_id, start=_month_start())
    await _turn_on(realdb)
    everyone = asyncio.Barrier(3)

    async def during(_n):
        await asyncio.wait_for(everyone.wait(), timeout=30)

    fake = _model(monkeypatch, FLAGGED, FLAGGED, FLAGGED, during=during)
    async with realdb.client(key="a", role="ap_manager") as c:
        one, two, manual = await asyncio.gather(
            svc._sweep_tenant(info.db_name, utc_today(), org_settings=ON),
            svc._sweep_tenant(info.db_name, utc_today(), org_settings=ON),
            c.post(f"/api/recurring/{tid}/generate-now"),
        )
    assert len(fake.calls) == 3
    assert manual.status_code in (200, 201), manual.text
    assert one.template_failures == two.template_failures == 0
    assert one.generated + two.generated + (manual.status_code == 201) == 1
    [invoice] = await _invoices(mk, tid)
    assert len(await _holds(mk, invoice.id)) == 1


async def test_catch_up_asks_about_each_period_on_the_history_as_it_then_stands(
    realdb, monkeypatch
):
    """A missed period per tick, as before. The model sees approved invoices
    only, so an earlier catch-up invoice joins the facts once approved."""
    mk, info = realdb.sessionmaker("a"), realdb.info("a")
    tid, _, _ = await _setup(mk, info.org_id)
    today = date(2026, 5, 1)
    fake = _model(monkeypatch, CLEAN, CLEAN, CLEAN)

    await svc._sweep_tenant(info.db_name, today, org_settings=ON)
    [march] = await _invoices(mk, tid)
    await svc._sweep_tenant(info.db_name, today, org_settings=ON)
    async with mk() as s:
        (await s.get(Invoice, march.id)).status = InvoiceStatus.approved
        await s.commit()
    await svc._sweep_tenant(info.db_name, today, org_settings=ON)

    keys = [i.recurring_period_key for i in await _invoices(mk, tid)]
    assert keys == ["2026-03", "2026-04", "2026-05"]
    assert march.invoice_number not in _asked_about(fake, 1)  # still in review
    assert march.invoice_number in _asked_about(fake, 2)


async def test_with_the_rule_off_and_no_rate_needed_nothing_is_asked(realdb, monkeypatch):
    mk, info = realdb.sessionmaker("a"), realdb.info("a")
    tid, _, _ = await _setup(mk, info.org_id, start=_month_start())

    async def _never(*_a, **_k):
        raise AssertionError("asked with the rule off")

    monkeypatch.setattr(invoice_warnings, "ask_anomaly", _never)
    monkeypatch.setattr(invoice_warnings, "anomaly_facts", _never)
    monkeypatch.setattr(outside_answers, "fetch_reporting_rate", _never)
    monkeypatch.setattr(invoice_warnings, "_llm_anomaly_check", _never)
    async with realdb.client(key="a", role="ap_manager") as c:
        resp = await c.post(f"/api/recurring/{tid}/generate-now")
    assert resp.status_code == 201, resp.text
    async with mk() as s:
        count = await s.scalar(
            select(func.count()).where(Invoice.recurring_template_id == uuid.UUID(str(tid)))
        )
    assert count == 1


async def test_other_doors_still_ask_inline_and_raise_the_finding(realdb, monkeypatch):
    """`refresh_warnings` without an answer keeps asking for itself."""
    mk, info = realdb.sessionmaker("a"), realdb.info("a")
    _, vendor_id, entity_id = await _setup(mk, info.org_id)
    fake = _model(monkeypatch, FLAGGED)
    async with mk() as s:
        invoice = _approved(info.org_id, entity_id, vendor_id, "TYPED-1")
        invoice.status = InvoiceStatus.ready_for_review
        s.add(invoice)
        await s.flush()
        await invoice_warnings.refresh_warnings(s, invoice, org_settings=ON)
        await s.commit()
        invoice_id = invoice.id
    assert len(fake.calls) == 1
    assert len(await _holds(mk, invoice_id)) == 1


# --- the exchange rate of a foreign-currency bill (decisions §934) ----------- #


def _provider(monkeypatch, rates, *, during=None):
    asked = []

    class _Fx:
        async def get_rate(self, source, target):
            asked.append(source)
            if during is not None:
                await during(len(asked))
            if source not in rates:
                raise RuntimeError("provider down")
            return FXRate(source, target, Decimal(rates[source]), datetime.now(UTC), "fake")

    monkeypatch.setattr(fx_adapters, "get_fx_adapter", lambda _cfg: _Fx())
    return asked


async def _set_currency(mk, template_id, currency):
    async with mk() as s:
        (await s.get(RecurringInvoiceTemplate, template_id)).currency = currency
        await s.commit()


@pytest.mark.parametrize("door", ["sweep", "generate-now"])
async def test_the_rate_is_read_with_nothing_held(realdb, monkeypatch, door):
    mk, info = realdb.sessionmaker("a"), realdb.info("a")
    tid, _, _ = await _setup(mk, info.org_id, start=_month_start())
    await _set_currency(mk, tid, "EUR")
    probed = []

    async def during(_n):
        await _assert_nothing_held(mk, tid)
        probed.append(True)

    asked = _provider(monkeypatch, {"EUR": "1.1"}, during=during)
    if door == "sweep":
        outcome = await svc._sweep_tenant(info.db_name, utc_today(), org_settings={})
        assert (outcome.generated, outcome.template_failures) == (1, 0)
    else:
        async with realdb.client(key="a", role="ap_manager") as c:
            resp = await c.post(f"/api/recurring/{tid}/generate-now")
        assert resp.status_code == 201, resp.text
    assert (asked, probed) == (["EUR"], [True])
    [invoice] = await _invoices(mk, tid)
    assert invoice.reporting_amount == Decimal("563.57")


async def test_a_template_recoded_while_the_rate_is_read_is_asked_again(realdb, monkeypatch):
    mk, info = realdb.sessionmaker("a"), realdb.info("a")
    tid, _, _ = await _setup(mk, info.org_id)
    await _set_currency(mk, tid, "EUR")

    async def during(n):
        if n == 1:
            await _set_currency(mk, tid, "GBP")

    asked = _provider(monkeypatch, {"EUR": "1.1", "GBP": "2"}, during=during)
    outcome = await svc._sweep_tenant(info.db_name, SWEEP_DAY, org_settings={})
    assert (outcome.generated, outcome.template_failures) == (1, 0)
    assert asked == ["EUR", "GBP"]
    [invoice] = await _invoices(mk, tid)
    assert (invoice.currency, invoice.reporting_amount) == ("GBP", Decimal("1024.68"))


async def test_an_attempt_rolled_back_for_its_rate_audits_nothing(realdb, monkeypatch):
    """In `lambda` audit mode a row is sent at once, where no rollback reaches
    it: the attempt that ends for a rate must come before the first one."""
    mk, info = realdb.sessionmaker("a"), realdb.info("a")
    tid, _, _ = await _setup(mk, info.org_id)
    await _set_currency(mk, tid, "EUR")
    await _set_amount(mk, tid, "5000.00")  # round, so generation raises a flag

    async def during(n):
        if n == 1:
            await _set_currency(mk, tid, "GBP")

    _provider(monkeypatch, {"EUR": "1.1", "GBP": "2"}, during=during)
    raised = []
    dispatch = exception_lifecycle.dispatch_audit

    async def _dispatch(db, **kwargs):
        raised.append(kwargs["action"])
        return await dispatch(db, **kwargs)

    monkeypatch.setattr(exception_lifecycle, "dispatch_audit", _dispatch)
    outcome = await svc._sweep_tenant(info.db_name, SWEEP_DAY, org_settings={})
    assert (outcome.generated, outcome.template_failures) == (1, 0)
    assert raised == ["exception.raised"]


async def test_a_failed_rate_still_generates_with_the_fields_null(realdb, monkeypatch):
    mk, info = realdb.sessionmaker("a"), realdb.info("a")
    tid, _, _ = await _setup(mk, info.org_id)
    await _set_currency(mk, tid, "EUR")
    asked = _provider(monkeypatch, {})
    outcome = await svc._sweep_tenant(info.db_name, SWEEP_DAY, org_settings={})
    assert (outcome.generated, outcome.template_failures) == (1, 0)
    assert asked == ["EUR"]
    [invoice] = await _invoices(mk, tid)
    assert (invoice.reporting_amount, invoice.reporting_fx_rate) == (None, None)

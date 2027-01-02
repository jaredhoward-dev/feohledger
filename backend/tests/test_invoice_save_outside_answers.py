"""No outside call while an invoice save holds its row (decisions §934, §975–§977).

``PATCH /invoices/{id}`` and ``PUT /invoices/{id}/line-items`` can need an
exchange rate and the LLM anomaly rule's answer. Both are asked with the row
unlocked and no tenant transaction open, and count only for the invoice as it is then
saved. So can ``POST /invoices`` and linking or unlinking a contract (§975), and
``/complete``, ``/resubmit`` and ``/recall-approval`` (§977) and the supplier
portal's submit, resubmit and PO flip (§976), at the end. Real
Postgres throughout; the provider and the model are fakes that can look at, and
change, the database while they "think".
"""

from __future__ import annotations

import json
from datetime import UTC, datetime
from decimal import Decimal

import pytest
from sqlalchemy import func, select, text
from sqlalchemy.exc import DBAPIError

from app.api import invoices as invoices_api
from app.api.deps import create_vendor_access_token
from app.models.contract import Contract
from app.models.entity import Entity
from app.models.exception import Exception as APException
from app.models.invoice import Invoice, InvoiceLineItem, InvoiceStatus
from app.models.organization import Organization
from app.models.procurement import PurchaseOrder
from app.models.vendor import Vendor
from app.models.vendor_user import VendorUser
from app.models.workflow import AuditLog
from app.services import claude_client, fx_adapters, outside_answers
from app.services.fx_adapters import FXRate
from app.services.invoice_warnings import refresh_warnings
from tests.claude_fakes import install_fake_claude, make_message

FLAGGED = {"is_anomaly": True, "reason": "Not what they bill for.", "confidence": 0.9}
CLEAN = {"is_anomaly": False, "reason": None, "confidence": 0.9}
RATES = {"EUR": Decimal("1.10000000"), "GBP": Decimal("1.30000000")}

DOORS = ["patch", "lines"]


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


def _provider(monkeypatch, *, during=None, fails=False, rate=None):
    """Fake FX provider; returns the list of pairs it was asked for."""
    asked: list[tuple[str, str]] = []

    class _Fx:
        async def get_rate(self, source, target):
            asked.append((source, target))
            if during is not None:
                await during(len(asked))
            if fails:
                raise RuntimeError("provider down")
            return FXRate(
                source, target, RATES[source] if rate is None else rate, datetime.now(UTC), "fake"
            )

    monkeypatch.setattr(fx_adapters, "get_fx_adapter", lambda _cfg: _Fx())
    return asked


async def _setup(realdb, *, currency="EUR", rule=True, status=InvoiceStatus.ready_for_review):
    mk, info = realdb.sessionmaker("a"), realdb.info("a")
    async with realdb.control_sessionmaker()() as s:
        org = await s.get(Organization, info.org_id)
        org.settings = {
            **(org.settings or {}),
            "reporting_currency": "USD",
            "fraud_rules": {"llm_anomaly_enabled": rule},
        }
        await s.commit()
    async with mk() as s:
        entity_id = (
            await s.execute(select(Entity.id).where(Entity.is_default.is_(True)).limit(1))
        ).scalar_one()
        vendor = Vendor(organization_id=info.org_id, name="Outside Co", entity_id=entity_id)
        s.add(vendor)
        await s.flush()

        def bill(number, state):
            return Invoice(
                organization_id=info.org_id,
                entity_id=entity_id,
                vendor_id=vendor.id,
                vendor_name="Outside Co",
                invoice_number=number,
                amount=Decimal("512.34"),
                currency=currency,
                status=state,
            )

        invoice = bill("OUT-1", status)
        s.add_all([bill("OLD-1", InvoiceStatus.approved), invoice])
        await s.commit()
        return mk, invoice.id


async def _save(realdb, door, invoice_id, *, role="ap_manager", patch=None):
    async with realdb.client(key="a", role=role) as c:
        if door == "patch":
            return await c.patch(
                f"/api/invoices/{invoice_id}", json=patch or {"description": "Re-described"}
            )
        return await c.put(
            f"/api/invoices/{invoice_id}/line-items",
            json=[{"line_number": 1, "description": "Hosting", "total": "512.34"}],
        )


async def _invoice(mk, invoice_id):
    async with mk() as s:
        return await s.get(Invoice, invoice_id)


async def _set(mk, invoice_id, **fields):
    async with mk() as s:
        # A door still holding the row would wait here for good.
        await s.execute(text("SET LOCAL lock_timeout = '5s'"))
        invoice = await s.get(Invoice, invoice_id)
        for name, value in fields.items():
            setattr(invoice, name, value)
        await s.commit()


async def _saved_edits(mk, invoice_id):
    async with mk() as s:
        return await s.scalar(
            select(func.count())
            .select_from(AuditLog)
            .where(
                AuditLog.entity_id == invoice_id,
                AuditLog.action.in_(["invoice.edited", "invoice.line_items_edited"]),
            )
        )


async def _holds(mk, invoice_id):
    async with mk() as s:
        rows = await s.execute(
            select(APException).where(
                APException.invoice_id == invoice_id,
                APException.description_code == "llm_anomaly",
            )
        )
        return list(rows.scalars())


async def _assert_nothing_held(mk, invoice_id=None):
    """The row is free (NOWAIT raises if not), and no other session of this
    database is sitting in a transaction. A create has no row yet, so it is
    held to the second half alone."""
    async with mk() as s:
        if invoice_id is not None:
            await s.execute(
                select(Invoice.id).where(Invoice.id == invoice_id).with_for_update(nowait=True)
            )
        open_elsewhere = await s.scalar(
            text(
                "SELECT count(*) FROM pg_stat_activity WHERE datname = current_database() "
                "AND pid <> pg_backend_pid() AND state LIKE 'idle in transaction%'"
            )
        )
        await s.rollback()
    assert open_elsewhere == 0


@pytest.mark.parametrize("door", DOORS)
async def test_nothing_is_held_while_the_rate_and_the_model_are_asked(realdb, monkeypatch, door):
    mk, invoice_id = await _setup(realdb)
    free: list[str] = []

    async def probe(name):
        await _assert_nothing_held(mk, invoice_id)
        free.append(name)

    async def while_rate(_n):
        await probe("rate")

    async def while_model(_n):
        await probe("model")

    asked = _provider(monkeypatch, during=while_rate)
    fake = _model(monkeypatch, FLAGGED, during=while_model)
    # In lambda mode this sends the row at once, so an attempt that is rolled
    # back must not have reached it.
    audited: list[str] = []
    dispatch = invoices_api.dispatch_audit

    async def _dispatch(db, **kwargs):
        audited.append(kwargs["action"])
        return await dispatch(db, **kwargs)

    monkeypatch.setattr(invoices_api, "dispatch_audit", _dispatch)

    resp = await _save(realdb, door, invoice_id, patch={"amount": "640.25"})
    assert resp.status_code == 200, resp.text

    # Both callers swallow errors, so the probes must be seen to have passed.
    assert free == ["rate", "model"]
    assert asked == [("EUR", "USD")]
    assert len(audited) == 1
    amount = Decimal("640.25") if door == "patch" else Decimal("512.34")
    # The invoice as edited, not as stored.
    assert str(amount) in json.dumps(fake.calls[0]["messages"])
    invoice = await _invoice(mk, invoice_id)
    assert invoice.amount == amount
    assert invoice.reporting_amount == (amount * RATES["EUR"]).quantize(Decimal("0.01"))
    assert (invoice.reporting_fx_rate, invoice.reporting_source_currency) == (RATES["EUR"], "EUR")
    [hold] = await _holds(mk, invoice_id)
    assert (hold.status, hold.exception_type) == ("open", "fraud_flag")


@pytest.mark.parametrize("door", DOORS)
async def test_a_bill_recoded_while_the_rate_is_read_never_gets_the_old_rate(
    realdb, monkeypatch, door
):
    mk, invoice_id = await _setup(realdb, rule=False)

    async def during(n):
        if n == 1:
            await _set(mk, invoice_id, currency="GBP", amount=Decimal("100.00"))

    asked = _provider(monkeypatch, during=during)
    resp = await _save(realdb, door, invoice_id)
    assert resp.status_code == 200, resp.text
    assert asked == [("EUR", "USD"), ("GBP", "USD")]
    invoice = await _invoice(mk, invoice_id)
    assert (invoice.currency, invoice.amount) == ("GBP", Decimal("100.00"))
    assert invoice.reporting_amount == Decimal("130.00")
    assert invoice.reporting_source_currency == "GBP"


@pytest.mark.parametrize("door", DOORS)
async def test_a_new_amount_uses_the_rate_in_hand_and_asks_the_model_again(
    realdb, monkeypatch, door
):
    """A rate is about the currency pair; the model's answer is about the bill."""
    mk, invoice_id = await _setup(realdb)

    async def during(n):
        if n == 1:
            await _set(mk, invoice_id, amount=Decimal("777.11"))

    asked = _provider(monkeypatch)
    fake = _model(monkeypatch, FLAGGED, CLEAN, during=during)
    resp = await _save(realdb, door, invoice_id)
    assert resp.status_code == 200, resp.text
    assert asked == [("EUR", "USD")]
    assert len(fake.calls) == 2
    assert "777.11" in json.dumps(fake.calls[1]["messages"])
    invoice = await _invoice(mk, invoice_id)
    assert invoice.reporting_amount == Decimal("854.82")
    assert await _holds(mk, invoice_id) == []  # the first answer's finding went with it


@pytest.mark.parametrize("door", DOORS)
async def test_a_failed_rate_leaves_the_fields_null_and_saves(realdb, monkeypatch, door):
    mk, invoice_id = await _setup(realdb, rule=False)
    asked = _provider(monkeypatch, fails=True)
    resp = await _save(realdb, door, invoice_id)
    assert resp.status_code == 200, resp.text
    assert asked == [("EUR", "USD")]  # the failure is an answer: not asked again
    invoice = await _invoice(mk, invoice_id)
    assert invoice.reporting_amount is None
    assert invoice.reporting_fx_rate is None
    assert invoice.reporting_currency is None
    assert await _saved_edits(mk, invoice_id) == 1


@pytest.mark.parametrize("answer", [{"fails": True}, {"rate": Decimal("0")}])
async def test_a_failed_rate_drops_the_figure_of_the_currency_the_bill_had(
    realdb, monkeypatch, answer
):
    """The euro figure must not stand as the converted value of a sterling bill."""
    mk, invoice_id = await _setup(realdb, rule=False)
    await _set(
        mk,
        invoice_id,
        reporting_currency="USD",
        reporting_amount=Decimal("1100.00"),
        reporting_fx_rate=Decimal("1.1"),
        reporting_source_currency="EUR",
    )
    asked = _provider(monkeypatch, **answer)
    resp = await _save(realdb, "patch", invoice_id, patch={"currency": "GBP"})
    assert resp.status_code == 200, resp.text
    assert asked == [("GBP", "USD")]
    invoice = await _invoice(mk, invoice_id)
    assert invoice.currency == "GBP"
    assert (invoice.reporting_amount, invoice.reporting_fx_rate) == (None, None)
    assert (invoice.reporting_currency, invoice.reporting_source_currency) == (None, None)


@pytest.mark.parametrize("door", DOORS)
async def test_a_bill_that_keeps_changing_is_refused_not_saved_unchecked(realdb, monkeypatch, door):
    mk, invoice_id = await _setup(realdb, currency="USD")

    async def during(n):
        await _set(mk, invoice_id, amount=Decimal(1000 + n))

    limit = outside_answers.OUTSIDE_ASK_ATTEMPTS
    fake = _model(monkeypatch, *[CLEAN] * (limit + 1), during=during)
    resp = await _save(realdb, door, invoice_id)
    assert resp.status_code == 503, resp.text
    assert resp.json()["detail"]["code"] == "invoice_checks_unsettled"
    assert len(fake.calls) == limit
    invoice = await _invoice(mk, invoice_id)
    assert (invoice.description, invoice.amount) == (None, Decimal(1000 + limit))
    assert await _saved_edits(mk, invoice_id) == 0
    async with mk() as s:
        lines = await s.scalar(
            select(func.count())
            .select_from(InvoiceLineItem)
            .where(InvoiceLineItem.invoice_id == invoice_id)
        )
    assert lines == 0


@pytest.mark.parametrize("door", DOORS)
@pytest.mark.parametrize(
    ("role", "status", "refused"),
    [
        ("ap_clerk", InvoiceStatus.ready_for_review, 403),
        ("ap_manager", InvoiceStatus.approved, 409),
    ],
)
async def test_a_refused_edit_asks_nothing(realdb, monkeypatch, door, role, status, refused):
    mk, invoice_id = await _setup(realdb, status=status)
    asked, fake = _provider(monkeypatch), _model(monkeypatch, CLEAN)
    resp = await _save(realdb, door, invoice_id, role=role, patch={"amount": "640.25"})
    assert resp.status_code == refused, resp.text
    assert asked == []
    assert fake.calls == []


async def test_a_stale_edit_is_still_refused_when_the_bill_moves_during_the_ask(
    realdb, monkeypatch
):
    mk, invoice_id = await _setup(realdb, rule=False)
    loaded = (await _invoice(mk, invoice_id)).updated_at

    async def during(_n):
        await _set(mk, invoice_id, description="Someone else's")

    _provider(monkeypatch, during=during)
    resp = await _save(
        realdb,
        "patch",
        invoice_id,
        patch={"description": "Mine", "expected_updated_at": loaded.isoformat()},
    )
    assert resp.status_code == 409, resp.text
    assert resp.json()["detail"]["code"] == "invoice_stale_edit"
    assert (await _invoice(mk, invoice_id)).description == "Someone else's"


async def test_a_vendor_the_save_creates_has_no_history_to_ask_about(realdb, monkeypatch):
    """The first attempt's vendor is rolled back and made again under a new id."""
    mk, invoice_id = await _setup(realdb)
    asked, fake = _provider(monkeypatch), _model(monkeypatch, CLEAN)
    resp = await _save(realdb, "patch", invoice_id, patch={"vendor": "Zebra Quarry Works"})
    assert resp.status_code == 200, resp.text
    assert asked == [("EUR", "USD")]
    assert fake.calls == []
    async with mk() as s:
        [vendor_id] = (
            await s.execute(select(Vendor.id).where(Vendor.name == "Zebra Quarry Works"))
        ).scalars()
    assert (await _invoice(mk, invoice_id)).vendor_id == vendor_id


@pytest.mark.parametrize("door", DOORS)
async def test_a_bill_in_the_reporting_currency_needs_no_provider(realdb, monkeypatch, door):
    """Rate 1 is known, so a provider that cannot even be built costs nothing."""
    mk, invoice_id = await _setup(realdb, currency="USD", rule=False)

    def _unusable(_cfg):
        raise AssertionError("built an FX adapter for a bill that needs no rate")

    monkeypatch.setattr(fx_adapters, "get_fx_adapter", _unusable)
    resp = await _save(realdb, door, invoice_id)
    assert resp.status_code == 200, resp.text
    invoice = await _invoice(mk, invoice_id)
    assert (invoice.reporting_amount, invoice.reporting_fx_rate) == (Decimal("512.34"), 1)


@pytest.mark.parametrize("door", DOORS)
async def test_with_nothing_to_ask_the_save_is_one_attempt(realdb, monkeypatch, door):
    mk, invoice_id = await _setup(realdb, currency="USD", rule=False)
    locks = []
    lock = invoices_api.get_invoice_for_update

    async def _lock(*args, **kwargs):
        locks.append(True)
        return await lock(*args, **kwargs)

    monkeypatch.setattr(invoices_api, "get_invoice_for_update", _lock)
    resp = await _save(realdb, door, invoice_id)
    assert resp.status_code == 200, resp.text
    assert len(locks) == 1
    assert (await _invoice(mk, invoice_id)).reporting_amount == Decimal("512.34")


async def test_refresh_warnings_with_answers_in_hand_never_calls_the_provider(realdb, monkeypatch):
    """A door that forgot to ask is told so; one that passes nothing still asks."""
    mk, invoice_id = await _setup(realdb, rule=False)
    asked = _provider(monkeypatch)
    async with mk() as s:
        invoice = await s.get(Invoice, invoice_id)
        with pytest.raises(outside_answers.RateAnswerOutdated):
            await refresh_warnings(s, invoice, org_settings={}, ahead=outside_answers.NOTHING_ASKED)
        assert asked == []
        await refresh_warnings(s, invoice, org_settings={})
        assert asked == [("EUR", "USD")]
        assert invoice.reporting_amount == Decimal("563.57")
        await s.rollback()


# -- POST /invoices and the contract link (decisions §975) --------------------

CONTRACT_DOORS = ["link", "unlink"]
NEW_BILL = {"vendor": "Outside Co", "invoice_number": "OUT-2", "amount": "640.25"}


def _audits(monkeypatch):
    """Every audit action the invoices router sends. In lambda mode a row is
    sent at once, so an attempt that is rolled back must not have reached it."""
    audited: list[str] = []
    dispatch = invoices_api.dispatch_audit

    async def _dispatch(db, **kwargs):
        audited.append(kwargs["action"])
        return await dispatch(db, **kwargs)

    monkeypatch.setattr(invoices_api, "dispatch_audit", _dispatch)
    return audited


async def _contract(mk, invoice_id, *, linked):
    """A contract with the invoice's vendor, already on the invoice or not."""
    async with mk() as s:
        invoice = await s.get(Invoice, invoice_id)
        contract = Contract(
            organization_id=invoice.organization_id,
            entity_id=invoice.entity_id,
            vendor_id=invoice.vendor_id,
            contract_number="MSA-OUT-1",
        )
        s.add(contract)
        await s.flush()
        if linked:
            invoice.contract_id = contract.id
        await s.commit()
        return contract.id


async def _relink(realdb, door, invoice_id, contract_id):
    async with realdb.client(key="a", role="ap_manager") as c:
        if door == "link":
            return await c.post(
                f"/api/invoices/{invoice_id}/link-contract",
                json={"contract_id": str(contract_id)},
            )
        return await c.post(f"/api/invoices/{invoice_id}/unlink-contract")


async def _create(realdb, *, currency="EUR"):
    async with realdb.client(key="a", role="ap_manager") as c:
        return await c.post("/api/invoices", json={**NEW_BILL, "currency": currency})


async def _created(mk):
    async with mk() as s:
        rows = await s.execute(select(Invoice).where(Invoice.invoice_number == "OUT-2"))
        return list(rows.scalars())


async def _audit_rows(mk, *actions):
    async with mk() as s:
        return await s.scalar(
            select(func.count()).select_from(AuditLog).where(AuditLog.action.in_(actions))
        )


@pytest.mark.parametrize("door", CONTRACT_DOORS)
async def test_nothing_is_held_while_a_contract_link_asks(realdb, monkeypatch, door):
    mk, invoice_id = await _setup(realdb)
    contract_id = await _contract(mk, invoice_id, linked=door == "unlink")
    free: list[str] = []

    async def while_rate(_n):
        await _assert_nothing_held(mk, invoice_id)
        free.append("rate")

    async def while_model(_n):
        await _assert_nothing_held(mk, invoice_id)
        free.append("model")

    asked = _provider(monkeypatch, during=while_rate)
    fake = _model(monkeypatch, FLAGGED, during=while_model)
    audited = _audits(monkeypatch)

    resp = await _relink(realdb, door, invoice_id, contract_id)
    assert resp.status_code == 200, resp.text

    assert free == ["rate", "model"]
    assert asked == [("EUR", "USD")]
    assert len(fake.calls) == 1
    assert audited == [f"invoice.contract_{door}ed"]
    invoice = await _invoice(mk, invoice_id)
    assert invoice.contract_id == (contract_id if door == "link" else None)
    assert invoice.reporting_amount == (Decimal("512.34") * RATES["EUR"]).quantize(Decimal("0.01"))
    [hold] = await _holds(mk, invoice_id)
    assert (hold.status, hold.exception_type) == ("open", "fraud_flag")


async def test_a_refused_contract_link_asks_nothing(realdb, monkeypatch):
    mk, invoice_id = await _setup(realdb)
    asked, fake = _provider(monkeypatch), _model(monkeypatch, CLEAN)
    resp = await _relink(realdb, "link", invoice_id, "00000000-0000-4000-8000-000000000000")
    assert resp.status_code == 404, resp.text
    resp = await _relink(realdb, "link", invoice_id, "not-a-uuid")
    assert resp.status_code == 400, resp.text
    assert asked == []
    assert fake.calls == []


@pytest.mark.parametrize("door", CONTRACT_DOORS)
async def test_a_contract_link_that_changes_nothing_asks_nothing(realdb, monkeypatch, door):
    """As before: no audit row and no refresh, so nothing to ask about."""
    mk, invoice_id = await _setup(realdb)
    contract_id = await _contract(mk, invoice_id, linked=door == "link")
    asked, fake = _provider(monkeypatch), _model(monkeypatch, CLEAN)
    audited = _audits(monkeypatch)
    resp = await _relink(realdb, door, invoice_id, contract_id)
    assert resp.status_code == 200, resp.text
    assert (asked, fake.calls, audited) == ([], [], [])
    assert (await _invoice(mk, invoice_id)).reporting_amount is None


@pytest.mark.parametrize("door", CONTRACT_DOORS)
async def test_a_contract_link_on_a_bill_that_keeps_changing_is_refused(realdb, monkeypatch, door):
    mk, invoice_id = await _setup(realdb, currency="USD")
    contract_id = await _contract(mk, invoice_id, linked=door == "unlink")

    async def during(n):
        await _set(mk, invoice_id, amount=Decimal(1000 + n))

    limit = outside_answers.OUTSIDE_ASK_ATTEMPTS
    fake = _model(monkeypatch, *[CLEAN] * (limit + 1), during=during)
    resp = await _relink(realdb, door, invoice_id, contract_id)
    assert resp.status_code == 503, resp.text
    assert resp.json()["detail"]["code"] == "invoice_checks_unsettled"
    assert len(fake.calls) == limit
    invoice = await _invoice(mk, invoice_id)
    assert invoice.contract_id == (None if door == "link" else contract_id)
    assert await _audit_rows(mk, "invoice.contract_linked", "invoice.contract_unlinked") == 0


async def test_nothing_is_open_while_a_create_asks(realdb, monkeypatch):
    """The first attempt's invoice is rolled back and made again."""
    mk, earlier_id = await _setup(realdb)
    free: list[str] = []

    async def while_rate(_n):
        await _assert_nothing_held(mk)
        assert await _created(mk) == []
        free.append("rate")

    async def while_model(_n):
        await _assert_nothing_held(mk)
        assert await _created(mk) == []
        free.append("model")

    asked = _provider(monkeypatch, during=while_rate)
    fake = _model(monkeypatch, FLAGGED, during=while_model)
    audited = _audits(monkeypatch)

    resp = await _create(realdb)
    assert resp.status_code == 201, resp.text

    assert free == ["rate", "model"]
    assert asked == [("EUR", "USD")]
    assert len(fake.calls) == 1
    assert NEW_BILL["amount"] in json.dumps(fake.calls[0]["messages"])
    assert audited == ["invoice.created"]
    [invoice] = await _created(mk)
    assert str(invoice.id) == resp.json()["id"]
    # Linked to the vendor whose approved history the model was shown.
    assert invoice.vendor_id == (await _invoice(mk, earlier_id)).vendor_id
    assert invoice.status == InvoiceStatus.new
    assert invoice.reporting_amount == (Decimal("640.25") * RATES["EUR"]).quantize(Decimal("0.01"))
    [hold] = await _holds(mk, invoice.id)
    assert (hold.status, hold.exception_type) == ("open", "fraud_flag")
    assert await _audit_rows(mk, "invoice.created") == 1


async def test_a_refused_create_asks_nothing(realdb, monkeypatch):
    mk, _ = await _setup(realdb)
    asked, fake = _provider(monkeypatch), _model(monkeypatch, CLEAN)
    async with realdb.client(key="a", role="ap_manager") as c:
        resp = await c.post("/api/invoices", json=NEW_BILL)
    assert resp.status_code == 422, resp.text
    assert resp.json()["detail"]["code"] == "invoice_currency_required"
    assert (asked, fake.calls) == ([], [])
    assert await _created(mk) == []


async def test_a_create_with_nothing_to_ask_is_one_attempt(realdb, monkeypatch):
    mk, _ = await _setup(realdb, currency="USD", rule=False)
    attempts = []
    match = invoices_api.match_and_link_vendor

    async def _match(*args, **kwargs):
        attempts.append(True)
        return await match(*args, **kwargs)

    monkeypatch.setattr(invoices_api, "match_and_link_vendor", _match)
    resp = await _create(realdb, currency="USD")
    assert resp.status_code == 201, resp.text
    assert len(attempts) == 1
    [invoice] = await _created(mk)
    assert invoice.reporting_amount == Decimal("640.25")


async def test_a_create_whose_history_keeps_changing_is_refused_not_saved(realdb, monkeypatch):
    mk, _ = await _setup(realdb, currency="USD")
    async with mk() as s:
        approved_id = await s.scalar(select(Invoice.id).where(Invoice.invoice_number == "OLD-1"))

    async def during(n):
        await _set(mk, approved_id, amount=Decimal(1000 + n))

    limit = outside_answers.OUTSIDE_ASK_ATTEMPTS
    fake = _model(monkeypatch, *[CLEAN] * (limit + 1), during=during)
    resp = await _create(realdb, currency="USD")
    assert resp.status_code == 503, resp.text
    assert resp.json()["detail"]["code"] == "invoice_checks_unsettled"
    assert len(fake.calls) == limit
    assert await _created(mk) == []
    assert await _audit_rows(mk, "invoice.created") == 0


# ---------------------------------------------------------------------------
# The workflow doors: `/complete`, `/resubmit`, `/recall-approval` (decisions §977)
# ---------------------------------------------------------------------------

WORKFLOW_DOORS = ["complete", "resubmit", "recall"]
#: The status each door starts from, and one it refuses with a 409.
_STARTS = {
    "complete": (InvoiceStatus.new, InvoiceStatus.sent_to_erp),
    "resubmit": (InvoiceStatus.rejected, InvoiceStatus.ready_for_review),
    "recall": (InvoiceStatus.approved, InvoiceStatus.ready_for_review),
}
_TRANSITIONS = [
    "invoice.submitted_for_review",
    "invoice.auto_approved",
    "invoice.completed",
    "invoice.resubmitted",
    "invoice.approval_recalled",
]


async def _workflow_setup(realdb, door, *, currency="EUR", rule=True, refused=False):
    """One invoice where ``door`` takes it from (or, ``refused``, where it does
    not). The recall needs an approved invoice with its workflow instance, which
    that door's own module builds; it has no vendor link, so only its rate is
    asked about."""
    status = _STARTS[door][1 if refused else 0]
    if door != "recall":
        return await _setup(realdb, currency=currency, rule=rule, status=status)
    from tests.test_invoice_recall_approval import _invoice as recallable

    mk, info = realdb.sessionmaker("a"), realdb.info("a")
    async with realdb.control_sessionmaker()() as s:
        org = await s.get(Organization, info.org_id)
        org.settings = {**(org.settings or {}), "reporting_currency": "USD"}
        await s.commit()
    invoice_id = await recallable(realdb, status=status, amount="512.34")
    await _set(mk, invoice_id, currency=currency)
    return mk, invoice_id


async def _act(realdb, door, invoice_id, *, role="ap_manager"):
    async with realdb.client(key="a", role=role) as c:
        if door == "recall":
            return await c.post(
                f"/api/invoices/{invoice_id}/recall-approval", json={"reason": "Wrong amount"}
            )
        return await c.post(f"/api/invoices/{invoice_id}/{door}")


async def _transitions(mk, invoice_id):
    async with mk() as s:
        return await s.scalar(
            select(func.count())
            .select_from(AuditLog)
            .where(AuditLog.entity_id == invoice_id, AuditLog.action.in_(_TRANSITIONS))
        )


@pytest.mark.parametrize("door", WORKFLOW_DOORS)
async def test_a_workflow_door_holds_nothing_while_it_asks(realdb, monkeypatch, door):
    from app.services import workflow_engine

    mk, invoice_id = await _workflow_setup(realdb, door)
    start = (await _invoice(mk, invoice_id)).status
    free: list[str] = []
    seen_status: list[InvoiceStatus] = []

    async def probe(name):
        await _assert_nothing_held(mk, invoice_id)
        # The attempt that found the question was rolled back whole.
        seen_status.append((await _invoice(mk, invoice_id)).status)
        free.append(name)

    async def while_rate(_n):
        await probe("rate")

    async def while_model(_n):
        await probe("model")

    asked = _provider(monkeypatch, during=while_rate)
    fake = _model(monkeypatch, FLAGGED, during=while_model)
    # In lambda mode a transition's audit row is sent at once, so the attempt
    # that is rolled back must not have reached it.
    audited: list[str] = []
    dispatch = workflow_engine.dispatch_audit

    async def _dispatch(db, **kwargs):
        audited.append(kwargs["action"])
        return await dispatch(db, **kwargs)

    monkeypatch.setattr(workflow_engine, "dispatch_audit", _dispatch)

    resp = await _act(realdb, door, invoice_id)
    assert resp.status_code == 200, resp.text

    # The recall's invoice has no vendor link, so the model has nothing to judge.
    assert free == (["rate"] if door == "recall" else ["rate", "model"])
    assert set(seen_status) == {start}
    assert asked == [("EUR", "USD")]
    assert len([a for a in audited if a in _TRANSITIONS]) == 1
    assert await _transitions(mk, invoice_id) == 1
    invoice = await _invoice(mk, invoice_id)
    assert invoice.status != start
    assert invoice.reporting_amount == (Decimal("512.34") * RATES["EUR"]).quantize(Decimal("0.01"))
    assert (invoice.reporting_fx_rate, invoice.reporting_source_currency) == (RATES["EUR"], "EUR")
    if door != "recall":
        assert len(fake.calls) == 1
        [hold] = await _holds(mk, invoice_id)
        assert (hold.status, hold.exception_type) == ("open", "fraud_flag")


async def test_complete_decides_on_the_answer_asked_ahead(realdb, monkeypatch):
    """The answer asked ahead is the one `/complete` decides on: the finding is
    on the invoice when it leaves draft, with no transition before it."""
    mk, invoice_id = await _workflow_setup(realdb, "complete", currency="USD")
    free: list[InvoiceStatus] = []

    async def during(_n):
        await _assert_nothing_held(mk, invoice_id)
        free.append((await _invoice(mk, invoice_id)).status)

    fake = _model(monkeypatch, FLAGGED, during=during)
    resp = await _act(realdb, "complete", invoice_id)
    assert resp.status_code == 200, resp.text
    assert free == [InvoiceStatus.new]  # asked ahead, with the row unlocked
    assert len(fake.calls) == 1
    invoice = await _invoice(mk, invoice_id)
    assert invoice.status != InvoiceStatus.new
    assert "llm_anomaly" in json.dumps(invoice.warnings)
    [hold] = await _holds(mk, invoice_id)
    assert hold.status == "open"
    assert await _transitions(mk, invoice_id) == 1


@pytest.mark.parametrize("door", WORKFLOW_DOORS)
async def test_a_workflow_door_follows_the_bill_recoded_during_the_ask(realdb, monkeypatch, door):
    mk, invoice_id = await _workflow_setup(realdb, door, rule=False)

    async def during(n):
        if n == 1:
            await _set(mk, invoice_id, currency="GBP", amount=Decimal("100.00"))

    asked = _provider(monkeypatch, during=during)
    resp = await _act(realdb, door, invoice_id)
    assert resp.status_code == 200, resp.text
    assert asked == [("EUR", "USD"), ("GBP", "USD")]
    invoice = await _invoice(mk, invoice_id)
    assert (invoice.currency, invoice.amount) == ("GBP", Decimal("100.00"))
    assert invoice.reporting_amount == Decimal("130.00")
    assert invoice.reporting_source_currency == "GBP"
    assert await _transitions(mk, invoice_id) == 1


async def test_a_recall_lets_go_of_the_approvers_accounts_while_it_asks(realdb, monkeypatch):
    """It holds the accounts its steps name, in the control plane, so somebody
    leaving would otherwise wait on an exchange rate (decisions §977)."""
    from app.models.user import User
    from app.services import review
    from tests.test_invoice_recall_approval import _instance, _specific

    mk, invoice_id = await _workflow_setup(realdb, "recall")
    named = realdb.info("a").users["cfo"]
    async with mk() as s:
        instance = await s.merge(await _instance(realdb, invoice_id))
        instance.steps_config_snapshot = {
            "steps": [{"type": "approval", "enabled": True, "config": _specific(named)}]
        }
        await s.commit()
    locks: list[str] = []

    async def lock_account():
        async with realdb.control_sessionmaker()() as c:
            await c.execute(select(User.id).where(User.id == named).with_for_update(nowait=True))
            await c.rollback()

    async def during(_n):
        await lock_account()
        locks.append("free while asking")

    # Held once the invoice is locked, so the probe can fail.
    refusal = review.recall_refusal

    async def held(*args, **kwargs):
        with pytest.raises(DBAPIError):
            await lock_account()
        locks.append("held")
        return await refusal(*args, **kwargs)

    monkeypatch.setattr(review, "recall_refusal", held)
    _provider(monkeypatch, during=during)
    resp = await _act(realdb, "recall", invoice_id)
    assert resp.status_code == 200, resp.text
    assert locks == ["held", "free while asking", "held"]


@pytest.mark.parametrize("door", ["complete", "resubmit"])
async def test_a_workflow_door_gives_up_on_a_bill_that_keeps_changing(realdb, monkeypatch, door):
    mk, invoice_id = await _workflow_setup(realdb, door, currency="USD")
    start = (await _invoice(mk, invoice_id)).status

    async def during(n):
        await _set(mk, invoice_id, amount=Decimal(1000 + n))

    limit = outside_answers.OUTSIDE_ASK_ATTEMPTS
    fake = _model(monkeypatch, *[CLEAN] * (limit + 1), during=during)
    resp = await _act(realdb, door, invoice_id)
    assert resp.status_code == 503, resp.text
    assert resp.json()["detail"]["code"] == "invoice_checks_unsettled"
    assert len(fake.calls) == limit
    assert (await _invoice(mk, invoice_id)).status == start
    assert await _transitions(mk, invoice_id) == 0
    await _assert_nothing_held(mk, invoice_id)


@pytest.mark.parametrize(
    ("door", "moved"),
    [
        # Someone else's submit went through, and it was approved: carrying on
        # would send it to the ERP, or close it unpaid.
        ("complete", {"status": InvoiceStatus.approved, "approved_by": "Someone Else"}),
        # Resubmitted and rejected again; recalled and approved again.
        ("resubmit", {"review_round": 7}),
        ("recall", {"review_round": 7}),
    ],
)
async def test_a_workflow_door_does_not_act_on_an_invoice_someone_moved_during_the_ask(
    realdb, monkeypatch, door, moved
):
    mk, invoice_id = await _workflow_setup(realdb, door, rule=False)
    start = (await _invoice(mk, invoice_id)).status

    async def during(_n):
        await _set(mk, invoice_id, **moved)

    asked = _provider(monkeypatch, during=during)
    resp = await _act(realdb, door, invoice_id)
    assert resp.status_code == 409, resp.text
    assert resp.json()["detail"]["code"] == "invoice_stale_edit"
    assert asked == [("EUR", "USD")]
    assert (await _invoice(mk, invoice_id)).status == moved.get("status", start)
    assert await _transitions(mk, invoice_id) == 0


@pytest.mark.parametrize("door", WORKFLOW_DOORS)
async def test_a_refused_workflow_door_asks_nothing(realdb, monkeypatch, door):
    mk, invoice_id = await _workflow_setup(realdb, door, refused=True)
    asked, fake = _provider(monkeypatch), _model(monkeypatch, CLEAN)
    resp = await _act(realdb, door, invoice_id)
    assert resp.status_code == 409, resp.text
    assert asked == []
    assert fake.calls == []


@pytest.mark.parametrize("door", ["complete", "resubmit"])
async def test_a_clerk_refused_at_a_workflow_door_asks_nothing(realdb, monkeypatch, door):
    """The entry window's 403 comes before any outside call: `/complete` on an
    approved invoice, a resubmit of one that was approved before its rejection."""
    status = InvoiceStatus.approved if door == "complete" else InvoiceStatus.rejected
    mk, invoice_id = await _setup(realdb, status=status)
    if door == "resubmit":
        from datetime import date

        await _set(mk, invoice_id, approved_by="An Approver", approval_date=date(2026, 11, 1))
    asked, fake = _provider(monkeypatch), _model(monkeypatch, CLEAN)
    resp = await _act(realdb, door, invoice_id, role="ap_clerk")
    assert resp.status_code == 403, resp.text
    assert asked == []
    assert fake.calls == []


@pytest.mark.parametrize("door", WORKFLOW_DOORS)
async def test_a_workflow_door_with_nothing_to_ask_is_one_attempt(realdb, monkeypatch, door):
    from app.api import workflow as workflow_api

    mk, invoice_id = await _workflow_setup(realdb, door, currency="USD", rule=False)
    locks = []
    lock = workflow_api.get_invoice_for_update

    async def _lock(*args, **kwargs):
        locks.append(True)
        return await lock(*args, **kwargs)

    monkeypatch.setattr(workflow_api, "get_invoice_for_update", _lock)
    resp = await _act(realdb, door, invoice_id)
    assert resp.status_code == 200, resp.text
    assert len(locks) == 1
    assert (await _invoice(mk, invoice_id)).reporting_amount == Decimal("512.34")


# ---------------------------------------------------------------------------
# The supplier portal's doors (decisions §976). The harness's tenants have the
# extraction step off, the branch of each door that runs the checks itself.
# ---------------------------------------------------------------------------

PORTAL_DOORS = ["submit", "resubmit", "flip"]
_PORTAL_ACTIONS = {
    "submit": "invoice.submitted_by_vendor",
    "resubmit": "invoice.resubmitted_by_vendor",
    "flip": "invoice.created_from_po",
}
PDF = ("bill.pdf", b"%PDF-1.4\n a bill \n%%EOF", "application/pdf")


async def _portal_setup(realdb, *, currency="EUR", rule=True):
    """A rejected bill, an approved one for history, a PO and a portal login,
    all of one vendor."""
    mk, invoice_id = await _setup(
        realdb, currency=currency, rule=rule, status=InvoiceStatus.rejected
    )
    async with mk() as s:
        invoice = await s.get(Invoice, invoice_id)
        login = VendorUser(
            vendor_id=invoice.vendor_id,
            email="supplier@portal.test",
            full_name="Portal User",
            hashed_password="x",
            is_active=True,
        )
        po = PurchaseOrder(
            po_number="PO-OUT-1",
            vendor_id=invoice.vendor_id,
            entity_id=invoice.entity_id,
            total=Decimal("640.25"),
            currency=currency,
            status="open",
            organization_id=invoice.organization_id,
        )
        s.add_all([login, po])
        await s.commit()
        token = create_vendor_access_token(login.id, invoice.vendor_id)
        return mk, invoice_id, po.id, token


async def _portal_act(realdb, door, invoice_id, po_id, token, *, file=PDF):
    async with realdb.client(key="a", role=None) as c:
        c.headers["Authorization"] = f"Bearer {token}"
        if door == "flip":
            return await c.post(f"/api/portal/purchase-orders/{po_id}/flip")
        path = "invoices" if door == "submit" else f"invoices/{invoice_id}/resubmit"
        return await c.post(f"/api/portal/{path}", files={"file": file})


async def _bill_count(mk):
    async with mk() as s:
        return await s.scalar(select(func.count()).select_from(Invoice))


def _portal_writes(monkeypatch):
    """Every file stored and audit action sent by a portal door: neither is
    undone by a rollback, so an attempt that stops to ask must have made none."""
    from app.api import portal as portal_api
    from app.services import workflow_engine, workflow_experiments_runtime

    writes: list[str] = []
    upload, dispatch = portal_api.upload_invoice_file, portal_api.dispatch_audit

    async def _upload(*args, **kwargs):
        writes.append("file")
        return await upload(*args, **kwargs)

    async def _dispatch(db, **kwargs):
        writes.append(kwargs["action"])
        return await dispatch(db, **kwargs)

    batch = workflow_experiments_runtime.dispatch_audit_batch

    async def _dispatch_batch(db, *, organization_id, events):
        writes.extend(event.action for event in events)
        return await batch(db, organization_id=organization_id, events=events)

    monkeypatch.setattr(portal_api, "upload_invoice_file", _upload)
    # The door's own audit rows, and those of the transitions it makes.
    monkeypatch.setattr(portal_api, "dispatch_audit", _dispatch)
    monkeypatch.setattr(workflow_engine, "dispatch_audit", _dispatch)
    # An experiment arm's rows go through the batch call (decisions §966).
    monkeypatch.setattr(workflow_experiments_runtime, "dispatch_audit_batch", _dispatch_batch)
    return writes


@pytest.mark.parametrize("door", PORTAL_DOORS)
async def test_a_portal_door_has_written_nothing_while_it_asks(realdb, monkeypatch, door):
    mk, invoice_id, po_id, token = await _portal_setup(realdb)
    bills = await _bill_count(mk)
    writes = _portal_writes(monkeypatch)
    free: list[str] = []

    async def probe(name):
        await _assert_nothing_held(mk, invoice_id)
        assert await _bill_count(mk) == bills
        assert (await _invoice(mk, invoice_id)).status == InvoiceStatus.rejected
        assert writes == []
        free.append(name)

    async def while_rate(_n):
        await probe("rate")

    async def while_model(_n):
        await probe("model")

    asked = _provider(monkeypatch, during=while_rate)
    fake = _model(monkeypatch, FLAGGED, during=while_model)

    resp = await _portal_act(realdb, door, invoice_id, po_id, token)
    assert resp.status_code == 202, resp.text

    # A submitted file has no currency until somebody reads it, so no rate.
    assert free == (["model"] if door == "submit" else ["rate", "model"])
    assert asked == ([] if door == "submit" else [("EUR", "USD")])
    assert len(fake.calls) == 1
    assert writes.count("file") == (0 if door == "flip" else 1)
    assert writes.count(_PORTAL_ACTIONS[door]) == 1
    assert await _bill_count(mk) == bills + (0 if door == "resubmit" else 1)
    saved = await _invoice(mk, resp.json()["id"])
    [hold] = await _holds(mk, saved.id)
    assert (hold.status, hold.exception_type) == ("open", "fraud_flag")
    if door != "submit":
        # On a flip this also pins the workspace's own settings being used: its
        # reporting currency and its fraud rule (decisions §976).
        assert saved.reporting_amount == (saved.amount * RATES["EUR"]).quantize(Decimal("0.01"))


@pytest.mark.parametrize("door", ["submit", "flip"])
async def test_a_portal_door_assigns_an_experiment_arm_once(realdb, monkeypatch, door):
    """Giving the new bill its workflow audits the arm a running experiment
    puts it in, so that too waits for the attempt that saves."""
    from app.api import portal as portal_api
    from tests.test_workflow_experiments import _payload, _seed_definition

    mk, invoice_id, po_id, token = await _portal_setup(realdb)
    definition_id, _ = await _seed_definition(mk, realdb.info("a").org_id)
    async with realdb.client(key="a", role="admin") as c:
        made = await c.post("/api/experiments", json=_payload(definition_id))
        started = await c.post(f"/api/experiments/{made.json()['id']}/start")
        assert started.status_code == 200, started.text

    async def _off(*_args, **_kwargs):
        return False

    monkeypatch.setattr(portal_api, "is_step_enabled", _off)
    writes = _portal_writes(monkeypatch)
    during_ask: list[list[str]] = []

    async def during(_n):
        during_ask.append(list(writes))

    _provider(monkeypatch)
    _model(monkeypatch, CLEAN, during=during)
    resp = await _portal_act(realdb, door, invoice_id, po_id, token)
    assert resp.status_code == 202, resp.text
    assert during_ask == [[]]
    assert writes.count("invoice.experiment_assigned") == 1


@pytest.mark.parametrize("door", ["submit", "resubmit"])
async def test_a_file_the_portal_refuses_asks_nothing(realdb, monkeypatch, door):
    mk, invoice_id, po_id, token = await _portal_setup(realdb)
    bills = await _bill_count(mk)
    asked, fake = _provider(monkeypatch), _model(monkeypatch, CLEAN)
    resp = await _portal_act(
        realdb, door, invoice_id, po_id, token, file=("x.exe", b"MZ", "application/x-msdownload")
    )
    assert resp.status_code == 400, resp.text
    assert (asked, fake.calls) == ([], [])
    assert await _bill_count(mk) == bills
    assert (await _invoice(mk, invoice_id)).status == InvoiceStatus.rejected


async def test_a_flip_replayed_asks_nothing_and_returns_the_same_bill(realdb, monkeypatch):
    mk, invoice_id, po_id, token = await _portal_setup(realdb)
    asked, fake = _provider(monkeypatch), _model(monkeypatch, CLEAN)
    first = await _portal_act(realdb, "flip", invoice_id, po_id, token)
    second = await _portal_act(realdb, "flip", invoice_id, po_id, token)
    assert (first.status_code, second.status_code) == (202, 202), second.text
    assert first.json()["id"] == second.json()["id"]
    assert len(asked) == 1
    assert len(fake.calls) == 1


@pytest.mark.parametrize("door", PORTAL_DOORS)
async def test_a_portal_door_whose_history_keeps_changing_saves_nothing(realdb, monkeypatch, door):
    mk, invoice_id, po_id, token = await _portal_setup(realdb, currency="USD")
    bills = await _bill_count(mk)
    writes = _portal_writes(monkeypatch)
    async with mk() as s:
        approved_id = await s.scalar(select(Invoice.id).where(Invoice.invoice_number == "OLD-1"))

    async def during(n):
        await _set(mk, approved_id, amount=Decimal(1000 + n))

    limit = outside_answers.OUTSIDE_ASK_ATTEMPTS
    fake = _model(monkeypatch, *[CLEAN] * (limit + 1), during=during)
    resp = await _portal_act(realdb, door, invoice_id, po_id, token)
    assert resp.status_code == 503, resp.text
    assert resp.json()["detail"]["code"] == "invoice_checks_unsettled"
    assert len(fake.calls) == limit
    assert writes == []
    assert await _bill_count(mk) == bills
    assert (await _invoice(mk, invoice_id)).status == InvoiceStatus.rejected

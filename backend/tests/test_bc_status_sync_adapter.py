"""Business Central's bills sync back (decisions §1027).

The adapter runs against tools/fake-erp in-process, whose vendor ledger follows
Microsoft's Analytics API reference and BC's published AL source. Nothing here
has run against a real Business Central company.

Then the service half on real rows: the sweep records, flags or leaves an
invoice by the same table as the other ERPs, and FeohLedger never pays one of
these bills itself, because it could not record the payment in BC.
"""

from __future__ import annotations

import uuid
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal

import httpx
import pytest
from sqlalchemy import select

from app.config import settings
from app.models.exception import Exception as APException
from app.models.invoice import Invoice, InvoiceStatus
from app.models.organization import Organization
from app.models.payment import Payment
from app.models.workflow import WorkflowDefinition, WorkflowInstance
from app.services import erp_status_sync
from app.services.erp_adapters import dynamics_365_bc as bc
from app.services.erp_adapters.base import (
    ErpBillState,
    ErpListingIncomplete,
    InvoicePayload,
)
from app.services.erp_adapters.dynamics_365_bc import (
    BusinessCentralAdapter,
    BusinessCentralStatusReadError,
)
from app.services.payment_runs import RETRY_SAFE, classify_payment_failure
from tests.fake_erp_module import load_fake_erp

VENDOR = "5d115c9c-44e3-ea11-bb43-000d3a2feca1"
ACCOUNT = "a6100000-0000-0000-0000-000000006100"
_REAL_ASYNC_CLIENT = httpx.AsyncClient
CONFIG = {
    "type": "dynamics_365_bc",
    "integration_method": "direct",
    "tenant_id": "tid",
    "client_id": "cid",
    "environment": "sandbox",
    "company_id": "fake-co",
    "dynamics_365_bc_status_sync": "on",
}


@pytest.fixture
def fake(monkeypatch):
    module = load_fake_erp()
    module.STATE = module._fresh_state()
    monkeypatch.setattr(settings, "erp_d365_api_base", "http://fake-erp.test/d365")
    monkeypatch.setattr(settings, "erp_d365_token_url", "http://fake-erp.test/d365/oauth2/token")
    transport = httpx.ASGITransport(app=module.app)
    module.calls = []

    async def record(request):
        module.calls.append((request.method, request.url.path))

    def client(*args, **kwargs):
        if "transport" in kwargs:  # the test's own client onto our API
            return _REAL_ASYNC_CLIENT(*args, **kwargs)
        kwargs["transport"] = transport
        kwargs["event_hooks"] = {"request": [record]}
        return _REAL_ASYNC_CLIENT(*args, **kwargs)

    monkeypatch.setattr(bc.httpx, "AsyncClient", client)
    return module


def _adapter() -> BusinessCentralAdapter:
    return BusinessCentralAdapter({**CONFIG, "client_secret": "sec"})


async def _push(amount: str = "250.00", currency: str = "USD") -> str:
    result = await _adapter().post_invoice(
        InvoicePayload(
            correlation_id=str(uuid.uuid4()),
            invoice_number=f"INV-{uuid.uuid4().hex[:8]}",
            vendor_name="Fake BC Vendor A",
            amount=Decimal(amount),
            currency=currency,
            invoice_date=date(2026, 1, 1),
            due_date=date(2026, 1, 31),
            vendor_erp_id=VENDOR,
            gl_account_erp_id=ACCOUNT,
            description="Office supplies",
        )
    )
    assert result.success, result.message
    return result.erp_document_id


async def _apply(fake, bill: str, amount: str, **extra) -> int:
    done = await fake.d365_apply({"id": bill, "amount": amount, "posted": "2026-02-03", **extra})
    return done["entry"]


# --- what the report says ---------------------------------------------------


async def test_an_untouched_bill_is_open(fake):
    report = await _adapter().bill_report(await _push())
    assert report.state is ErpBillState.open
    assert report.match_by_reference is True
    assert report.reduced_outside is False and report.paid_amount is None


async def test_a_bill_paid_in_full_states_the_cash_date_and_payment(fake):
    bill = await _push("250.10")
    entry = await _apply(fake, bill, "250.10")
    report = await _adapter().bill_report(bill)
    assert report.state is ErpBillState.paid
    assert (report.paid_amount, report.paid_currency) == (Decimal("250.10"), "USD")
    assert isinstance(report.paid_amount, Decimal)
    assert report.paid_on == date(2026, 2, 3)
    assert report.external_payment_ids == (str(entry),)
    assert report.reduced_outside and not report.settled_by_credit
    assert report.paid_only_by_us is False


async def test_a_part_paid_bill_is_not_read_as_open(fake):
    """BC's own status still says `Open`: the double payment §546 refused."""
    bill = await _push()
    await _apply(fake, bill, "100.05")
    assert fake.STATE["d365_invoices"][bill]["status"] == "Open"
    report = await _adapter().bill_report(bill)
    assert report.state is ErpBillState.partially_paid
    assert report.reduced_outside and report.reduced_outside_amount == Decimal("100.05")
    assert report.paid_amount is None


async def test_two_part_payments_that_settle_a_bill_are_its_cash(fake):
    bill = await _push()
    await _apply(fake, bill, "100.05")
    await _apply(fake, bill, "149.95", posted="2026-02-20")
    report = await _adapter().bill_report(bill)
    assert report.state is ErpBillState.paid and not report.settled_by_credit
    assert report.paid_amount == Decimal("250.00") and report.paid_on == date(2026, 2, 20)
    assert len(report.external_payment_ids) == 2


@pytest.mark.parametrize("doc_type", ["Credit Memo", " ", "Refund"])
async def test_a_bill_closed_by_anything_but_a_payment_is_not_cash(fake, doc_type):
    bill = await _push()
    await _apply(fake, bill, "250.00", document_type=doc_type)
    report = await _adapter().bill_report(bill)
    assert fake.STATE["d365_invoices"][bill]["status"] == "Paid"
    assert report.state is ErpBillState.paid and report.settled_by_credit
    assert report.paid_amount is None and report.external_payment_ids == ()


async def test_part_cash_part_credit_is_not_booked_as_cash(fake):
    bill = await _push()
    await _apply(fake, bill, "200.00")
    await _apply(fake, bill, "50.00", document_type="Credit Memo")
    report = await _adapter().bill_report(bill)
    assert report.settled_by_credit and report.paid_amount is None


async def test_a_discount_taken_in_bc_is_not_cash(fake):
    bill = await _push()
    await _apply(fake, bill, "245.00", discount="5.00")
    report = await _adapter().bill_report(bill)
    assert report.state is ErpBillState.paid
    assert report.settled_by_credit and report.paid_amount is None


@pytest.mark.parametrize(("doc_type", "credit"), [("Payment", False), ("Credit Memo", True)])
async def test_an_application_made_from_the_invoice_names_the_other_side(fake, doc_type, credit):
    """Apply Entries opened on the invoice: its own rows carry the invoice's
    type and number, so what paid it is only on the other side's rows."""
    bill = await _push()
    await _apply(fake, bill, "250.00", document_type=doc_type, from_invoice=True)
    report = await _adapter().bill_report(bill)
    assert report.state is ErpBillState.paid
    assert report.settled_by_credit is credit
    assert report.paid_amount == (None if credit else Decimal("250.00"))


async def test_an_unapplied_payment_leaves_the_bill_open_again(fake):
    bill = await _push()
    entry = await _apply(fake, bill, "250.00")
    await fake.d365_unapply({"id": bill, "entry": entry})
    assert (await _adapter().bill_report(bill)).state is ErpBillState.open
    # Paid again by another payment: the undone one is not counted.
    second = await _apply(fake, bill, "250.00")
    report = await _adapter().bill_report(bill)
    assert report.paid_amount == Decimal("250.00")
    assert report.external_payment_ids == (str(second),)


async def _foreign_bill(fake) -> str:
    """250 EUR booked at 1.10: 275 USD in the ledger."""
    bill = await _push(currency="EUR")
    fake.STATE.pop("d365_ledger")
    record = fake.STATE["d365_invoices"][bill]
    record["fakeRate"] = "1.10"
    fake._d365_book_invoice(record)
    return bill


async def test_an_applied_entry_the_ledger_hides_is_never_assumed_cash(fake):
    """Applied from the invoice to a payment and a credit memo, and the credit
    memo's rows are outside the company's Power BI dates. What is visible is
    only payments, but it does not account for all that was taken off."""
    bill = await _foreign_bill(fake)
    await _apply(fake, bill, "165.00", from_invoice=True)
    credit = await _apply(fake, bill, "110.00", document_type="Credit Memo", from_invoice=True)
    ledger = fake._d365_ledger()
    ledger["rows"] = [r for r in ledger["rows"] if r["vle"] != credit]
    report = await _adapter().bill_report(bill)
    assert report.state is ErpBillState.paid
    assert report.settled_by_credit and report.paid_amount is None


async def test_a_foreign_bill_states_its_own_currency_never_the_ledgers(fake):
    """The Analytics API states local currency only: the cash is 250 EUR, not
    275 USD, and a part payment states no figure."""
    bill = await _foreign_bill(fake)
    assert (await _adapter().bill_report(bill)).state is ErpBillState.open
    await _apply(fake, bill, "110.00")
    part = await _adapter().bill_report(bill)
    assert part.state is ErpBillState.partially_paid
    assert part.reduced_outside and part.reduced_outside_amount is None
    await _apply(fake, bill, "165.00")
    paid = await _adapter().bill_report(bill)
    assert (paid.paid_amount, paid.paid_currency) == (Decimal("250.00"), "EUR")


async def test_a_cancelled_bill_is_deleted(fake):
    bill = await _push()
    fake.STATE["d365_invoices"][bill]["status"] = "Canceled"
    assert (await _adapter().bill_report(bill)).state is ErpBillState.deleted


@pytest.mark.parametrize(
    "spoil",
    ["status_ahead", "hidden_ledger", "total_edited", "draft", "corrective", "missing"],
)
async def test_what_does_not_plainly_agree_is_unknown(fake, spoil):
    """The ledger replica can lag, and the Power BI setup can hide entries."""
    bill = await _push()
    record = fake.STATE["d365_invoices"][bill]
    if spoil == "status_ahead":
        record["status"] = "Paid"
    elif spoil == "hidden_ledger":
        fake.STATE.pop("d365_ledger")
    elif spoil == "total_edited":
        record["totalAmountIncludingTax"] = 249.99
    elif spoil == "missing":
        del fake.STATE["d365_invoices"][bill]
    else:
        record["status"] = spoil.capitalize()
    report = await _adapter().bill_report(bill)
    assert report.state is ErpBillState.unknown and report.paid_amount is None


async def test_another_vendors_document_with_the_same_number_is_not_the_bill(fake):
    bill = await _push()
    number = fake.STATE["d365_invoices"][bill]["number"]
    fake._d365_entry("Invoice", number, "V0999", Decimal("-9"), "2026-01-01")
    fake._d365_entry("Payment", number, "V0001", Decimal("9"), "2026-01-01")
    assert (await _adapter().bill_report(bill)).state is ErpBillState.open


async def test_a_ledger_that_cannot_be_read_raises(fake, monkeypatch):
    """No permission on the Analytics API: never `open`, never `unknown`."""
    bill = await _push()

    def refuse(*_args, **_kwargs):
        raise fake._d365_error(403, "Authorization", "no permission")

    monkeypatch.setattr(fake, "_d365_page", refuse)
    with pytest.raises(BusinessCentralStatusReadError):
        await _adapter().bill_report(bill)
    with pytest.raises(BusinessCentralStatusReadError):
        await _adapter().changed_bills(datetime.now(UTC))


async def test_an_id_that_is_not_one_is_never_sent(fake):
    with pytest.raises(BusinessCentralStatusReadError):
        await _adapter().bill_report("x)/evil?")
    assert fake.calls == []


async def test_the_change_query_sees_a_paid_bill_but_not_a_part_paid_one(fake):
    """Why every pass also reads the payable bills (`change_query_complete`)."""
    part, paid = await _push(), await _push()
    for bill in (part, paid):
        fake.STATE["d365_invoices"][bill]["lastModifiedDateTime"] = "2026-01-01T00:00:00Z"
    await _apply(fake, part, "10.00")
    await _apply(fake, paid, "250.00")
    since = datetime.now(UTC) - timedelta(minutes=5)
    assert await _adapter().changed_bills(since) == [paid]
    assert BusinessCentralAdapter.change_query_complete is False


async def test_a_change_list_too_long_to_read_is_truncated_not_partial(fake, monkeypatch):
    await _push()
    monkeypatch.setattr(bc, "sync_listing_pages", lambda _size: 0)
    with pytest.raises(ErpListingIncomplete):
        await _adapter().changed_bills(datetime.now(UTC))


# --- the sweep and the dispatch check, on real rows -------------------------


async def _tenant(realdb, **overrides) -> str:
    """Tenant `a` on Business Central; returns the realm its pushes record."""
    from app.services.erp_link_realm import connection_realm

    erp = {**CONFIG, **overrides}
    async with realdb.control_sessionmaker()() as s:
        org = await s.get(Organization, realdb.info("a").org_id)
        kept = {k: v for k, v in (org.settings or {}).items() if k != "erp_status_sync"}
        org.settings = {**kept, "erp": erp}
        await s.commit()
    await realdb.store_provider_secrets("a", "erp", {"client_secret": "sec"})
    return connection_realm(erp)


async def _invoice_for(realdb, bill: str, realm: str, amount: str = "250.00") -> uuid.UUID:
    org_id = realdb.info("a").org_id
    async with realdb.sessionmaker("a")() as s:
        from app.models.vendor import Vendor

        vendor = Vendor(organization_id=org_id, name=f"BC Vendor {uuid.uuid4().hex[:6]}")
        defn = WorkflowDefinition(organization_id=org_id, name="d", steps_config={"steps": []})
        s.add_all([vendor, defn])
        await s.flush()
        inv = Invoice(
            organization_id=org_id,
            correlation_id=uuid.uuid4(),
            invoice_number=f"BC-{uuid.uuid4().hex[:8]}",
            vendor_name=vendor.name,
            vendor_id=vendor.id,
            amount=Decimal(amount),
            currency="USD",
            status=InvoiceStatus.posted_in_erp,
        )
        s.add(inv)
        await s.flush()
        s.add(
            WorkflowInstance(
                correlation_id=inv.correlation_id,
                definition_id=defn.id,
                invoice_id=inv.id,
                state="completed",
                state_data={"erp_reference": bill, "erp_realm": realm},
            )
        )
        await s.commit()
        return inv.id


async def _rows(realdb, invoice_id):
    """The invoice's status, its payments and its open exception types."""
    async with realdb.sessionmaker("a")() as s:
        inv = await s.get(Invoice, invoice_id)
        payments = await s.execute(select(Payment).where(Payment.invoice_id == invoice_id))
        flags = await s.execute(
            select(APException.exception_type).where(
                APException.invoice_id == invoice_id, APException.status == "open"
            )
        )
        return inv.status, list(payments.scalars()), list(flags.scalars())


async def test_the_sweep_records_a_paid_bill_once_and_flags_a_part_paid_one(
    realdb, fake, monkeypatch
):
    realm = await _tenant(realdb)
    paid, part = await _push(), await _push()
    paid_inv = await _invoice_for(realdb, paid, realm)
    part_inv = await _invoice_for(realdb, part, realm)
    monkeypatch.setattr(settings, "erp_status_sync_enabled", True)

    first = await erp_status_sync.run_status_sync_once()
    assert first.failures == 0 and first.invoices_changed == 0

    await _apply(fake, paid, "250.00")
    await _apply(fake, part, "100.00")
    # A part payment moves nothing the change query can see, and there is a
    # mark by now: only reading the payable bills back finds it.
    second = await erp_status_sync.run_status_sync_once()
    assert second.failures == 0 and second.invoices_changed == 2

    status, payments, flags = await _rows(realdb, paid_inv)
    assert status == InvoiceStatus.paid and flags == []
    (payment,) = payments
    assert payment.amount == Decimal("250.00") and payment.provider == "external"
    status, payments, flags = await _rows(realdb, part_inv)
    assert status == InvoiceStatus.posted_in_erp and payments == []
    assert flags == ["payment_reconciliation"]

    third = await erp_status_sync.run_status_sync_once()
    assert third.failures == 0 and third.invoices_changed == 0
    assert len((await _rows(realdb, paid_inv))[1]) == 1
    assert (await _rows(realdb, part_inv))[2] == ["payment_reconciliation"]


async def test_cash_that_is_not_what_is_owed_here_is_flagged_not_booked(realdb, fake, monkeypatch):
    realm = await _tenant(realdb)
    bill = await _push("250.00")
    inv = await _invoice_for(realdb, bill, realm, amount="240.00")
    await _apply(fake, bill, "250.00")
    monkeypatch.setattr(settings, "erp_status_sync_enabled", True)
    await erp_status_sync.run_status_sync_once()
    status, payments, flags = await _rows(realdb, inv)
    assert status == InvoiceStatus.posted_in_erp and payments == []
    assert flags == ["payment_reconciliation"]


async def test_a_bill_pushed_to_another_company_is_left_alone(realdb, fake, monkeypatch):
    await _tenant(realdb)
    bill = await _push()
    inv = await _invoice_for(realdb, bill, "dynamics_365_bc:|tid|production|other-co")
    await _apply(fake, bill, "250.00")
    monkeypatch.setattr(settings, "erp_status_sync_enabled", True)
    result = await erp_status_sync.run_status_sync_once()
    assert result.failures == 0
    assert await _rows(realdb, inv) == (InvoiceStatus.posted_in_erp, [], [])


async def test_without_the_opt_in_nothing_is_read(realdb, fake, monkeypatch):
    realm = await _tenant(realdb, dynamics_365_bc_status_sync="off")
    bill = await _push()
    inv = await _invoice_for(realdb, bill, realm)
    await _apply(fake, bill, "250.00")
    fake.calls.clear()
    monkeypatch.setattr(settings, "erp_status_sync_enabled", True)
    await erp_status_sync.run_status_sync_once()
    assert fake.calls == []
    assert (await _rows(realdb, inv))[0] == InvoiceStatus.posted_in_erp
    assert erp_status_sync.status_sync_active({**CONFIG}) is True
    assert (
        erp_status_sync.status_sync_active({**CONFIG, "dynamics_365_bc_status_sync": "off"})
        is False
    )


async def test_feohledger_never_pays_a_business_central_bill(realdb, fake, monkeypatch):
    """The bill is open and unpaid in BC, and is still refused: our payment
    could not be recorded there, so BC would pay it again."""
    realm = await _tenant(realdb)
    inv = await _invoice_for(realdb, await _push(), realm)
    monkeypatch.setattr(settings, "erp_status_sync_enabled", True)
    async with realdb.client(key="a", role="admin") as c:
        run = await c.post(
            "/api/payments/runs", json={"items": [{"invoice_id": str(inv), "method": "ach"}]}
        )
    assert run.status_code == 201, run.text
    fake.calls.clear()
    async with realdb.client(key="a", role="ap_manager") as c:
        done = await c.post(f"/api/payments/runs/{run.json()['id']}/execute")
    assert done.status_code == 200, done.text
    assert done.json()["payments_completed"] == 0
    _status, (payment,), flags = await _rows(realdb, inv)
    assert payment.status == "failed"
    assert payment.failure_reason == erp_status_sync.ERP_BILL_PAY_IN_ERP
    assert payment.provider_payment_id is None
    assert flags == [] and fake.calls == []
    assert (
        classify_payment_failure(failure_reason=payment.failure_reason, provider_payment_id=None)
        == RETRY_SAFE
    )


async def test_a_nacha_export_says_to_pay_the_bill_in_the_erp(realdb, fake, monkeypatch):
    """Not "stage it again": a new run would be refused the same way."""
    from tests.test_nacha import NACHA_CFG, _business_day, _seed_run, _settings

    info = realdb.info("a")
    await _settings(realdb, info.org_id, {"mode": "record_only", "nacha": NACHA_CFG})
    realm = await _tenant(realdb)
    run_id, inv_id = await _seed_run(realdb, initiated_by=info.users["ap_manager"])
    async with realdb.sessionmaker("a")() as s:
        (await s.get(Invoice, inv_id)).status = InvoiceStatus.posted_in_erp
        defn = WorkflowDefinition(organization_id=info.org_id, name="d", steps_config={"steps": []})
        s.add(defn)
        await s.flush()
        s.add(
            WorkflowInstance(
                definition_id=defn.id,
                invoice_id=inv_id,
                state="completed",
                state_data={"erp_reference": "d365-inv-1", "erp_realm": realm},
            )
        )
        await s.commit()
    monkeypatch.setattr(settings, "erp_status_sync_enabled", True)
    async with realdb.client(key="a", role="admin") as c:
        resp = await c.get(
            f"/api/payments/runs/{run_id}/nacha",
            params={"effective_date": _business_day(2).isoformat()},
        )
    assert resp.status_code == 409, resp.text
    assert "erp_bill_pay_in_erp" in resp.text and "pay it there" in resp.text
    assert "stage it again" not in resp.text and fake.calls == []


async def test_no_card_is_minted_for_a_business_central_bill(realdb, fake, monkeypatch):
    from app.models.virtual_card import VirtualCard
    from tests.test_card_generate_gates import _enable_cards

    await _enable_cards(realdb, org_id=realdb.info("a").org_id)
    realm = await _tenant(realdb)
    inv = await _invoice_for(realdb, "d365-inv-1", realm)
    monkeypatch.setattr(settings, "erp_status_sync_enabled", True)
    async with realdb.client(key="a", role="admin") as c:
        resp = await c.post("/api/cards/generate", json={"invoice_ids": [str(inv)]})
    assert resp.status_code == 201, resp.text
    assert resp.json()["total"] == 0
    assert "erp_bill_pay_in_erp" in resp.text
    async with realdb.sessionmaker("a")() as s:
        assert (await s.execute(select(VirtualCard))).first() is None

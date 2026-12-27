"""Xero status sync-back and payment write-back, adapter half (decisions §386):
`bill_report`, `changed_bills`, `post_payment`, `void_payment`.

HTTP goes through a `httpx.MockTransport` in front of a small stateful Xero,
patched in as the adapter's `oauth_client`, so every request the adapter makes
is a real `httpx.Request` and every answer a real JSON body parsed by the
adapter's Decimal-preserving reader.

The double holds bills and payments in the shapes Xero's Accounting API
documents (Xero-OpenAPI `xero_accounting.yaml`): a bill lists its live payments
as `{PaymentID, Date, Amount, Reference}` with `Date` as `/Date(<ms>+0000)/`;
`AmountPaid` is the sum of those payments; credit notes, overpayments and
prepayments land in `AmountCredited` and never among the payments; a deleted
payment leaves the bill's list but stays readable from `/Payments` as
`Status: DELETED`.
"""

from __future__ import annotations

import asyncio
import json
import re
from datetime import UTC, date, datetime
from decimal import Decimal
from unittest.mock import AsyncMock, patch

import httpx
import pytest

from app.services.erp_adapters.base import (
    BILL_NOT_IN_ERP,
    BILL_PAYMENT_VOIDED,
    PAYMENT_ACCOUNT_NOT_MAPPED,
    PAYMENT_EXCEEDS_BALANCE,
    PAYMENTS_SCOPE_MISSING,
    DiscountCreditPayload,
    ErpBillState,
    ErpListingIncomplete,
    ErpScopeMissing,
    PaymentPayload,
)
from app.services.erp_adapters.dispatcher import get_erp_adapter, status_sync_adapter_keys
from app.services.erp_adapters.xero import (
    CURRENCY_MISMATCH,
    XeroAdapter,
    XeroRequestError,
    report_from_bill,
)

TENANT = "xero-tenant-0001"
CONFIG = {
    "type": "xero",
    "integration_method": "direct",
    "oauth": {"provider": "xero", "external_tenant_id": TENANT},
}
BILL = "8a5b2d4e-1111-4c3d-9e8f-000000000501"
PAYMENT_ID = "0d4c1f7a-2b1e-4c55-8f0a-9e3b6a2d7c41"
BANK = "acc-bank-090"
CARD = "acc-card-800"


def _ms(day: date) -> str:
    epoch = datetime(day.year, day.month, day.day, tzinfo=UTC).timestamp()
    return f"/Date({int(epoch * 1000)}+0000)/"


class _Xero:
    """A Xero organisation holding ACCPAY bills and their payments."""

    def __init__(self):
        self.bills: dict[str, dict] = {}
        self.payments: dict[str, dict] = {}
        self.replays: dict[str, dict] = {}
        self.accounts = {BANK: "BANK", CARD: "CREDITCARD"}
        self.requests: list[httpx.Request] = []
        self.answers: dict[tuple[str, str], httpx.Response] = {}
        self.extra_changed: list[dict] = []
        self.lose_next_put = False
        self.next_id = 1
        self.credit_notes: dict[str, dict] = {}
        self.fail_allocation = False
        # Xero's `where` on CreditNoteNumber is unconfirmed (§577): when set,
        # the number lookup finds nothing even though the note stands.
        self.number_lookup_blind = False

    # -- state ---------------------------------------------------------------

    def bill(self, bill_id=BILL, total="250.00", status="AUTHORISED", currency="ZAR"):
        self.bills[bill_id] = {
            "InvoiceID": bill_id,
            "Type": "ACCPAY",
            "InvoiceNumber": "SUP-1",
            "Status": status,
            "CurrencyCode": currency,
            "Total": Decimal(total),
            "AmountDue": Decimal(total),
            "AmountPaid": Decimal("0"),
            "AmountCredited": Decimal("0"),
            "Payments": [],
            "CreditNotes": [],
        }
        return self.bills[bill_id]

    def _settle(self, bill: dict) -> None:
        bill["AmountDue"] = bill["Total"] - bill["AmountPaid"] - bill["AmountCredited"]
        if bill["Status"] in ("AUTHORISED", "PAID"):
            bill["Status"] = "PAID" if bill["AmountDue"] == 0 else "AUTHORISED"

    def pay(self, bill_id, amount, *, reference="", account=BANK, day=date(2026, 10, 2)):
        pid = f"pay-{self.next_id}"
        self.next_id += 1
        self.payments[pid] = {
            "PaymentID": pid,
            "Date": _ms(day),
            "Amount": Decimal(amount),
            "Reference": reference,
            "Status": "AUTHORISED",
            "PaymentType": "ACCPAYPAYMENT",
            "Account": {"AccountID": account},
            "Invoice": {"InvoiceID": bill_id, "Type": "ACCPAY"},
        }
        bill = self.bills[bill_id]
        bill["Payments"].append(
            {"PaymentID": pid, "Date": _ms(day), "Amount": Decimal(amount), "Reference": reference}
        )
        bill["AmountPaid"] += Decimal(amount)
        self._settle(bill)
        return pid

    def credit(self, bill_id, amount):
        bill = self.bills[bill_id]
        bill["CreditNotes"].append({"CreditNoteID": f"cn-{len(bill['CreditNotes']) + 1}"})
        bill["AmountCredited"] += Decimal(amount)
        self._settle(bill)

    def delete_payment(self, pid):
        record = self.payments[pid]
        record["Status"] = "DELETED"
        bill = self.bills[record["Invoice"]["InvoiceID"]]
        bill["Payments"] = [p for p in bill["Payments"] if p["PaymentID"] != pid]
        bill["AmountPaid"] -= record["Amount"]
        self._settle(bill)

    # -- HTTP ----------------------------------------------------------------

    @staticmethod
    def _json(status: int, body: dict) -> httpx.Response:
        def default(value):
            if isinstance(value, Decimal):
                return float(value)
            raise TypeError(value)

        return httpx.Response(status, content=json.dumps(body, default=default).encode())

    def handle(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        assert request.headers["Xero-Tenant-Id"] == TENANT
        path = request.url.path.split("/api.xro/2.0/", 1)[1]
        canned = self.answers.get((request.method, path.split("/")[0]))
        if canned is not None:
            return canned
        q = request.url.params
        if request.method == "GET" and path.startswith("Invoices/"):
            bill = self.bills.get(path.split("/", 1)[1])
            return self._json(200, {"Invoices": [bill]}) if bill else self._json(404, {})
        if request.method == "GET" and path == "Invoices":
            rows = [{"InvoiceID": b} for b in self.bills] + [
                r for r in self.extra_changed if "InvoiceID" in r
            ]
            return self._json(200, {"Invoices": self._page(q, rows)})
        if request.method == "GET" and path == "Payments":
            rows = list(self.payments.values())
            for field, value in re.findall(
                r'(Reference|PaymentType)=="([^"]*)"', q.get("where", "")
            ):
                rows = [r for r in rows if str(r.get(field)) == value]
            return self._json(200, {"Payments": self._page(q, rows)})
        if request.method == "GET" and path.startswith("Payments/"):
            record = self.payments.get(path.split("/", 1)[1])
            return self._json(200, {"Payments": [record]}) if record else self._json(404, {})
        if request.method == "GET" and path.startswith("Accounts/"):
            kind = self.accounts.get(path.split("/", 1)[1])
            return self._json(200, {"Accounts": [{"Type": kind}]}) if kind else self._json(404, {})
        if request.method == "PUT" and path == "Payments":
            key = request.headers.get("Idempotency-Key")
            if key in self.replays:
                return self._json(200, self.replays[key])
            [item] = json.loads(request.content, parse_float=Decimal)["Payments"]
            bill = self.bills[item["Invoice"]["InvoiceID"]]
            if Decimal(str(item["Amount"])) > bill["AmountDue"]:
                return self._json(400, {"Message": "Payment amount exceeds the amount outstanding"})
            pid = self.pay(
                bill["InvoiceID"],
                str(item["Amount"]),
                reference=item["Reference"],
                account=item["Account"]["AccountID"],
                day=date.fromisoformat(item["Date"]),
            )
            answer = {"Payments": [dict(self.payments[pid])]}
            self.replays[key] = answer
            if self.lose_next_put:
                self.lose_next_put = False
                return httpx.Response(504)
            return self._json(200, answer)
        if request.method == "POST" and path.startswith("Payments/"):
            pid = path.split("/", 1)[1]
            assert json.loads(request.content) == {"Status": "DELETED"}
            self.delete_payment(pid)
            return self._json(200, {"Payments": [self.payments[pid]]})
        if "CreditNotes" in path:
            return self._credit_notes(request, path, q)
        raise AssertionError(f"unexpected {request.method} {request.url}")

    # Credit notes (decisions §575), in the shapes Xero documents for an
    # ACCPAYCREDIT and its allocations.
    def _credit_notes(self, request, path, q) -> httpx.Response:
        parts = path.split("/")
        if request.method == "GET" and path == "CreditNotes":
            rows = [] if self.number_lookup_blind else list(self.credit_notes.values())
            for value in re.findall(r'CreditNoteNumber=="([^"]*)"', q.get("where", "")):
                rows = [r for r in rows if r["CreditNoteNumber"] == value]
            return self._json(200, {"CreditNotes": [dict(r, Allocations=[]) for r in rows]})
        if request.method == "GET" and len(parts) == 2:
            note = self.credit_notes.get(parts[1])
            return self._json(200, {"CreditNotes": [note]}) if note else self._json(404, {})
        if request.method == "PUT" and path == "CreditNotes":
            key = request.headers.get("Idempotency-Key")
            if key in self.replays:
                return self._json(200, self.replays[key])
            [item] = json.loads(request.content, parse_float=Decimal)["CreditNotes"]
            assert item["Type"] == "ACCPAYCREDIT" and item["Status"] == "AUTHORISED"
            cid = f"cn-ours-{len(self.credit_notes) + 1}"
            [line] = item["LineItems"]
            self.credit_notes[cid] = {
                **item,
                "CreditNoteID": cid,
                "Total": Decimal(str(line["UnitAmount"])),
                "RemainingCredit": Decimal(str(line["UnitAmount"])),
                "Allocations": [],
            }
            answer = {"CreditNotes": [dict(self.credit_notes[cid])]}
            self.replays[key] = answer
            return self._json(200, answer)
        if request.method == "PUT" and len(parts) == 3 and parts[2] == "Allocations":
            if self.fail_allocation:
                return self._json(400, {"Type": "ValidationException"})
            note = self.credit_notes[parts[1]]
            [item] = json.loads(request.content, parse_float=Decimal)["Allocations"]
            amount = Decimal(str(item["Amount"]))
            bill = self.bills[item["Invoice"]["InvoiceID"]]
            if amount > bill["AmountDue"] or amount > note["RemainingCredit"]:
                return self._json(400, {"Type": "ValidationException"})
            aid = f"alloc-{len(note['Allocations']) + 1}"
            note["Allocations"].append(
                {"AllocationID": aid, "Amount": amount, "Invoice": {"InvoiceID": bill["InvoiceID"]}}
            )
            note["RemainingCredit"] -= amount
            bill["CreditNotes"].append({"CreditNoteID": parts[1]})
            bill["AmountCredited"] += amount
            self._settle(bill)
            return self._json(200, {"Allocations": [note["Allocations"][-1]]})
        if request.method == "DELETE" and len(parts) == 4 and parts[2] == "Allocations":
            note = self.credit_notes[parts[1]]
            [alloc] = [a for a in note["Allocations"] if a["AllocationID"] == parts[3]]
            note["Allocations"].remove(alloc)
            note["RemainingCredit"] += alloc["Amount"]
            bill = self.bills[alloc["Invoice"]["InvoiceID"]]
            bill["AmountCredited"] -= alloc["Amount"]
            self._settle(bill)
            return httpx.Response(204)
        if request.method == "POST" and len(parts) == 2:
            note = self.credit_notes[parts[1]]
            [item] = json.loads(request.content)["CreditNotes"]
            assert item["Status"] == "VOIDED" and not note["Allocations"]
            note["Status"] = "VOIDED"
            return self._json(200, {"CreditNotes": [note]})
        raise AssertionError(f"unexpected {request.method} {request.url}")

    @staticmethod
    def _page(q, rows: list) -> list:
        page, size = int(q.get("page", "1")), int(q.get("pageSize", "100"))
        return rows[(page - 1) * size : page * size]

    def sent(self, method: str, path: str) -> list[httpx.Request]:
        return [r for r in self.requests if r.method == method and r.url.path.endswith(path)]


@pytest.fixture
def xero():
    double = _Xero()

    def client(self, *, timeout):
        return httpx.AsyncClient(transport=httpx.MockTransport(double.handle), timeout=timeout)

    with (
        patch.object(XeroAdapter, "access_token", AsyncMock(return_value="tok-xero")),
        patch.object(XeroAdapter, "oauth_client", client),
    ):
        yield double


def _adapter() -> XeroAdapter:
    return XeroAdapter(CONFIG)


def _payload(**kw) -> PaymentPayload:
    base = dict(
        payment_id=PAYMENT_ID,
        bill_id=BILL,
        amount=Decimal("250.00"),
        currency="ZAR",
        paid_on=date(2026, 10, 3),
        pay_from_account_erp_id=BANK,
    )
    base.update(kw)
    return PaymentPayload(**base)


def _report(xero_double, bill_id=BILL):
    return asyncio.run(_adapter().bill_report(bill_id))


# ---------------------------------------------------------------------------
# the capability
# ---------------------------------------------------------------------------


def test_xero_reports_its_bills_back():
    adapter = get_erp_adapter(CONFIG)
    assert adapter.supports_status_sync is True
    assert "xero" in status_sync_adapter_keys()
    assert "quickbooks_online" in status_sync_adapter_keys()
    # NetSuite (§536) and Business Central (§1027) are candidates whose tenants
    # opt in; an ERP without the capability is not.
    assert "dynamics_365_bc" in status_sync_adapter_keys()
    assert "sage_intacct" not in status_sync_adapter_keys()


def test_the_connection_asks_for_the_payments_scope():
    assert "accounting.payments" in XeroAdapter.oauth_provider.scopes


# ---------------------------------------------------------------------------
# bill_report: paid / part-paid / credited / voided (§303)
# ---------------------------------------------------------------------------


def test_an_open_bill_reads_open_and_is_matched_by_its_id(xero):
    xero.bill()
    report = _report(xero)
    assert report.state is ErpBillState.open
    assert not report.reduced_outside
    # Xero bills carry no marker of ours: the GUID is the match (§386).
    assert report.correlation_id is None and report.match_by_reference is True
    assert report.bill_id == BILL


def test_a_bill_a_person_paid_from_the_bank_is_cash_paid_outside_us(xero):
    xero.bill()
    pid = xero.pay(BILL, "250.00", day=date(2026, 9, 28))
    report = _report(xero)
    assert report.state is ErpBillState.paid
    assert report.reduced_outside and not report.settled_by_credit
    assert report.paid_on == date(2026, 9, 28)
    # A bank account states no rail: "not stated", so 1099-reportable.
    assert report.payment_method is None
    assert report.external_payment_ids == (pid,)
    assert not report.paid_only_by_us


def test_a_bill_paid_from_a_company_card_reads_as_card(xero):
    xero.bill()
    xero.pay(BILL, "250.00", account=CARD)
    report = _report(xero)
    assert report.state is ErpBillState.paid and not report.settled_by_credit
    assert report.payment_method == "card"


def test_a_bank_payment_then_a_card_payment_is_not_all_card(xero):
    """The follow-up's case (decisions §396): the rail was read from the LATEST
    cash payment alone, so a bank payment followed by a card one was booked as
    all card and left off the 1099. Every payment's account is read now, and
    each part carries its own rail and amount."""
    from app.services.payment_methods import RailPart

    xero.bill()
    xero.pay(BILL, "150.00", account=BANK, day=date(2026, 9, 20))
    xero.pay(BILL, "100.00", account=CARD, day=date(2026, 9, 28))
    report = _report(xero)
    assert report.state is ErpBillState.paid and report.paid_amount == Decimal("250.00")
    assert report.payment_method is None
    assert report.payment_parts == (
        RailPart(None, Decimal("150.00")),
        RailPart("card", Decimal("100.00")),
    )
    assert sum(p.amount for p in report.payment_parts) == report.paid_amount


def test_every_payment_on_a_card_account_states_card_reading_the_account_once(xero):
    from app.services.payment_methods import RailPart

    xero.bill()
    xero.pay(BILL, "200.00", account=CARD)
    xero.pay(BILL, "50.00", account=CARD)
    report = _report(xero)
    assert report.payment_method == "card"
    assert report.payment_parts == (
        RailPart("card", Decimal("200.00")),
        RailPart("card", Decimal("50.00")),
    )
    assert len(xero.sent("GET", f"/Accounts/{CARD}")) == 1


def test_one_payment_whose_account_cannot_be_read_is_that_part_not_stated(xero):
    """Best effort per payment: the unreadable one is reportable, the card one
    still a card part, and the parts still sum to the cash figure."""
    from app.services.payment_methods import RailPart

    xero.bill()
    xero.pay(BILL, "150.00", account=CARD)
    unreadable = xero.pay(BILL, "100.00", account=CARD)
    xero.payments[unreadable]["Account"] = {}
    report = _report(xero)
    assert report.payment_method is None
    assert report.payment_parts == (
        RailPart("card", Decimal("150.00")),
        RailPart(None, Decimal("100.00")),
    )


def test_a_part_paid_bill_reads_no_rails(xero):
    """Only a bill paid in full outside us is recorded, so only its rails are
    worth Xero's per-minute allowance."""
    xero.bill()
    xero.pay(BILL, "100.00", account=CARD)
    report = _report(xero)
    assert report.state is ErpBillState.partially_paid
    assert xero.sent("GET", "/Accounts/" + CARD) == []
    assert [r for r in xero.requests if "/Payments/" in r.url.path] == []


def test_a_rate_limited_rail_read_is_not_waited_out(xero, monkeypatch):
    """A rail read never sleeps (it may run under the invoice lock and inside
    the dispatch check's bound): a 429 leaves that payment not stated."""
    slept = AsyncMock()
    monkeypatch.setattr("app.services.erp_adapters.xero.asyncio.sleep", slept)
    xero.bill()
    xero.pay(BILL, "250.00", account=CARD)
    xero.answers[("GET", "Payments")] = httpx.Response(
        429, headers={"Retry-After": "5", "X-Rate-Limit-Problem": "minute"}
    )
    report = _report(xero)
    assert report.state is ErpBillState.paid and report.payment_method is None
    assert [p.method for p in report.payment_parts] == [None]
    slept.assert_not_awaited()


def test_a_connection_without_the_payments_scope_reads_the_rail_as_not_stated(xero):
    xero.bill()
    xero.pay(BILL, "250.00", account=CARD)
    xero.answers[("GET", "Payments")] = httpx.Response(403)
    report = _report(xero)
    assert report.state is ErpBillState.paid
    assert report.payment_method is None


def test_a_part_paid_bill_reads_partially_paid_outside_us(xero):
    xero.bill()
    xero.pay(BILL, "100.00")
    report = _report(xero)
    assert report.state is ErpBillState.partially_paid
    assert report.reduced_outside and not report.settled_by_credit


def test_a_bill_settled_by_a_credit_note_is_not_a_payment(xero):
    """Xero marks it PAID, but no money moved: AmountPaid is 0 and the credit
    is in AmountCredited. Never booked as cash (§303)."""
    xero.bill()
    xero.credit(BILL, "250.00")
    assert xero.bills[BILL]["Status"] == "PAID"
    report = _report(xero)
    assert report.state is ErpBillState.paid
    assert report.reduced_outside and report.settled_by_credit
    assert report.paid_on is None and report.external_payment_ids == ()


def test_a_bill_settled_part_by_cash_part_by_credit_is_settled_by_credit(xero):
    xero.bill()
    xero.pay(BILL, "200.00")
    xero.credit(BILL, "50.00")
    report = _report(xero)
    assert report.state is ErpBillState.paid
    assert report.settled_by_credit


@pytest.mark.parametrize("status", ["VOIDED", "DELETED"])
def test_a_voided_or_deleted_bill_reads_deleted(xero, status):
    xero.bill(status=status)
    assert _report(xero).state is ErpBillState.deleted


def test_a_bill_paid_only_by_our_write_back_is_not_news(xero):
    xero.bill()
    xero.pay(BILL, "250.00", reference=f"FeohLedger payment {PAYMENT_ID}")
    report = _report(xero)
    assert report.state is ErpBillState.paid
    assert report.paid_only_by_us and not report.reduced_outside
    assert report.external_payment_ids == ()


def test_our_write_back_plus_a_persons_payment_is_outside_us(xero):
    xero.bill()
    xero.pay(BILL, "150.00", reference=f"FeohLedger payment {PAYMENT_ID}")
    xero.pay(BILL, "100.00")
    report = _report(xero)
    assert report.state is ErpBillState.paid
    assert report.reduced_outside and not report.settled_by_credit
    assert not report.paid_only_by_us


def test_payments_that_do_not_add_up_read_unknown():
    """The listed payments must account for AmountPaid exactly, or nothing we
    read about who paid can be trusted (unknown: the dispatch check holds)."""
    bill = {
        "InvoiceID": BILL,
        "Type": "ACCPAY",
        "Status": "PAID",
        "Total": Decimal("250"),
        "AmountDue": Decimal("0"),
        "AmountPaid": Decimal("250"),
        "AmountCredited": Decimal("0"),
        "Payments": [],
    }
    assert report_from_bill(bill, BILL).state is ErpBillState.unknown
    assert report_from_bill({**bill, "Type": "ACCREC"}, BILL).state is ErpBillState.unknown


@pytest.mark.parametrize("status_code", [404, 500, 429])
def test_an_unreadable_bill_raises_and_never_reads_gone(xero, status_code):
    xero.answers[("GET", "Invoices")] = httpx.Response(status_code)
    with pytest.raises(XeroRequestError):
        _report(xero)


# ---------------------------------------------------------------------------
# changed_bills (If-Modified-Since)
# ---------------------------------------------------------------------------


def test_changed_bills_reads_bills_and_bill_payments_since_the_mark(xero):
    xero.bill()
    xero.bill("other-bill")
    xero.pay("other-bill", "10.00")
    since = datetime(2026, 10, 20, 6, 0, tzinfo=UTC)
    changed = asyncio.run(_adapter().changed_bills(since))
    assert changed == [BILL, "other-bill"]  # de-duplicated, bills first
    for request in xero.sent("GET", "/Invoices") + xero.sent("GET", "/Payments"):
        assert request.headers["If-Modified-Since"] == "2026-10-20T06:00:00"
        assert request.url.params["pageSize"] == "1000"
    [invoices] = xero.sent("GET", "/Invoices")
    assert invoices.url.params["where"] == 'Type=="ACCPAY"'
    [payments] = xero.sent("GET", "/Payments")
    assert payments.url.params["where"] == 'PaymentType=="ACCPAYPAYMENT"'


def test_changed_bills_pages_past_a_hundred_rows(xero):
    """Xero answering 100 rows a page (ignoring pageSize) must not read as the end."""
    xero.extra_changed = [{"InvoiceID": f"b-{i}"} for i in range(150)]

    def small_pages(q, rows):
        page = int(q.get("page", "1"))
        return rows[(page - 1) * 100 : page * 100]

    xero._page = small_pages
    changed = asyncio.run(_adapter().changed_bills(datetime(2026, 10, 1, tzinfo=UTC)))
    assert len(changed) == 150


def test_changed_bills_past_the_listing_cap_raises_incomplete(xero):
    xero._page = lambda q, rows: [{"InvoiceID": f"b-{q.get('page')}-{i}"} for i in range(100)]
    with pytest.raises(ErpListingIncomplete):
        asyncio.run(_adapter().changed_bills(datetime(2026, 10, 1, tzinfo=UTC)))


def _gap_adapter() -> XeroAdapter:
    """A connection on which the status sync recorded the payments gap (§415)."""
    return XeroAdapter(
        {**CONFIG, "oauth": {**CONFIG["oauth"], "scope_gaps": [PAYMENTS_SCOPE_MISSING]}}
    )


def test_a_connection_without_the_payments_scope_reports_the_gap_with_its_bills(xero):
    """The Payments listing refused for want of the scope is the connection's
    scope gap, carrying what the Invoices listing (read first) found (§415)."""
    xero.bill()
    xero.answers[("GET", "Payments")] = httpx.Response(403)
    with pytest.raises(ErpScopeMissing) as caught:
        asyncio.run(_adapter().changed_bills(datetime(2026, 10, 1, tzinfo=UTC)))
    assert caught.value.code == PAYMENTS_SCOPE_MISSING
    assert caught.value.bill_ids == [BILL]


def test_a_recorded_payments_gap_reads_only_the_invoices_listing(xero):
    """Once recorded, no pass asks for payments again: the Invoices listing
    alone, incremental, and nothing raised (§415)."""
    xero.bill()
    xero.answers[("GET", "Payments")] = httpx.Response(403)
    changed = asyncio.run(_gap_adapter().changed_bills(datetime(2026, 10, 1, tzinfo=UTC)))
    assert changed == [BILL]
    assert xero.sent("GET", "/Payments") == []
    [invoices] = xero.sent("GET", "/Invoices")
    assert invoices.headers["If-Modified-Since"] == "2026-10-01T00:00:00"


@pytest.mark.parametrize("status", [401, 503])
def test_another_refusal_of_the_payments_listing_still_fails_the_pass(xero, status):
    """Only a 403 is the scope. A 401 already went through the token refresh's
    replay, so it is the token, not the consent's scope: recording it as a gap
    would stop the payments listing and the write-back for good. It, like a
    503, fails the pass with its mark unmoved (§415)."""
    xero.answers[("GET", "Payments")] = httpx.Response(status)
    with pytest.raises(XeroRequestError):
        asyncio.run(_adapter().changed_bills(datetime(2026, 10, 1, tzinfo=UTC)))


def test_a_recorded_payments_gap_refuses_the_write_back_before_any_call(xero):
    xero.bill()
    result = asyncio.run(_gap_adapter().post_payment(_payload()))
    assert not result.success
    assert result.refusal_code == PAYMENTS_SCOPE_MISSING
    assert result.not_posted is True
    assert xero.requests == []


def test_a_recorded_payments_gap_refuses_the_void_before_any_call(xero):
    xero.bill()
    result = asyncio.run(_gap_adapter().void_payment(_payload()))
    assert not result.success
    assert result.refusal_code == PAYMENTS_SCOPE_MISSING
    assert xero.requests == []


def test_a_failed_change_listing_raises_so_the_mark_stays(xero):
    xero.answers[("GET", "Invoices")] = httpx.Response(503)
    with pytest.raises(XeroRequestError):
        asyncio.run(_adapter().changed_bills(datetime(2026, 10, 1, tzinfo=UTC)))


# ---------------------------------------------------------------------------
# post_payment: the write-back (idempotent, discount, refusals)
# ---------------------------------------------------------------------------


def test_post_payment_applies_the_payment_to_the_bill(xero):
    xero.bill()
    result = asyncio.run(_adapter().post_payment(_payload()))
    assert result.success, result.message
    assert result.bill_balance_after == Decimal("0")
    [put] = xero.sent("PUT", "/Payments")
    [item] = json.loads(put.content, parse_float=Decimal)["Payments"]
    assert item == {
        "Invoice": {"InvoiceID": BILL},
        "Account": {"AccountID": BANK},
        "Date": "2026-10-03",
        "Amount": Decimal("250.00"),
        "Reference": f"FeohLedger payment {PAYMENT_ID}",
    }
    assert put.headers["Idempotency-Key"]
    # Our own write-back is not news to the status sync.
    report = _report(xero)
    assert report.state is ErpBillState.paid and report.paid_only_by_us


def test_post_payment_on_retry_finds_its_own_payment_and_writes_nothing(xero):
    xero.bill()
    first = asyncio.run(_adapter().post_payment(_payload()))
    second = asyncio.run(_adapter().post_payment(_payload()))
    assert first.success and second.success
    assert second.erp_document_id == first.erp_document_id
    assert len(xero.sent("PUT", "/Payments")) == 1
    assert xero.bills[BILL]["AmountPaid"] == Decimal("250.00")


def test_a_payment_whose_answer_was_lost_is_found_on_retry_not_posted_twice(xero):
    """Xero created the payment but the answer never arrived (a 504): the retry
    finds it by its marker and reports it, writing nothing."""
    xero.bill()
    xero.lose_next_put = True
    lost = asyncio.run(_adapter().post_payment(_payload()))
    assert not lost.success and not lost.not_posted  # the outcome is unknown
    retry = asyncio.run(_adapter().post_payment(_payload()))
    assert retry.success
    assert len(xero.sent("PUT", "/Payments")) == 1
    assert xero.bills[BILL]["AmountPaid"] == Decimal("250.00")


def test_every_attempt_for_one_payment_sends_the_same_idempotency_key(xero):
    """The second layer, for the race the lookup cannot see: Xero answers a
    repeated key with its original response instead of a second payment."""
    xero.bill(total="500.00")
    xero.answers[("PUT", "Payments")] = httpx.Response(503)
    asyncio.run(_adapter().post_payment(_payload()))
    del xero.answers[("PUT", "Payments")]
    asyncio.run(_adapter().post_payment(_payload()))
    asyncio.run(_adapter().post_payment(_payload(payment_id=PAYMENT_ID.replace("0d", "1d"))))
    keys = [r.headers["Idempotency-Key"] for r in xero.sent("PUT", "/Payments")]
    assert keys[0] == keys[1] != keys[2]
    assert len(keys[0]) <= 128


def test_post_payment_refuses_to_repost_a_payment_someone_deleted_in_xero(xero):
    xero.bill()
    first = asyncio.run(_adapter().post_payment(_payload()))
    xero.delete_payment(first.erp_document_id)
    again = asyncio.run(_adapter().post_payment(_payload()))
    assert not again.success and again.refusal_code == BILL_PAYMENT_VOIDED
    assert len(xero.sent("PUT", "/Payments")) == 1


def test_post_payment_with_a_discount_leaves_the_rest_due_and_says_so(xero):
    """A Xero payment has no discount field: we post what reached the supplier
    and report what Xero still shows due, which the write-back flags."""
    xero.bill()
    result = asyncio.run(_adapter().post_payment(_payload(amount=Decimal("245.00"))))
    assert result.success
    assert result.bill_balance_after == Decimal("5.00")


def test_post_payment_never_overpays_the_bill(xero):
    xero.bill()
    xero.pay(BILL, "100.00")
    result = asyncio.run(_adapter().post_payment(_payload()))
    assert not result.success and result.refusal_code == PAYMENT_EXCEEDS_BALANCE
    assert result.not_posted
    assert xero.sent("PUT", "/Payments") == []


@pytest.mark.parametrize(
    ("setup", "payload", "code"),
    [
        (lambda x: x.bill(), {"pay_from_account_erp_id": None}, PAYMENT_ACCOUNT_NOT_MAPPED),
        (lambda x: x.bill(status="VOIDED"), {}, BILL_NOT_IN_ERP),
        (lambda x: x.bill(currency="GBP"), {}, CURRENCY_MISMATCH),
        # Either side stating no currency is not "the same currency": refused,
        # never posted as a bare number.
        (lambda x: x.bill(currency=""), {}, CURRENCY_MISMATCH),
        (lambda x: x.bill(), {"currency": ""}, CURRENCY_MISMATCH),
    ],
)
def test_post_payment_refuses_before_writing(xero, setup, payload, code):
    setup(xero)
    result = asyncio.run(_adapter().post_payment(_payload(**payload)))
    assert not result.success and result.refusal_code == code and result.not_posted
    assert xero.sent("PUT", "/Payments") == []


def test_a_payment_xero_refuses_is_a_failure_that_names_no_body(xero):
    xero.bill()
    xero.answers[("PUT", "Payments")] = httpx.Response(400, json={"Message": "secret detail"})
    result = asyncio.run(_adapter().post_payment(_payload()))
    assert not result.success and result.not_posted
    assert "secret detail" not in result.message


# ---------------------------------------------------------------------------
# void_payment
# ---------------------------------------------------------------------------


def test_void_payment_deletes_ours_once(xero):
    xero.bill()
    xero.pay(BILL, "50.00")  # a person's payment: never touched
    posted = asyncio.run(_adapter().post_payment(_payload(amount=Decimal("200.00"))))
    voided = asyncio.run(_adapter().void_payment(_payload(amount=Decimal("200.00"))))
    assert voided.success and voided.erp_document_id == posted.erp_document_id
    assert xero.payments[posted.erp_document_id]["Status"] == "DELETED"
    assert xero.bills[BILL]["AmountDue"] == Decimal("200.00")
    again = asyncio.run(_adapter().void_payment(_payload()))
    assert again.success and again.erp_document_id is None
    assert len(xero.sent("POST", posted.erp_document_id)) == 1


def test_void_payment_finds_ours_as_post_payment_does_not_only_on_the_bill(xero):
    """``post_payment`` decides what is ours by ``GET Payments`` filtered on
    our Reference; the void must use the same definition. A payment of ours
    the bill's own ``Payments`` array does not list (unconfirmed live: #654)
    is still ours and is still deleted."""
    xero.bill()
    posted = asyncio.run(_adapter().post_payment(_payload(amount=Decimal("200.00"))))
    xero.bills[BILL]["Payments"] = []  # the bill's own array omits it
    voided = asyncio.run(_adapter().void_payment(_payload(amount=Decimal("200.00"))))
    assert voided.success and voided.erp_document_id == posted.erp_document_id
    assert xero.payments[posted.erp_document_id]["Status"] == "DELETED"
    assert len(xero.sent("POST", posted.erp_document_id)) == 1


def test_void_payment_never_touches_a_deleted_or_a_persons_payment(xero):
    xero.bill()
    theirs = xero.pay(BILL, "50.00", reference="FeohLedger payment someone-else")
    posted = asyncio.run(_adapter().post_payment(_payload(amount=Decimal("200.00"))))
    xero.delete_payment(posted.erp_document_id)  # deleted in Xero already
    voided = asyncio.run(_adapter().void_payment(_payload(amount=Decimal("200.00"))))
    assert voided.success and voided.erp_document_id is None
    assert xero.sent("POST", posted.erp_document_id) == []
    assert xero.sent("POST", theirs) == []


# ---------------------------------------------------------------------------
# bills_for_payment, Xero's per-minute limit, the paid amount (§386)
# ---------------------------------------------------------------------------


def test_bills_for_payment_names_the_bill_a_payment_pays(xero):
    xero.bill()
    pid = xero.pay(BILL, "50.00")
    assert asyncio.run(_adapter().bills_for_payment(pid)) == [BILL]


def test_bills_for_payment_raises_on_an_unreadable_payment(xero):
    with pytest.raises(XeroRequestError):
        asyncio.run(_adapter().bills_for_payment("no-such-payment"))


def test_a_status_read_waits_out_xeros_minute_limit_once(xero, monkeypatch):
    """A full reconciliation reads one to three calls per bill against Xero's
    60 a minute: a 429 within the minute is waited out, not a failed pass."""
    xero.bill()
    throttled = [httpx.Response(429, headers={"Retry-After": "7"})]
    handle = xero.handle

    def first_throttled(request):
        if throttled and request.method == "GET":
            return throttled.pop()
        return handle(request)

    xero.handle = first_throttled
    slept = AsyncMock()
    monkeypatch.setattr("app.services.erp_adapters.xero.asyncio.sleep", slept)
    report = _report(xero)
    assert report.state is ErpBillState.open
    slept.assert_awaited_once_with(7)


def test_a_daily_limit_429_is_not_waited_out(xero, monkeypatch):
    """A Retry-After past the minute is Xero's daily cap: the read fails, so
    the pass fails and its high-water mark stays where it was."""
    xero.bill()
    xero.answers[("GET", "Invoices")] = httpx.Response(429, headers={"Retry-After": "40000"})
    slept = AsyncMock()
    monkeypatch.setattr("app.services.erp_adapters.xero.asyncio.sleep", slept)
    with pytest.raises(XeroRequestError):
        _report(xero)
    slept.assert_not_awaited()


def test_a_bill_paid_in_cash_outside_us_states_xeros_exact_amount(xero):
    xero.bill(total="250.10")
    xero.pay(BILL, "100.05")
    xero.pay(BILL, "150.05")
    report = _report(xero)
    assert report.state is ErpBillState.paid
    assert report.paid_amount == Decimal("250.10")


def test_no_amount_is_stated_for_a_bill_not_paid_wholly_in_cash_outside_us(xero):
    xero.bill()
    xero.pay(BILL, "100.00")
    assert _report(xero).paid_amount is None  # part-paid: never recorded
    xero.credit(BILL, "150.00")
    assert _report(xero).paid_amount is None  # credit-settled: never cash


def test_post_payment_sends_the_amount_as_an_exact_decimal(xero):
    xero.bill(total="1234.57")
    asyncio.run(_adapter().post_payment(_payload(amount=Decimal("1234.57"))))
    [put] = xero.sent("PUT", "/Payments")
    # Not a float: the JSON number is the exact figure, digit for digit.
    assert b'"Amount": 1234.57' in put.content or b'"Amount":1234.57' in put.content
    assert xero.bills[BILL]["AmountDue"] == Decimal("0")


def test_a_rail_that_cannot_be_read_is_not_stated_never_a_failed_report(xero):
    """The bill is known to be paid outside by then: an unreadable payment
    record must not turn that into a bill we cannot vouch for."""
    xero.bill()
    xero.pay(BILL, "250.00", account=CARD)
    xero.answers[("GET", "Payments")] = httpx.Response(500)
    report = _report(xero)
    assert report.state is ErpBillState.paid and report.reduced_outside
    assert report.payment_method is None


def test_a_daily_cap_429_with_a_short_retry_after_is_not_waited_out(xero, monkeypatch):
    """Xero names the limit it hit; near midnight the daily cap's Retry-After
    is short too, and waiting it out would only meet it again."""
    xero.bill()
    xero.answers[("GET", "Invoices")] = httpx.Response(
        429, headers={"Retry-After": "5", "X-Rate-Limit-Problem": "daily"}
    )
    slept = AsyncMock()
    monkeypatch.setattr("app.services.erp_adapters.xero.asyncio.sleep", slept)
    with pytest.raises(XeroRequestError):
        _report(xero)
    slept.assert_not_awaited()


def test_a_bill_whose_figures_do_not_add_up_reads_unknown():
    base = {
        "InvoiceID": BILL,
        "Type": "ACCPAY",
        "Status": "AUTHORISED",
        "Total": Decimal("250"),
        "AmountPaid": Decimal("0"),
        "AmountCredited": Decimal("0"),
        "Payments": [],
    }
    # More due than the bill's total, and a balance nothing explains.
    assert report_from_bill({**base, "AmountDue": Decimal("300")}, BILL).state is (
        ErpBillState.unknown
    )
    assert report_from_bill({**base, "AmountDue": Decimal("200")}, BILL).state is (
        ErpBillState.unknown
    )
    assert report_from_bill({**base, "AmountDue": Decimal("250")}, BILL).state is (
        ErpBillState.open
    )


def test_no_amount_is_stated_for_a_bill_we_part_paid_ourselves(xero):
    xero.bill()
    xero.pay(BILL, "150.00", reference=f"FeohLedger payment {PAYMENT_ID}")
    xero.pay(BILL, "100.00")
    report = _report(xero)
    assert report.state is ErpBillState.paid and report.reduced_outside
    assert report.paid_amount is None


def test_the_paid_amount_names_the_bills_currency(xero):
    xero.bill(currency="ZAR")
    xero.pay(BILL, "250.00")
    report = _report(xero)
    assert (report.paid_amount, report.paid_currency) == (Decimal("250.00"), "ZAR")


def test_a_report_says_whether_our_write_back_is_on_the_bill_and_what_else_came_off(xero):
    """The status sync tells a credit recording our open discount from a
    second settlement by these two facts (decisions §386)."""
    xero.bill()
    asyncio.run(_adapter().post_payment(_payload(amount=Decimal("245.00"))))
    xero.credit(BILL, "5.00")
    ours = _report(xero)
    assert ours.state is ErpBillState.paid and ours.settled_by_credit
    assert ours.our_payment_applied is True
    assert ours.reduced_outside_amount == Decimal("5.00")

    xero.bill(bill_id="no-write-back")
    xero.credit("no-write-back", "250.00")
    theirs = _report(xero, "no-write-back")
    assert theirs.our_payment_applied is False
    assert theirs.reduced_outside_amount == Decimal("250.00")


# ---------------------------------------------------------------------------
# early-payment discount booked as a credit note (decisions §575)

DISCOUNT_ACCOUNT = "acc-discount-4900"


def _credit(**kw) -> DiscountCreditPayload:
    base = dict(
        payment_id=PAYMENT_ID,
        bill_id=BILL,
        amount=Decimal("5.00"),
        currency="ZAR",
        credit_on=date(2026, 10, 3),
        discount_account_erp_id=DISCOUNT_ACCOUNT,
        pay_from_account_erp_id=BANK,
    )
    base.update(kw)
    return DiscountCreditPayload(**base)


def _discounted_bill(xero):
    bill = xero.bill()
    bill["Contact"] = {"ContactID": "contact-77"}
    asyncio.run(_adapter().post_payment(_payload(amount=Decimal("245.00"))))
    assert bill["AmountDue"] == Decimal("5.00")
    return bill


def test_the_discount_is_booked_as_a_credit_note_allocated_to_the_bill(xero):
    bill = _discounted_bill(xero)
    result = asyncio.run(_adapter().post_discount_credit(_credit()))
    assert result.success, result.message
    assert result.bill_balance_after == Decimal("0") and bill["Status"] == "PAID"
    [put] = xero.sent("PUT", "/CreditNotes")
    [note] = json.loads(put.content, parse_float=Decimal)["CreditNotes"]
    assert note["Contact"] == {"ContactID": "contact-77"}
    assert note["CurrencyCode"] == "ZAR"
    assert note["CreditNoteNumber"] == f"FeohLedger discount {PAYMENT_ID}"
    assert note["LineItems"] == [
        {
            "Description": "Early-payment discount",
            "Quantity": Decimal("1"),
            "UnitAmount": Decimal("5.00"),
            "AccountID": DISCOUNT_ACCOUNT,
        }
    ]
    [alloc] = xero.sent("PUT", "/Allocations")
    assert json.loads(alloc.content, parse_float=Decimal)["Allocations"] == [
        {"Amount": Decimal("5.00"), "Invoice": {"InvoiceID": BILL}, "Date": "2026-10-03"}
    ]
    assert put.headers["Idempotency-Key"] != alloc.headers["Idempotency-Key"]
    # Our payment and our discount credit together are not news (§386's rule).
    report = _report(xero)
    assert report.state is ErpBillState.paid


def test_a_replay_of_the_discount_credit_books_nothing_twice(xero):
    _discounted_bill(xero)
    first = asyncio.run(_adapter().post_discount_credit(_credit()))
    again = asyncio.run(_adapter().post_discount_credit(_credit()))
    assert again.success and again.erp_document_id == first.erp_document_id
    assert len(xero.sent("PUT", "/CreditNotes")) == 1
    assert len(xero.sent("PUT", "/Allocations")) == 1


def test_a_credit_note_created_but_not_allocated_is_allocated_on_retry(xero):
    bill = _discounted_bill(xero)
    xero.fail_allocation = True
    failed = asyncio.run(_adapter().post_discount_credit(_credit()))
    assert not failed.success and failed.erp_document_id
    xero.fail_allocation = False
    retried = asyncio.run(_adapter().post_discount_credit(_credit()))
    assert retried.success and retried.erp_document_id == failed.erp_document_id
    assert len(xero.credit_notes) == 1 and bill["AmountDue"] == Decimal("0")


def test_a_recorded_credit_note_is_read_by_id_and_never_created_again(xero):
    """Decisions §579: with the id recorded, the retry reads THAT credit note
    and allocates it; a number lookup that misses (Xero's ``where`` on
    ``CreditNoteNumber`` is unconfirmed) can no longer lead to a second one."""
    bill = _discounted_bill(xero)
    xero.fail_allocation = True
    failed = asyncio.run(_adapter().post_discount_credit(_credit()))
    xero.fail_allocation = False
    xero.replays.clear()  # no Idempotency-Key replay to lean on
    retried = asyncio.run(
        _adapter().post_discount_credit(_credit(credit_id=failed.erp_document_id))
    )
    assert retried.success and retried.erp_document_id == failed.erp_document_id
    assert len(xero.sent("PUT", "/CreditNotes")) == 1
    assert not [r for r in xero.sent("GET", "/CreditNotes") if "where" in str(r.url)][1:]
    assert len(xero.credit_notes) == 1 and bill["AmountDue"] == Decimal("0")


def test_a_recorded_credit_note_someone_voided_is_refused_not_rebooked(xero):
    _discounted_bill(xero)
    xero.fail_allocation = True
    failed = asyncio.run(_adapter().post_discount_credit(_credit()))
    xero.credit_notes[failed.erp_document_id]["Status"] = "VOIDED"
    xero.fail_allocation = False
    result = asyncio.run(_adapter().post_discount_credit(_credit(credit_id=failed.erp_document_id)))
    assert not result.success and result.refusal_code == BILL_PAYMENT_VOIDED
    assert result.erp_document_id == failed.erp_document_id
    assert len(xero.sent("PUT", "/CreditNotes")) == 1


def test_voiding_removes_the_allocation_then_voids_the_credit_note_once(xero):
    bill = _discounted_bill(xero)
    booked = asyncio.run(_adapter().post_discount_credit(_credit()))
    voided = asyncio.run(_adapter().void_discount_credit(_credit()))
    assert voided.success and voided.erp_document_id == booked.erp_document_id
    assert xero.credit_notes[booked.erp_document_id]["Status"] == "VOIDED"
    assert bill["AmountDue"] == Decimal("5.00")
    again = asyncio.run(_adapter().void_discount_credit(_credit()))
    assert again.success and again.erp_document_id is None
    assert len(xero.sent("DELETE", "/Allocations/alloc-1")) == 1


def test_a_void_with_a_recorded_id_voids_by_id_when_the_number_lookup_misses(xero):
    """Decisions §581: the void reads the recorded credit note BY ID. Before,
    it looked only by number, and a miss there was reported as "nothing of
    ours" — the payment was then voided with our credit still allocated."""
    bill = _discounted_bill(xero)
    booked = asyncio.run(_adapter().post_discount_credit(_credit()))
    xero.number_lookup_blind = True
    voided = asyncio.run(_adapter().void_discount_credit(_credit(credit_id=booked.erp_document_id)))
    assert voided.success and voided.erp_document_id == booked.erp_document_id
    assert xero.credit_notes[booked.erp_document_id]["Status"] == "VOIDED"
    assert bill["AmountDue"] == Decimal("5.00")


def test_a_void_refuses_a_recorded_id_that_is_not_our_credit_note(xero):
    _discounted_bill(xero)
    booked = asyncio.run(_adapter().post_discount_credit(_credit()))
    xero.credit_notes[booked.erp_document_id]["CreditNoteNumber"] = "CN-somebody-else"
    result = asyncio.run(_adapter().void_discount_credit(_credit(credit_id=booked.erp_document_id)))
    assert not result.success and result.erp_document_id == booked.erp_document_id
    assert "discount_credit_not_ours" in result.message
    assert xero.credit_notes[booked.erp_document_id]["Status"] != "VOIDED"
    assert not xero.sent("DELETE", "/Allocations")


def test_a_created_credit_note_whose_read_back_misses_keeps_its_id(xero):
    """Decisions §581: Xero answered our create with this id, so it is ours;
    the failure carries it for the record a void reverses it by."""
    _discounted_bill(xero)
    real_read = XeroAdapter._read_credit_note

    async def renumbered(self, client, headers, credit_id):
        note = await real_read(self, client, headers, credit_id)
        return {**note, "CreditNoteNumber": "renumbered"}

    with patch.object(XeroAdapter, "_read_credit_note", renumbered):
        result = asyncio.run(_adapter().post_discount_credit(_credit()))
    assert not result.success and "credit_note_unconfirmed" in result.message
    assert result.erp_document_id == next(iter(xero.credit_notes))


def test_a_voided_credit_of_ours_is_not_booked_again(xero):
    _discounted_bill(xero)
    asyncio.run(_adapter().post_discount_credit(_credit()))
    asyncio.run(_adapter().void_discount_credit(_credit()))
    result = asyncio.run(_adapter().post_discount_credit(_credit()))
    assert not result.success and result.refusal_code == BILL_PAYMENT_VOIDED
    assert result.refusal_params == {"document": "discount_credit"}


@pytest.mark.parametrize(
    ("credit", "code"),
    [
        ({"currency": "USD"}, CURRENCY_MISMATCH),
        ({"amount": Decimal("5.01")}, PAYMENT_EXCEEDS_BALANCE),
        ({"discount_account_erp_id": None}, PAYMENT_ACCOUNT_NOT_MAPPED),
    ],
)
def test_the_discount_credit_refuses_before_writing(xero, credit, code):
    _discounted_bill(xero)
    result = asyncio.run(_adapter().post_discount_credit(_credit(**credit)))
    assert not result.success and result.refusal_code == code and result.not_posted
    assert not xero.sent("PUT", "/CreditNotes")


# ---------------------------------------------------------------------------
# decisions §582: what a failure says it left in Xero


def _raise_on(xero, method: str, path_end: str, exc: Exception) -> None:
    real = xero.handle

    def handle(request: httpx.Request) -> httpx.Response:
        if request.method == method and request.url.path.endswith(path_end):
            xero.requests.append(request)
            raise exc
        return real(request)

    xero.handle = handle


def test_a_bill_read_failure_before_the_create_is_not_posted(xero):
    """Nothing was sent: the write-back drops its reservation and retries,
    rather than keep a ``credit_id: null`` record that stalls (§582)."""
    _discounted_bill(xero)
    xero.answers[("GET", "Invoices")] = httpx.Response(503)
    result = asyncio.run(_adapter().post_discount_credit(_credit()))
    assert not result.success and result.not_posted
    assert not xero.sent("PUT", "/CreditNotes")


def test_a_token_refresh_failure_before_the_create_is_not_posted(xero):
    from app.services import erp_oauth

    _discounted_bill(xero)
    with patch.object(
        XeroAdapter,
        "access_token",
        AsyncMock(side_effect=erp_oauth.ErpTokenRefreshError("xero", "unreachable")),
    ):
        result = asyncio.run(_adapter().post_discount_credit(_credit()))
    assert not result.success and result.not_posted
    assert not xero.sent("PUT", "/CreditNotes")


def test_a_lost_create_answer_is_not_not_posted(xero):
    _discounted_bill(xero)
    _raise_on(xero, "PUT", "/CreditNotes", httpx.ReadTimeout("lost"))
    result = asyncio.run(_adapter().post_discount_credit(_credit()))
    assert not result.success and not result.not_posted


def test_a_created_note_keeps_its_id_when_its_read_back_fails(xero):
    """Before §582 the 503 on the read-back lost the id Xero had just
    answered our create with: the record kept ``credit_id: null``."""
    _discounted_bill(xero)

    async def unreadable(self, client, headers, credit_id):
        raise XeroRequestError(503)

    with patch.object(XeroAdapter, "_read_credit_note", unreadable):
        result = asyncio.run(_adapter().post_discount_credit(_credit()))
    [created] = xero.credit_notes
    assert not result.success and not result.not_posted
    assert result.erp_document_id == created


def test_a_created_note_keeps_its_id_when_its_allocation_is_lost(xero):
    _discounted_bill(xero)
    _raise_on(xero, "PUT", "/Allocations", httpx.ConnectError("down"))
    result = asyncio.run(_adapter().post_discount_credit(_credit()))
    [created] = xero.credit_notes
    assert not result.success and not result.not_posted
    assert result.erp_document_id == created


def test_a_recorded_note_without_our_number_is_held_not_dropped_on_post(xero):
    """§581's residual: a note Xero renumbered was refused as
    ``bill_payment_voided`` and its record dropped silently. Now it fails
    with its id, so the record is held and flagged (§582)."""
    _discounted_bill(xero)
    xero.fail_allocation = True
    failed = asyncio.run(_adapter().post_discount_credit(_credit()))
    xero.fail_allocation = False
    xero.credit_notes[failed.erp_document_id]["CreditNoteNumber"] = "CN-0042"
    result = asyncio.run(_adapter().post_discount_credit(_credit(credit_id=failed.erp_document_id)))
    assert not result.success and result.refusal_code != BILL_PAYMENT_VOIDED
    assert "discount_credit_not_ours" in result.message and not result.not_posted
    assert result.erp_document_id == failed.erp_document_id
    assert len(xero.sent("PUT", "/CreditNotes")) == 1


# ---------------------------------------------------------------------------
# an amount finer than Xero stores (decisions §848)


def test_a_payment_finer_than_the_cent_is_refused_before_anything_is_created(xero):
    xero.bill()
    result = asyncio.run(_adapter().post_payment(_payload(amount=Decimal("249.995"))))
    assert not result.success and not result.retryable
    assert result.refusal_code == "line_amount_precision" and result.not_posted
    assert xero.sent("PUT", "/Payments") == []


def test_a_resumed_write_finds_our_payment_before_the_precision_check(xero):
    """A write left unconfirmed before the check existed may stand in Xero
    (booked at the cent): the resume must find it by its reference, not refuse
    and drop its record, or a later pass would pay the bill twice."""
    xero.bill()
    pid = xero.pay(BILL, "250.00", reference=f"FeohLedger payment {PAYMENT_ID}")
    resumed = asyncio.run(_adapter().post_payment(_payload(amount=Decimal("249.995"))))
    assert resumed.success and resumed.erp_document_id == pid
    assert resumed.refusal_code is None
    assert xero.sent("PUT", "/Payments") == []


def test_a_discount_credit_finer_than_the_cent_is_refused_before_it_is_created(xero):
    _discounted_bill(xero)
    result = asyncio.run(_adapter().post_discount_credit(_credit(amount=Decimal("4.995"))))
    assert not result.success
    assert result.refusal_code == "line_amount_precision" and result.not_posted
    assert xero.sent("PUT", "/CreditNotes") == []

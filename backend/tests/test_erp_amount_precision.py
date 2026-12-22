"""Every ERP bill push states the decimal places its API stores, and refuses
an amount finer than them before any call, never rounding it (decisions §837,
§844). A fils amount in a three-decimal currency either reaches the wire
exactly (an ERP whose reference shows it keeps the currency's places) or is
refused ``line_amount_precision``; a two-decimal amount is unaffected.
"""

from __future__ import annotations

import asyncio
import inspect
from datetime import date
from decimal import Decimal

import httpx
import pytest

from app.services.erp_adapters.amount_precision import (
    LINE_AMOUNT_PRECISION,
    exceeds_stored_places,
    finer_than,
    writeback_precision_refusal,
)
from app.services.erp_adapters.base import (
    ERP_REFUSAL_CODES,
    DiscountCreditPayload,
    ErpAdapter,
    InvoicePayload,
    LineItemPayload,
    PaymentPayload,
)
from app.services.erp_adapters.blackbaud_fe_nxt import BlackbaudFeNxtAdapter
from app.services.erp_adapters.dynamics_365_bc import (
    BusinessCentralAdapter,
    _bc_invoice_lines,
)
from app.services.erp_adapters.merge_dev import MergeDevAdapter
from app.services.erp_adapters.mock_adapter import MockAdapter
from app.services.erp_adapters.netsuite import NetSuiteAdapter
from app.services.erp_adapters.quickbooks_online import QuickBooksOnlineAdapter
from app.services.erp_adapters.sage_accounting import SageAccountingAdapter
from app.services.erp_adapters.sage_accounting_za import SageAccountingZaAdapter
from app.services.erp_adapters.sage_intacct import SageIntacctAdapter
from app.services.erp_adapters.syspro import SysproAdapter
from app.services.erp_adapters.xero import XeroAdapter

FILS = Decimal("115.005")


def _payload(amount: Decimal = FILS, currency: str = "KWD", **overrides) -> InvoicePayload:
    base = dict(
        correlation_id="corr-precision",
        invoice_number="INV-1",
        vendor_name="Acme",
        amount=amount,
        currency=currency,
        invoice_date=date(2026, 1, 1),
        due_date=date(2026, 1, 31),
        vendor_erp_id="12",
        gl_account_erp_id="6100",
        description="Office supplies",
    )
    base.update(overrides)
    return InvoicePayload(**base)


#: Every real adapter, the places its vendor's reference supports (None: the
#: currency's own), and the config that gets its push past the checks that
#: come before the precision one.
ADAPTERS: list[tuple[type[ErpAdapter], int | None, dict]] = [
    (QuickBooksOnlineAdapter, 2, {}),
    (XeroAdapter, 2, {}),
    (NetSuiteAdapter, 2, {}),
    (SageAccountingAdapter, 2, {}),
    (SageIntacctAdapter, 2, {}),
    (SysproAdapter, 2, {}),
    (MergeDevAdapter, 2, {}),
    (
        BlackbaudFeNxtAdapter,
        2,
        {"subscription_key": "k", "currency": "KWD", "ap_account_number": "2000"},
    ),
    (SageAccountingZaAdapter, 2, {"company_currency": "KWD"}),
    (BusinessCentralAdapter, None, {}),
]
REFUSING = [(cls, config) for cls, places, config in ADAPTERS if places is not None]


@pytest.fixture
def no_network(monkeypatch):
    """Any HTTP call fails the test: the refusal must come before the first."""

    async def refuse(*_args, **_kwargs):
        raise AssertionError("an ERP call was made before the precision refusal")

    monkeypatch.setattr(httpx.AsyncClient, "send", refuse)


def test_the_code_is_a_shared_refusal_code():
    assert LINE_AMOUNT_PRECISION in ERP_REFUSAL_CODES


@pytest.mark.parametrize(("cls", "places", "_config"), ADAPTERS, ids=lambda v: str(v))
def test_each_adapter_states_the_places_its_reference_supports(cls, places, _config):
    """Pinned per adapter: changing one means re-reading the vendor's API
    reference and citing it beside the attribute (decisions §844)."""
    assert cls.bill_amount_places == places


@pytest.mark.parametrize(("cls", "config"), REFUSING, ids=lambda v: getattr(v, "__name__", ""))
def test_a_fils_amount_is_refused_before_any_call(cls, config, no_network):
    result = asyncio.run(cls(config).post_invoice(_payload()))
    assert not result.success and not result.retryable
    assert result.refusal_code == LINE_AMOUNT_PRECISION
    assert result.not_posted is True


@pytest.mark.parametrize(("cls", "config"), REFUSING, ids=lambda v: getattr(v, "__name__", ""))
def test_a_fils_line_or_tax_is_refused_too(cls, config, no_network):
    """The header on the cent is not enough: a line or the tax in fils is
    booked as given, so it is refused as well."""
    payload = _payload(amount=Decimal("115.000"), tax_amount=Decimal("15.005"))
    result = asyncio.run(cls(config).post_invoice(payload))
    assert result.refusal_code == LINE_AMOUNT_PRECISION
    payload = _payload(
        amount=Decimal("115.000"),
        line_items=[
            LineItemPayload(line_number=1, total=Decimal("57.495"), gl_account_erp_id="6100"),
            LineItemPayload(line_number=2, total=Decimal("57.505"), gl_account_erp_id="6100"),
        ],
    )
    result = asyncio.run(cls(config).post_invoice(payload))
    assert result.refusal_code == LINE_AMOUNT_PRECISION


def test_every_registered_adapter_is_pinned_here():
    """A new adapter inherits ``bill_amount_places = 2`` but must still call the
    check itself; listing it here is what puts it under the refusal tests."""
    from app.services.erp_adapters import dispatcher

    dispatcher.load_builtin_adapters()
    registered = {cls for cls in dispatcher._ADAPTER_REGISTRY.values() if cls is not MockAdapter}
    assert registered == {cls for cls, _places, _config in ADAPTERS}


@pytest.mark.parametrize(("cls", "config"), REFUSING, ids=lambda v: getattr(v, "__name__", ""))
def test_a_zero_decimal_amount_with_cents_is_refused(cls, config, no_network):
    """§823 admits ``115.50`` JPY on entry; an ERP that keeps two places for
    USD keeps none for JPY, so it would round to 116. A cap only narrows."""
    # The two adapters that pin a company currency are pointed at JPY, so the
    # refusal under test is the precision one, not a currency mismatch.
    config = {k: ("JPY" if k in ("currency", "company_currency") else v) for k, v in config.items()}
    result = asyncio.run(cls(config).post_invoice(_payload(Decimal("115.50"), "JPY")))
    assert result.refusal_code == LINE_AMOUNT_PRECISION
    assert result.not_posted is True


def test_business_central_refuses_a_zero_decimal_amount_with_cents_too():
    """One rule, one answer: BC reads the currency's own places, none for JPY."""
    assert _bc_invoice_lines(_payload(Decimal("115.50"), "JPY")) == LINE_AMOUNT_PRECISION


@pytest.mark.parametrize(("cls", "_places", "config"), ADAPTERS, ids=lambda v: str(v))
@pytest.mark.parametrize(
    ("amount", "currency"),
    [(Decimal("115.25"), "USD"), (Decimal("115.250"), "KWD"), (Decimal("115"), "JPY")],
)
def test_an_amount_on_the_stored_grid_is_unaffected(cls, _places, config, amount, currency):
    assert cls(config).amount_precision_refusal(_payload(amount, currency), "X") is None


def test_business_central_puts_the_fils_amount_on_the_wire_exactly():
    """BC keeps the currency's own places: the line goes as 115.005, unrounded."""
    adapter = BusinessCentralAdapter({})
    assert adapter.amount_precision_refusal(_payload(), "Business Central") is None
    lines = _bc_invoice_lines(_payload())
    assert not isinstance(lines, str)
    assert [line["unitCost"] for line in lines.gross] == [FILS]


def test_business_central_refuses_past_the_currency_places():
    adapter = BusinessCentralAdapter({})
    result = adapter.amount_precision_refusal(_payload(Decimal("115.0051")), "Business Central")
    assert result is not None and result.refusal_code == LINE_AMOUNT_PRECISION


def test_the_mock_books_the_exact_amount():
    assert MockAdapter.bill_amount_places is None
    assert MockAdapter({}).amount_precision_refusal(_payload(), "Mock") is None


def test_unit_price_is_not_a_booked_amount():
    """A four-place unit price is not refused when the line total is on the grid."""
    payload = _payload(
        amount=Decimal("100.00"),
        currency="USD",
        line_items=[
            LineItemPayload(
                line_number=1,
                quantity=Decimal("4"),
                unit_price=Decimal("25.0000"),
                total=Decimal("100.00"),
                gl_account_erp_id="6100",
            )
        ],
    )
    assert not exceeds_stored_places(payload, 2)


@pytest.mark.parametrize(
    ("amount", "places", "finer"),
    [
        (Decimal("1.005"), 2, True),
        (Decimal("1.000"), 2, False),
        (Decimal("1.0050"), 3, False),
        (Decimal("1.0001"), 3, True),
        (None, 2, False),
    ],
)
def test_finer_than(amount, places, finer):
    assert finer_than(amount, places) is finer


# --- Write-backs: a payment and a discount credit (decisions §848) ----------

#: Every adapter method that sends a money amount to the ERP after the bill.
WRITEBACK_METHODS = ("post_payment", "post_discount_credit")

#: Every (adapter, write-back) a registered adapter implements, with the config
#: that gets it past the checks that come before the precision one, and the
#: lookup for our own earlier write that must run BEFORE that check: a write
#: left unconfirmed may already stand in the ERP, and the resume must find it,
#: never refuse it and drop its record (decisions §848). Each adapter's own
#: test module drives both cases against its fake ERP (``test_a_resumed_write_
#: finds_our_payment_before_the_precision_check``, ``..._is_refused_before_
#: anything_is_created``).
WRITEBACKS: list[tuple[type[ErpAdapter], str, dict, str]] = [
    (QuickBooksOnlineAdapter, "post_payment", {}, "_our_bill_payment("),
    (XeroAdapter, "post_payment", {}, "_our_payments("),
    (
        NetSuiteAdapter,
        "post_payment",
        {
            "account_id": "1234567",
            "consumer_key": "ck",
            "consumer_secret": "cs",
            "token_id": "ti",
            "token_secret": "ts",
        },
        "_our_payment(",
    ),
    (QuickBooksOnlineAdapter, "post_discount_credit", {}, "_our_discount_credit("),
    (XeroAdapter, "post_discount_credit", {}, "_our_credit_notes("),
]


def _writeback_payload(method: str, amount: Decimal, currency: str, **overrides):
    if method == "post_payment":
        fields = dict(
            payment_id="11111111-1111-1111-1111-111111111111",
            bill_id="123",
            amount=amount,
            currency=currency,
            paid_on=date(2026, 2, 1),
            pay_from_account_erp_id="45",
            vendor_erp_id="12",
        )
        fields.update(overrides)
        return PaymentPayload(**fields)
    fields = dict(
        payment_id="11111111-1111-1111-1111-111111111111",
        bill_id="123",
        amount=amount,
        currency=currency,
        credit_on=date(2026, 2, 1),
        discount_account_erp_id="46",
        pay_from_account_erp_id="45",
    )
    fields.update(overrides)
    return DiscountCreditPayload(**fields)


def _writeback_id(value):
    return getattr(value, "__name__", value if isinstance(value, str) else "")


def test_every_registered_adapter_write_back_is_pinned_here():
    """An adapter that overrides a write-back must call
    ``writeback_precision_refusal`` itself; listing it here is what puts it
    under the tests below, so a new one that is not listed fails."""
    from app.services.erp_adapters import dispatcher

    dispatcher.load_builtin_adapters()
    implemented = {
        (cls, method)
        for cls in set(dispatcher._ADAPTER_REGISTRY.values())
        for method in WRITEBACK_METHODS
        if getattr(cls, method) is not getattr(ErpAdapter, method)
    }
    assert implemented == {(cls, method) for cls, method, _config, _lookup in WRITEBACKS}


@pytest.mark.parametrize(("cls", "method", "_config", "lookup"), WRITEBACKS, ids=_writeback_id)
def test_each_write_back_checks_after_its_own_lookup_and_before_any_create(
    cls, method, _config, lookup
):
    """The check is in the write-back, after the lookup for our own earlier
    write and before the create: refusing first would make a resumed write
    against a payment already in the ERP drop its record (decisions §848)."""
    source = inspect.getsource(getattr(cls, method))
    assert "writeback_precision_refusal(" in source
    assert source.index(lookup) < source.index("writeback_precision_refusal(")


@pytest.mark.parametrize(("cls", "_method", "config", "_lookup"), WRITEBACKS, ids=_writeback_id)
@pytest.mark.parametrize(
    ("amount", "currency"), [(FILS, "KWD"), (Decimal("100.50"), "JPY"), (Decimal("9.991"), "USD")]
)
def test_a_write_back_finer_than_stored_is_refused(cls, _method, config, _lookup, amount, currency):
    """A fils payment or discount would be booked rounded to the cent (and a
    JPY amount with cents to whole yen), leaving the bill over- or under-paid
    in the ERP: refused, recorded as nothing created, never rounded."""
    result = writeback_precision_refusal(cls(config), amount, currency, "ERP")
    assert result is not None and not result.success and not result.retryable
    assert result.refusal_code == LINE_AMOUNT_PRECISION
    assert result.not_posted is True


@pytest.mark.parametrize(("cls", "method", "config", "_lookup"), WRITEBACKS, ids=_writeback_id)
@pytest.mark.parametrize(
    ("amount", "currency"),
    [(Decimal("115.25"), "USD"), (Decimal("115.250"), "KWD"), (Decimal("115"), "JPY")],
)
def test_a_write_back_on_the_stored_grid_goes_past_the_check(
    cls, method, config, _lookup, amount, currency, monkeypatch
):
    reached: list[bool] = []

    async def reach(*_args, **_kwargs):
        reached.append(True)
        raise httpx.ConnectError("offline")

    monkeypatch.setattr(httpx.AsyncClient, "send", reach)
    result = asyncio.run(getattr(cls(config), method)(_writeback_payload(method, amount, currency)))
    assert result.refusal_code != LINE_AMOUNT_PRECISION
    assert writeback_precision_refusal(cls(config), amount, currency, "ERP") is None


@pytest.mark.parametrize(
    ("cls", "config"),
    [(cls, config) for cls, method, config, _l in WRITEBACKS if method == "post_discount_credit"],
    ids=_writeback_id,
)
def test_a_recorded_discount_credit_is_applied_as_it_stands(cls, config, monkeypatch):
    """A credit an earlier attempt created (``credit_id``) is already in the
    ERP: a pre-flight ``not_posted`` refusal would drop the record of it, so
    the retry is not refused on precision and finishes that credit."""

    async def reach(*_args, **_kwargs):
        raise httpx.ConnectError("offline")

    monkeypatch.setattr(httpx.AsyncClient, "send", reach)
    payload = _writeback_payload("post_discount_credit", FILS, "KWD", credit_id="77")
    result = asyncio.run(cls(config).post_discount_credit(payload))
    assert result.refusal_code != LINE_AMOUNT_PRECISION

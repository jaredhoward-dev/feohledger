"""Sage Business Cloud Accounting adapter (`erp_adapters/sage_accounting.py`).

HTTP is mocked with `patch("httpx.AsyncClient")` as in
`test_erp_adapter_idempotency.py`; responses are real `httpx.Response` objects
so the adapter's Decimal-preserving JSON parse runs for real. The bearer token
comes from `OAuthErpAdapter.access_token`, which is monkeypatched.
"""

from __future__ import annotations

import asyncio
import json
from datetime import date
from decimal import Decimal
from unittest.mock import AsyncMock, patch

import httpx
import pytest

from app.config import settings
from app.services import erp_oauth
from app.services.erp_adapters.base import (
    SYNC_LISTING_MAX_ROWS,
    ErpInvoiceStatus,
    ErpListingIncomplete,
    InvoicePayload,
    LineItemPayload,
    ListingGap,
    read_listing_pages,
)
from app.services.erp_adapters.dispatcher import get_erp_adapter
from app.services.erp_adapters.sage_accounting import SageAccountingAdapter

BUSINESS = "sage-business-0001"
VENDOR = "sage-contact-1"
LEDGER = "sage-ledger-5000"


def _run(coro):
    return asyncio.run(coro)


def _resp(status: int, body: dict | None = None, headers: dict | None = None) -> httpx.Response:
    if body is None:
        return httpx.Response(status, headers=headers or {})
    return httpx.Response(status, json=body, headers=headers or {})


def _page(items: list[dict], next_url: str | None = None) -> dict:
    return {"$total": len(items), "$page": 1, "$next": next_url, "$items": items}


def _adapter(**config) -> SageAccountingAdapter:
    return SageAccountingAdapter(
        {
            "type": "sage_accounting",
            "integration_method": "direct",
            "oauth": {"external_tenant_id": BUSINESS},
            **config,
        }
    )


def _payload(**overrides) -> InvoicePayload:
    base = dict(
        correlation_id="corr-sage-1",
        invoice_number="BILL-77",
        vendor_name="Acme Supplies",
        amount=Decimal("1150.00"),
        currency="GBP",
        invoice_date=date(2026, 9, 1),
        due_date=date(2026, 10, 1),
        tax_amount=Decimal("150.00"),
        vendor_erp_id=VENDOR,
        gl_account_erp_id=LEDGER,
    )
    base.update(overrides)
    return InvoicePayload(**base)


@pytest.fixture
def token():
    with patch.object(
        SageAccountingAdapter, "access_token", AsyncMock(return_value="tok-sage")
    ) as m:
        yield m


def _client(cm):
    return cm.return_value.__aenter__.return_value


def _active_contact() -> httpx.Response:
    return _resp(200, {"id": VENDOR, "is_active": True})


def _router(
    *,
    lookup: httpx.Response,
    ledger: httpx.Response | None = None,
    contact: httpx.Response | None = None,
):
    async def get(url, params=None, headers=None):
        if url.endswith("/purchase_invoices"):
            return lookup
        if url.endswith(f"/contacts/{VENDOR}"):
            return contact or _active_contact()
        if "/ledger_accounts/" in url:
            assert ledger is not None, "unexpected ledger lookup"
            return ledger
        raise AssertionError(f"unexpected GET {url}")

    return AsyncMock(side_effect=get)


def _post_body(client) -> dict:
    raw = client.post.await_args.kwargs["content"]
    return json.loads(raw, parse_float=Decimal)["purchase_invoice"]


def _ledger(rate: str | None = "GB_STANDARD") -> dict:
    body: dict = {"id": LEDGER, "displayed_as": "Purchases (5000)"}
    if rate:
        body["tax_rate"] = {"id": rate, "displayed_as": "Standard 20.00%"}
    return body


# ---------------------------------------------------------------------------
# Registration
# ---------------------------------------------------------------------------


def test_registered_as_direct_adapter_and_oauth_provider():
    adapter = get_erp_adapter({"type": "sage_accounting", "integration_method": "direct"})
    assert isinstance(adapter, SageAccountingAdapter)
    spec = erp_oauth.OAUTH_PROVIDERS["sage_accounting"]
    assert spec is SageAccountingAdapter.oauth_provider
    assert spec.extra_authorize_params == {"filter": "apiv3.1"}
    assert spec.authorize_url == "https://www.sageone.com/oauth2/auth/central"
    assert getattr(settings, spec.client_id_setting) == ""
    assert getattr(settings, spec.client_secret_setting) == ""


# ---------------------------------------------------------------------------
# post_invoice
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "overrides, reason",
    [
        ({"vendor_erp_id": None}, "vendor_not_linked"),
        ({"invoice_date": None}, "missing_dates"),
        ({"gl_account_erp_id": None}, "account_not_linked"),
        (
            {"line_items": [LineItemPayload(line_number=1, total=Decimal("700.00"))]},
            "amount_mismatch",
        ),
        # Header-only tax on several tax-inclusive lines: Xero can split it,
        # v3.1 cannot (it never calculates tax), so Sage refuses.
        (
            {
                "line_items": [
                    LineItemPayload(line_number=1, total=Decimal("575.00")),
                    LineItemPayload(line_number=2, total=Decimal("575.00")),
                ]
            },
            "tax_not_itemised",
        ),
    ],
)
def test_refusals_send_nothing(token, overrides, reason):
    with patch("httpx.AsyncClient", side_effect=AssertionError("no HTTP on a refusal")):
        result = _run(_adapter().post_invoice(_payload(**overrides)))
    assert result.success is False
    assert result.message == f"Sage Accounting post refused: {reason}"
    # Refused before any request: the attempt left nothing in the ERP.
    assert result.not_posted is True


def test_posts_purchase_invoice_with_exact_explicit_amounts_and_business_header(token):
    payload = _payload(
        amount=Decimal("1150.10"),
        tax_amount=Decimal("150.01"),
        line_items=[
            LineItemPayload(
                line_number=1,
                description="Paper",
                quantity=Decimal("4"),
                unit_price=Decimal("250.0225"),
                total=Decimal("1000.09"),
                tax=Decimal("150.01"),
            )
        ],
    )
    with patch("httpx.AsyncClient") as cm:
        client = _client(cm)
        client.get = _router(lookup=_resp(200, _page([])), ledger=_resp(200, _ledger()))
        client.post = AsyncMock(
            return_value=_resp(
                201, {"id": "pi-1", "displayed_as": "BILL-77", "total_amount": 1150.10}
            )
        )
        result = _run(_adapter().post_invoice(payload))

    assert result.success, result.message
    assert result.erp_document_id == "pi-1"

    headers = client.post.await_args.kwargs["headers"]
    assert headers["Authorization"] == "Bearer tok-sage"
    assert headers["X-Business"] == BUSINESS
    for call in client.get.await_args_list:
        assert call.kwargs["headers"]["X-Business"] == BUSINESS

    raw = client.post.await_args.kwargs["content"]
    assert '"total_amount":1150.10' in raw and '"unit_price":250.0225' in raw

    body = _post_body(client)
    assert body["contact_id"] == VENDOR
    assert body["vendor_reference"] == "BILL-77"
    assert body["notes"] == "FeohLedger corr-sage-1"
    assert body["date"] == "2026-09-01" and body["due_date"] == "2026-10-01"
    assert body["currency_id"] == "GBP"
    assert body["net_amount"] + body["tax_amount"] == body["total_amount"] == payload.amount
    (line,) = body["invoice_lines"]
    assert line["ledger_account_id"] == LEDGER
    assert line["tax_rate_id"] == "GB_STANDARD"
    assert line["tax_amount"] == Decimal("150.01")
    assert line["net_amount"] == Decimal("1000.09")
    assert line["quantity"] * line["unit_price"] == line["net_amount"]
    assert line["unit_price_includes_tax"] is False


def test_tax_inclusive_single_line_is_split_from_the_invoice_not_a_rate(token):
    payload = _payload(currency="ZAR")  # 1150.00 gross, 150.00 tax, no line items
    with patch("httpx.AsyncClient") as cm:
        client = _client(cm)
        client.get = _router(lookup=_resp(200, _page([])), ledger=_resp(200, _ledger("ZA_STD")))
        client.post = AsyncMock(return_value=_resp(201, {"id": "pi-2", "total_amount": 1150.00}))
        result = _run(_adapter().post_invoice(payload))
    assert result.success
    (line,) = _post_body(client)["invoice_lines"]
    assert (line["net_amount"], line["tax_amount"], line["total_amount"]) == (
        Decimal("1000.00"),
        Decimal("150.00"),
        Decimal("1150.00"),
    )
    assert line["quantity"] == 1 and line["unit_price"] == Decimal("1000.00")


def test_untaxed_invoice_sends_no_tax_rate_and_skips_the_ledger_lookup(token):
    with patch("httpx.AsyncClient") as cm:
        client = _client(cm)
        client.get = _router(lookup=_resp(200, _page([])))
        client.post = AsyncMock(return_value=_resp(201, {"id": "pi-3", "total_amount": 80.00}))
        result = _run(_adapter().post_invoice(_payload(amount=Decimal("80.00"), tax_amount=None)))
    assert result.success
    (line,) = _post_body(client)["invoice_lines"]
    assert "tax_rate_id" not in line and "tax_amount" not in line
    assert line["total_amount"] == Decimal("80.00")


def test_ledger_without_a_tax_rate_is_refused_unless_a_default_is_configured(token):
    with patch("httpx.AsyncClient") as cm:
        client = _client(cm)
        client.get = _router(lookup=_resp(200, _page([])), ledger=_resp(200, _ledger(None)))
        client.post = AsyncMock(side_effect=AssertionError("must not post"))
        result = _run(_adapter().post_invoice(_payload()))
    assert result.message == "Sage Accounting post refused: tax_rate_unresolved"

    with patch("httpx.AsyncClient") as cm:
        client = _client(cm)
        client.get = _router(lookup=_resp(200, _page([])), ledger=_resp(200, _ledger(None)))
        client.post = AsyncMock(return_value=_resp(201, {"id": "pi-4", "total_amount": 1150.00}))
        result = _run(_adapter(default_tax_rate_id="GB_REDUCED").post_invoice(_payload()))
    assert result.success
    assert _post_body(client)["invoice_lines"][0]["tax_rate_id"] == "GB_REDUCED"


def test_existing_invoice_carrying_our_marker_short_circuits(token):
    existing = {
        "id": "pi-old",
        "vendor_reference": "BILL-77",
        "notes": "FeohLedger corr-sage-1",
        "status": {"id": "UNPAID"},
        "total_amount": 1150.00,
    }
    with patch("httpx.AsyncClient") as cm:
        client = _client(cm)
        client.get = _router(lookup=_resp(200, _page([existing])))
        client.post = AsyncMock(side_effect=AssertionError("must not create a second invoice"))
        result = _run(_adapter().post_invoice(_payload()))
    assert result.success
    assert result.erp_document_id == "pi-old"
    assert "idempotent" in result.message
    params = client.get.await_args.kwargs["params"]
    assert params["contact_id"] == VENDOR
    assert params["from_date"] == params["to_date"] == "2026-09-01"


def test_a_total_sage_changed_voids_the_invoice_and_is_not_retried(token):
    """Sage recalculates total_amount; a different one is never reported as
    posted, and the invoice just created is voided."""
    created = {"id": "pi-9", "total_amount": 1170.00}

    async def get(url, params=None, headers=None):
        if url.endswith("/purchase_invoices"):
            return _resp(200, _page([]))
        if url.endswith(f"/contacts/{VENDOR}"):
            return _active_contact()
        if "/ledger_accounts/" in url:
            return _resp(200, _ledger())
        if url.endswith("/purchase_invoices/pi-9"):
            return _resp(
                200,
                {"status": {"id": "UNPAID"}, "total_amount": 1170.0, "outstanding_amount": 1170.0},
            )
        raise AssertionError(f"unexpected GET {url}")

    with patch("httpx.AsyncClient") as cm:
        client = _client(cm)
        client.get = AsyncMock(side_effect=get)
        client.post = AsyncMock(return_value=_resp(201, created))
        client.delete = AsyncMock(return_value=httpx.Response(204))
        result = _run(_adapter().post_invoice(_payload()))

    assert not result.success and result.retryable is False
    assert result.message == (
        "Sage Accounting post failed: posted_total_mismatch (the bill was voided)"
    )
    assert client.delete.await_args.args[0].endswith("/purchase_invoices/pi-9")


def test_a_created_invoice_with_no_total_is_unconfirmed_not_success(token):
    with patch("httpx.AsyncClient") as cm:
        client = _client(cm)
        client.get = _router(lookup=_resp(200, _page([])), ledger=_resp(200, _ledger()))
        client.post = AsyncMock(return_value=_resp(201, {"id": "pi-9"}))
        result = _run(_adapter().post_invoice(_payload()))
    assert not result.success and result.retryable is False
    assert result.message.startswith("Sage Accounting post unconfirmed: posted_total_unconfirmed")


def test_existing_invoice_without_our_marker_is_refused_not_adopted(token):
    existing = {"id": "pi-manual", "vendor_reference": "BILL-77", "status": {"id": "UNPAID"}}
    with patch("httpx.AsyncClient") as cm:
        client = _client(cm)
        client.get = _router(lookup=_resp(200, _page([existing])))
        client.post = AsyncMock(side_effect=AssertionError("must not post"))
        result = _run(_adapter().post_invoice(_payload()))
    assert result.message == "Sage Accounting post refused: duplicate_document_number"


def test_a_voided_namesake_does_not_block_the_post(token):
    voided = {"id": "pi-void", "vendor_reference": "BILL-77", "status": {"id": "VOID"}}
    with patch("httpx.AsyncClient") as cm:
        client = _client(cm)
        client.get = _router(lookup=_resp(200, _page([voided])), ledger=_resp(200, _ledger()))
        client.post = AsyncMock(return_value=_resp(201, {"id": "pi-new", "total_amount": 1150.00}))
        result = _run(_adapter().post_invoice(_payload()))
    assert result.success and result.erp_document_id == "pi-new"


def test_lookup_that_never_ends_fails_closed(token):
    with patch("httpx.AsyncClient") as cm:
        client = _client(cm)
        client.get = _router(lookup=_resp(200, _page([], next_url="https://next")))
        client.post = AsyncMock(side_effect=AssertionError("must not post"))
        result = _run(_adapter().post_invoice(_payload()))
    assert result.message == "Sage Accounting post refused: idempotency_lookup_incomplete"


def test_rate_limited_lookup_fails_closed_without_posting(token):
    with patch("httpx.AsyncClient") as cm:
        client = _client(cm)
        client.get = _router(lookup=_resp(429, {}, {"Retry-After": "60"}))
        client.post = AsyncMock(side_effect=AssertionError("must not post"))
        result = _run(_adapter().post_invoice(_payload()))
    assert result.message == "Sage Accounting post failed: HTTP 429 (rate_limited)"
    assert result.raw_response == {"retry_after": "60"}


#: Sage's 422 error array, its $message echoing what we sent.
_ECHO_422 = [
    {
        "$severity": "error",
        "$dataCode": "RecordInvalid",
        "$message": "Tax number GB123456789 at 1 High Street, London is invalid",
        "$source": "contact",
    }
]


def _refusal_router(
    *,
    financial: httpx.Response | None = None,
    contact: httpx.Response | None = None,
    ledger_chart: httpx.Response | None = None,
):
    """GETs for a post whose create Sage refuses: the empty idempotency lookup,
    the ledger's tax rate, and the read-backs that explain the refusal (each
    defaulting to "nothing wrong here")."""
    financial = financial or _resp(
        200,
        {
            "year_end_lockdown_date": "2025-12-31",
            "base_currency": {"id": "GBP"},
            "multi_currency_enabled": False,
        },
    )
    # The contact is read twice: before the create, then to explain its
    # refusal. A list answers each read in turn.
    contacts = list(contact) if isinstance(contact, list) else [contact or _active_contact()]
    ledger_chart = ledger_chart or _resp(200, {"id": LEDGER, "included_in_chart": True})

    async def get(url, params=None, headers=None):
        if url.endswith("/purchase_invoices"):
            return _resp(200, _page([]))
        if url.endswith("/financial_settings"):
            return financial
        if url.endswith(f"/contacts/{VENDOR}"):
            assert params == {"attributes": "is_active,deleted_at,gdpr_obfuscated"}
            return contacts.pop(0) if len(contacts) > 1 else contacts[0]
        if url.endswith(f"/ledger_accounts/{LEDGER}"):
            if (params or {}).get("attributes") == "tax_rate":
                return _resp(200, _ledger())
            return ledger_chart
        raise AssertionError(f"unexpected GET {url}")

    return AsyncMock(side_effect=get)


def _post_refused(status: int, router=None, **payload_overrides):
    with patch("httpx.AsyncClient") as cm:
        client = _client(cm)
        client.get = router or _refusal_router()
        client.post = AsyncMock(return_value=httpx.Response(status, json=_ECHO_422))
        return _run(_adapter().post_invoice(_payload(**payload_overrides)))


def test_a_refused_create_is_coded_and_carries_no_response_body(token):
    """A 422 Sage cannot be read further is ``bill_refused``: non-retryable,
    recorded as having created nothing (QuickBooks lesson 3, decisions §285),
    and the message names nothing Sage echoed back."""
    result = _post_refused(422, vendor_tax_id="GB123456789", vendor_address="1 High Street, London")
    assert result.message == "Sage Accounting post refused: bill_refused (HTTP 422)"
    assert result.refusal_code == "bill_refused"
    assert result.retryable is False
    assert result.not_posted is True
    assert "GB123456789" not in result.message and "High Street" not in result.message


def test_a_create_inside_the_year_end_lockdown_is_period_closed(token):
    router = _refusal_router(
        financial=_resp(200, {"year_end_lockdown_date": "2026-09-01"})  # == invoice date
    )
    result = _post_refused(422, router)
    assert (result.refusal_code, result.not_posted, result.retryable) == (
        "period_closed",
        True,
        False,
    )


def test_a_foreign_currency_without_multi_currency_is_currency_not_enabled(token):
    result = _post_refused(422, currency="EUR")
    assert result.refusal_code == "currency_not_enabled"
    assert result.not_posted is True


_INACTIVE_CONTACTS = [
    # Account Status → Inactive in Sage's UI, as the live API returned it.
    _resp(200, {"id": VENDOR, "is_active": False, "system": False}),
    _resp(200, {"id": VENDOR, "deleted_at": "2026-09-02T00:00:00Z"}),
    _resp(200, {"id": VENDOR, "gdpr_obfuscated": True}),
]


@pytest.mark.parametrize("contact", _INACTIVE_CONTACTS)
def test_an_inactive_contact_is_refused_before_the_create(token, contact):
    """Sage answers a create naming an inactive supplier with a 422 (seen live,
    decisions §481), so the contact is read first and the bill never POSTed."""
    with patch("httpx.AsyncClient") as cm:
        client = _client(cm)
        client.get = _refusal_router(contact=contact)
        client.post = AsyncMock(side_effect=AssertionError("must not post"))
        result = _run(_adapter().post_invoice(_payload()))
    assert result.message == "Sage Accounting post refused: vendor_inactive"
    assert (result.refusal_code, result.retryable) == ("vendor_inactive", False)


@pytest.mark.parametrize("contact", [{"id": VENDOR}, {"id": VENDOR, "is_active": None}])
def test_a_contact_without_is_active_is_not_refused_up_front(token, contact):
    """An absent ``is_active`` is "don't know", never "inactive"."""
    with patch("httpx.AsyncClient") as cm:
        client = _client(cm)
        client.get = _router(
            lookup=_resp(200, _page([])), ledger=_resp(200, _ledger()), contact=_resp(200, contact)
        )
        client.post = AsyncMock(return_value=_resp(201, {"id": "pi-1", "total_amount": 1200.0}))
        _run(_adapter().post_invoice(_payload()))
    client.post.assert_awaited_once()


@pytest.mark.parametrize("contact", [_resp(404, {}), *_INACTIVE_CONTACTS])
def test_a_create_naming_a_gone_contact_is_vendor_inactive(token, contact):
    """The up-front read could not tell (a 404, or unreadable then), so the
    create goes ahead; its 422 is explained by the contact read back."""
    first = contact if contact.status_code == 404 else _resp(503, {})
    result = _post_refused(422, _refusal_router(contact=[first, contact]))
    assert result.refusal_code == "vendor_inactive"
    assert result.not_posted is True


def test_a_create_on_an_out_of_chart_ledger_names_our_account_code(token):
    router = _refusal_router(ledger_chart=_resp(200, {"id": LEDGER, "included_in_chart": False}))
    result = _post_refused(422, router, gl_account="5000")
    assert result.refusal_code == "account_inactive"
    assert result.refusal_params == {"accounts": ["5000"]}


def test_an_unreadable_explanation_is_never_read_as_inactive(token):
    router = _refusal_router(
        financial=_resp(500, {}), contact=_resp(503, {}), ledger_chart=_resp(500, {})
    )
    result = _post_refused(422, router)
    assert result.refusal_code == "bill_refused"


def test_a_403_create_is_purchases_not_permitted_without_further_reads(token):
    """Accounting Start has no purchase-invoice write (the Swagger's Endpoint
    Availability lists Plus and Standard only), and nothing in the v3.1 API
    reports the plan; neither does a missing Purchases role. Sage answers 403."""
    with patch("httpx.AsyncClient") as cm:
        client = _client(cm)
        client.get = _router(lookup=_resp(200, _page([])), ledger=_resp(200, _ledger()))
        client.post = AsyncMock(return_value=httpx.Response(403, json={}))
        result = _run(_adapter().post_invoice(_payload()))
    assert result.message == "Sage Accounting post refused: purchases_not_permitted (HTTP 403)"
    assert (result.not_posted, result.retryable) == (True, False)


@pytest.mark.parametrize("status", [429, 500, 503])
def test_a_create_failure_a_retry_could_change_stays_retryable_and_unknown(token, status):
    """A 5xx or 429 may have created the invoice: never coded, never not_posted."""
    with patch("httpx.AsyncClient") as cm:
        client = _client(cm)
        client.get = _router(lookup=_resp(200, _page([])), ledger=_resp(200, _ledger()))
        client.post = AsyncMock(return_value=httpx.Response(status, json={}))
        result = _run(_adapter().post_invoice(_payload()))
    assert result.refusal_code is None
    assert result.retryable is True
    assert result.not_posted is False


def test_not_connected_propagates_the_fixed_message(token):
    adapter = SageAccountingAdapter({"type": "sage_accounting", "integration_method": "direct"})
    with pytest.raises(erp_oauth.ErpNotConnectedError) as exc:
        _run(adapter.post_invoice(_payload()))
    assert str(exc.value).startswith("sage_accounting: not connected")
    assert _run(adapter.test_connection()) is False


# ---------------------------------------------------------------------------
# Status + void
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "status_id, expected",
    [
        ("DRAFT", ErpInvoiceStatus.draft),
        ("UNPAID", ErpInvoiceStatus.open),
        ("DISPUTED", ErpInvoiceStatus.open),
        ("VOID", ErpInvoiceStatus.cancelled),
        ("SOMETHING_NEW", ErpInvoiceStatus.unknown),
    ],
)
def test_status_mapping(token, status_id, expected):
    with patch("httpx.AsyncClient") as cm:
        _client(cm).get = AsyncMock(
            return_value=_resp(200, {"id": "pi-1", "status": {"id": status_id}})
        )
        assert _run(_adapter().get_invoice_status("pi-1")) is expected


_PAYMENT = {"type": "PURCHASE_PAYMENT", "amount": 1150, "contact_payment": {"id": "cp-1"}}
_CREDIT = {"type": "PURCHASE_ALLOCATION", "amount": 1150, "contact_allocation": {"id": "ca-1"}}
_REFUND = {**_PAYMENT, "negative_payment": True}


@pytest.mark.parametrize(
    "status_id, allocations, expected",
    [
        ("PAID", [_PAYMENT], ErpInvoiceStatus.paid),
        ("PAID", [_CREDIT, _PAYMENT], ErpInvoiceStatus.paid),
        # A credit note allocated to the bill also sets PAID: no money moved.
        ("PAID", [_CREDIT], ErpInvoiceStatus.settled_no_payment),
        ("PAID", [], ErpInvoiceStatus.settled_no_payment),
        ("PAID", [_REFUND], ErpInvoiceStatus.settled_no_payment),
        ("PART_PAID", [_PAYMENT], ErpInvoiceStatus.partially_paid),
        ("PART_PAID", [_CREDIT], ErpInvoiceStatus.open),
    ],
)
def test_paid_needs_a_payment_sage_records(token, status_id, allocations, expected):
    """decisions §303: ``paid`` is a claim that money left. Sage's ``total_paid``
    counts allocations and discounts too, so only a ``contact_payment`` among
    ``payments_allocations`` says so."""
    invoice = {
        "id": "pi-1",
        "status": {"id": status_id},
        "total_paid": 1150,
        "payments_allocations": allocations,
    }
    with patch("httpx.AsyncClient") as cm:
        client = _client(cm)
        client.get = AsyncMock(return_value=_resp(200, invoice))
        assert _run(_adapter().get_invoice_status("pi-1")) is expected
    params = client.get.await_args.kwargs["params"]
    assert params["show_payments_allocations"] == "true"
    assert "payments_allocations" in params["attributes"]


def test_status_unknown_on_error(token):
    with patch("httpx.AsyncClient") as cm:
        _client(cm).get = AsyncMock(return_value=_resp(404, {}))
        assert _run(_adapter().get_invoice_status("pi-1")) is ErpInvoiceStatus.unknown


def test_void_sends_a_reason_for_an_unpaid_posted_invoice(token):
    invoice = {"status": {"id": "UNPAID"}, "total_amount": 1150.0, "outstanding_amount": 1150.0}
    with patch("httpx.AsyncClient") as cm:
        client = _client(cm)
        client.get = AsyncMock(return_value=_resp(200, invoice))
        client.delete = AsyncMock(return_value=_resp(204))
        assert _run(_adapter(void_reason="Duplicate").void_invoice("pi-1")) is True
    kwargs = client.delete.await_args.kwargs
    assert client.delete.await_args.args[0].endswith("/purchase_invoices/pi-1")
    assert kwargs["params"] == {"void_reason": "Duplicate"}
    assert kwargs["headers"]["X-Business"] == BUSINESS


def test_void_deletes_a_draft_without_a_reason(token):
    with patch("httpx.AsyncClient") as cm:
        client = _client(cm)
        client.get = AsyncMock(return_value=_resp(200, {"status": {"id": "DRAFT"}}))
        client.delete = AsyncMock(return_value=_resp(204))
        assert _run(_adapter().void_invoice("pi-1")) is True
    assert client.delete.await_args.kwargs["params"] == {}


@pytest.mark.parametrize(
    "invoice",
    [
        {"status": {"id": "PAID"}, "total_amount": 10, "outstanding_amount": 0},
        {"status": {"id": "PART_PAID"}, "total_amount": 10, "outstanding_amount": 4},
        {"status": {"id": "UNPAID"}, "total_amount": 10, "outstanding_amount": 9},
    ],
)
def test_void_refuses_an_invoice_with_money_allocated(token, invoice):
    with patch("httpx.AsyncClient") as cm:
        client = _client(cm)
        client.get = AsyncMock(return_value=_resp(200, invoice))
        client.delete = AsyncMock(side_effect=AssertionError("must not void"))
        assert _run(_adapter().void_invoice("pi-1")) is False


def test_void_of_an_already_void_invoice_is_true_without_a_write(token):
    with patch("httpx.AsyncClient") as cm:
        client = _client(cm)
        client.get = AsyncMock(return_value=_resp(200, {"status": {"id": "VOID"}}))
        client.delete = AsyncMock(side_effect=AssertionError("no write needed"))
        assert _run(_adapter().void_invoice("pi-1")) is True


# ---------------------------------------------------------------------------
# Reads
# ---------------------------------------------------------------------------


def test_test_connection_reads_business_settings(token):
    with patch("httpx.AsyncClient") as cm:
        client = _client(cm)
        client.get = AsyncMock(return_value=_resp(200, {"siret": None}))
        assert _run(_adapter().test_connection()) is True
    assert client.get.await_args.args[0].endswith("/business_settings")
    assert client.get.await_args.kwargs["headers"]["X-Business"] == BUSINESS


def test_list_vendors_filters_to_suppliers_and_maps_fields(token):
    contact = {
        "id": VENDOR,
        "name": "Acme Supplies",
        "reference": "ACME001",
        "email": "ap@acme.example",
        "tax_number": "GB123456789",
        "credit_days": 30,
        "main_address": {"address_line_1": "1 High Street", "city": "London"},
    }
    system = {"id": "sys-1", "name": "HMRC", "system": True}
    with patch("httpx.AsyncClient") as cm:
        client = _client(cm)
        client.get = AsyncMock(return_value=_resp(200, _page([contact, system])))
        vendors = _run(_adapter().list_vendors())
    params = client.get.await_args.kwargs["params"]
    assert params["contact_type_id"] == "VENDOR"
    (v,) = vendors
    assert (v.erp_vendor_id, v.name, v.code) == (VENDOR, "Acme Supplies", "ACME001")
    assert v.address == "1 High Street, London"
    assert v.payment_terms == "Net 30"


def test_list_vendors_follows_next_and_raises_on_rate_limit(token):
    """A 429 on page 2 used to end the walk with page 1, which the vendor sync
    took for every vendor and unlinked the rest (§284). It raises now."""
    with patch("httpx.AsyncClient") as cm:
        client = _client(cm)
        client.get = AsyncMock(
            side_effect=[
                _resp(200, _page([{"id": "c1", "name": "One"}], next_url="https://next")),
                _resp(429, {}),
            ]
        )
        with pytest.raises(ErpListingIncomplete) as exc:
            _run(_adapter().list_vendors())
    assert exc.value.gap is ListingGap.fetch_failed
    assert [c.kwargs["params"]["page"] for c in client.get.await_args_list] == [1, 2]


def test_list_gl_accounts_past_the_sync_bound_raises(token):
    with patch("httpx.AsyncClient") as cm:
        client = _client(cm)
        client.get = AsyncMock(
            return_value=_resp(200, _page([{"id": "l1", "nominal_code": 1}], next_url="https://n"))
        )
        with pytest.raises(ErpListingIncomplete) as exc:
            _run(_adapter().list_gl_accounts())
    assert exc.value.gap is ListingGap.truncated
    assert client.get.await_count == -(-SYNC_LISTING_MAX_ROWS // 200)


def test_list_vendors_reads_is_active_false_as_inactive_and_absent_as_active(token):
    """A supplier set Inactive in Sage reads back ``is_active: false`` with no
    ``deleted_at`` (verified live, decisions §481); it used to sync active."""
    rows = [
        {"id": "c1", "name": "Live Ltd", "is_active": True},
        {"id": "c2", "name": "Inactive Ltd", "is_active": False, "system": False},
        {"id": "c3", "name": "Unknown Ltd"},
    ]
    with patch("httpx.AsyncClient") as cm:
        client = _client(cm)
        client.get = AsyncMock(return_value=_resp(200, _page(rows)))
        vendors = _run(_adapter().list_vendors())
    assert [(v.erp_vendor_id, v.active) for v in vendors] == [
        ("c1", True),
        ("c2", False),
        ("c3", True),
    ]
    assert "is_active" in client.get.await_args.kwargs["params"]["attributes"].split(",")


def test_list_vendors_strips_the_name(token):
    """Sage cut a 108-character name at 100 and kept the trailing space."""
    rows = [
        {"id": "c1", "name": "  Acme Supplies London "},
        {"id": "c2", "name": "   ", "displayed_as": " Shown As (SA01) "},
        {"id": "c3", "name": " "},
    ]
    with patch("httpx.AsyncClient") as cm:
        client = _client(cm)
        client.get = AsyncMock(return_value=_resp(200, _page(rows)))
        vendors = _run(_adapter().list_vendors())
    assert [v.name for v in vendors] == ["Acme Supplies London", "Shown As (SA01)", "c3"]


def test_list_vendors_reads_a_gdpr_obfuscated_contact_as_inactive(token):
    rows = [
        {"id": "c1", "name": "Live Ltd"},
        {"id": "c2", "name": "Obfuscated", "gdpr_obfuscated": True},
    ]
    with patch("httpx.AsyncClient") as cm:
        client = _client(cm)
        client.get = AsyncMock(return_value=_resp(200, _page(rows)))
        vendors = _run(_adapter().list_vendors())
    assert [(v.erp_vendor_id, v.active) for v in vendors] == [("c1", True), ("c2", False)]
    assert "gdpr_obfuscated" in client.get.await_args.kwargs["params"]["attributes"]


def test_list_gl_accounts_emits_out_of_chart_and_control_ledgers_inactive(token):
    """Dropping an out-of-chart ledger read as a dead link and unlinked a row
    whose ledger still exists (§284). Both chart values are asked for, since
    Sage leaves ``show_included_in_chart``'s default undocumented."""
    in_chart = [
        {"id": "l1", "nominal_code": 5000, "included_in_chart": True},
        {"id": "l2", "nominal_code": 2100, "included_in_chart": True, "is_control_account": True},
    ]
    out_of_chart = [{"id": "l3", "nominal_code": 9999, "included_in_chart": False}]

    async def get(url, params=None, headers=None):
        rows = in_chart if params["show_included_in_chart"] == "true" else out_of_chart
        return _resp(200, _page(rows))

    with patch("httpx.AsyncClient") as cm:
        _client(cm).get = AsyncMock(side_effect=get)
        accounts = _run(_adapter().list_gl_accounts())
    assert [(a.code, a.active) for a in accounts] == [
        ("5000", True),
        ("2100", False),
        ("9999", False),
    ]


def test_list_gl_accounts_maps_type_and_keeps_out_of_chart_inactive(token):
    rows = [
        {
            "id": "l1",
            "name": "Purchases",
            "nominal_code": 5000,
            "ledger_account_type": {"id": "DIRECT_EXPENSES"},
            "included_in_chart": True,
        },
        {
            "id": "l2",
            "name": "Trade Creditors",
            "nominal_code": 2100,
            "ledger_account_type": {"id": "CURRENT_LIABILITY"},
        },
        {
            "id": "l3",
            "name": "Hidden",
            "nominal_code": 9999,
            "ledger_account_type": {"id": "OVERHEADS"},
            "included_in_chart": False,
        },
    ]
    with patch("httpx.AsyncClient") as cm:
        _client(cm).get = AsyncMock(return_value=_resp(200, _page(rows)))
        accounts = _run(_adapter().list_gl_accounts())
    assert [(a.code, a.account_type, a.erp_account_id, a.active) for a in accounts] == [
        ("5000", "expense", "l1", True),
        ("2100", "liability", "l2", True),
        ("9999", "expense", "l3", False),
    ]


def test_oauth_endpoints_default_to_sage_and_honour_the_overrides(monkeypatch):
    from app.services.erp_adapters.sage_accounting import SAGE_ACCOUNTING_OAUTH as spec

    monkeypatch.setattr(settings, "erp_sage_accounting_authorize_url", "")
    monkeypatch.setattr(settings, "erp_sage_accounting_token_url", "")
    assert erp_oauth.authorize_endpoint(spec) == "https://www.sageone.com/oauth2/auth/central"
    assert erp_oauth.token_endpoint(spec) == "https://oauth.accounting.sage.com/token"

    # The operator override is what lets the connect flow run against
    # fake-erp locally (guard rail 7); each one moves only its own endpoint.
    fake = "http://localhost:12112/sage/oauth2"
    monkeypatch.setattr(settings, "erp_sage_accounting_authorize_url", f"{fake}/auth/central")
    assert erp_oauth.authorize_endpoint(spec) == f"{fake}/auth/central"
    assert erp_oauth.token_endpoint(spec) == "https://oauth.accounting.sage.com/token"
    monkeypatch.setattr(settings, "erp_sage_accounting_token_url", f"{fake}/token")
    assert erp_oauth.token_endpoint(spec) == f"{fake}/token"


def test_api_base_defaults_to_live_sage_and_honours_the_override(token, monkeypatch):
    from app.services.erp_adapters import sage_accounting

    monkeypatch.setattr(settings, "erp_sage_accounting_api_base", "")
    assert sage_accounting._api_base() == "https://api.accounting.sage.com/v3.1"

    monkeypatch.setattr(
        settings, "erp_sage_accounting_api_base", "http://localhost:12112/sage/v3.1/"
    )
    with patch("httpx.AsyncClient") as cm:
        client = _client(cm)
        client.get = AsyncMock(return_value=_resp(200, {}))
        assert _run(_adapter().test_connection()) is True
    assert client.get.await_args.args[0] == "http://localhost:12112/sage/v3.1/business_settings"


def _transport_client(handler):
    """``httpx.AsyncClient`` stand-in answering every request via ``handler``."""
    real = httpx.AsyncClient

    def factory(*args, **kwargs):
        kwargs.pop("transport", None)
        return real(*args, transport=httpx.MockTransport(handler), **kwargs)

    return factory


def _resolve_sage(body, status: int = 200):
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path.endswith("/businesses")
        return httpx.Response(status, json=body)

    with patch("httpx.AsyncClient", _transport_client(handler)):
        rows = asyncio.run(
            SageAccountingAdapter.list_external_tenants(
                access_token="tok", token_response={}, callback_params={}
            )
        )
    # The callback links on exactly one; the tests below read it the same way.
    return rows[0].id if len(rows) == 1 else None


def test_resolve_business_reads_the_one_business():
    assert _resolve_sage({"$items": [{"id": "biz-1", "name": "Acme"}]}) == "biz-1"


def test_resolve_business_never_picks_among_several():
    assert _resolve_sage({"$items": [{"id": "biz-1"}, {"id": "biz-2"}]}) is None


def test_a_malformed_business_beside_a_good_one_links_nothing():
    """Fail closed: dropping the bad row would leave one company and link it
    without the admin choosing (decisions §355)."""
    assert _resolve_sage({"$items": [{"id": "biz-1"}, {"id": "bad\nid"}]}) is None


def test_list_businesses_offers_every_business_the_login_reaches():
    """Several businesses: all of them, named, for the admin to pick from
    (decisions §355)."""

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "$items": [
                    {"id": "biz-1", "name": "Acme"},
                    {"id": "biz-2", "displayed_as": "Acme Retail"},
                ]
            },
        )

    with patch("httpx.AsyncClient", _transport_client(handler)):
        got = asyncio.run(
            SageAccountingAdapter.list_external_tenants(
                access_token="tok", token_response={}, callback_params={}
            )
        )
    assert [(c.id, c.name) for c in got] == [("biz-1", "Acme"), ("biz-2", "Acme Retail")]


def test_resolve_business_failure_is_not_connected():
    assert _resolve_sage({"$message": "nope"}, status=401) is None


def test_sage_token_endpoint_takes_credentials_in_the_body():
    assert SageAccountingAdapter.oauth_provider.token_auth == "body"


# ---------------------------------------------------------------------------
# find_posted_bill — the orphan-bill lookup (decisions §556, §576)
# ---------------------------------------------------------------------------


def _ours(**fields) -> dict:
    return {
        "id": "pi-old",
        "vendor_reference": "BILL-77",
        "notes": "FeohLedger corr-sage-1",
        "status": {"id": "UNPAID"},
        "total_amount": 1150.00,
        "currency": {"id": "GBP", "displayed_as": "Pound Sterling (GBP)"},
        **fields,
    }


def _lookup_client(cm, pages: list[httpx.Response], detail: httpx.Response | None = None):
    """GETs only: the listing answers ``pages`` in turn, the detail ``detail``.
    Any write fails the test."""
    client = _client(cm)
    listing = iter(pages)

    async def get(url, params=None, headers=None):
        if url.endswith("/purchase_invoices"):
            return next(listing)
        if "/purchase_invoices/" in url:
            assert detail is not None, f"unexpected detail read {url}"
            return detail
        raise AssertionError(f"unexpected GET {url}")

    client.get = AsyncMock(side_effect=get)
    for write in ("post", "put", "patch", "delete"):
        setattr(client, write, AsyncMock(side_effect=AssertionError(f"lookup must not {write}")))
    return client


def _find(payload: InvoicePayload | None = None):
    return _run(_adapter().find_posted_bill(payload or _payload()))


def test_the_lookup_is_offered_and_its_key_is_not_shared():
    assert SageAccountingAdapter.supports_bill_lookup is True
    assert SageAccountingAdapter.bill_lookup_key_shared is False


def test_the_lookup_finds_our_push_by_its_marker_and_reads_only(token):
    detail = _resp(
        200, {"status": {"id": "UNPAID"}, "total_amount": 1150.0, "outstanding_amount": 1150.0}
    )
    other = _ours(id="pi-other", vendor_reference="BILL-1", notes="FeohLedger corr-sage-2")
    with patch("httpx.AsyncClient") as cm:
        client = _lookup_client(cm, [_resp(200, _page([other, _ours()]))], detail)
        found = _find()
    assert found is not None
    assert found.document_id == "pi-old" and found.document_number == "BILL-77"
    assert found.amount == Decimal("1150.00") and found.currency == "GBP"
    assert found.status is ErpInvoiceStatus.open
    listing = client.get.await_args_list[0].kwargs["params"]
    # The push's own window, plus the currency link.
    assert listing["contact_id"] == VENDOR
    assert listing["from_date"] == listing["to_date"] == "2026-09-01"
    assert listing["attributes"].split(",")[-1] == "currency"
    assert client.get.await_args_list[1].args[0].endswith("/purchase_invoices/pi-old")


def test_the_lookup_reads_the_whole_window(token):
    first = _page([_ours(id=f"pi-{i}", vendor_reference=f"X{i}", notes=None) for i in range(3)])
    first["$next"] = "https://next"
    detail = _resp(200, {"status": {"id": "DRAFT"}})
    with patch("httpx.AsyncClient") as cm:
        _lookup_client(cm, [_resp(200, first), _resp(200, _page([_ours()]))], detail)
        found = _find()
    assert found is not None and found.document_id == "pi-old"
    assert found.status is ErpInvoiceStatus.draft


def test_a_status_read_that_fails_leaves_a_found_bill_unknown(token):
    with patch("httpx.AsyncClient") as cm:
        _lookup_client(cm, [_resp(200, _page([_ours()]))], _resp(503))
        found = _find()
    assert found is not None and found.status is ErpInvoiceStatus.unknown


def test_the_lookup_answers_none_when_nothing_of_ours_is_live(token):
    voided = _ours(status={"id": "VOID"})
    deleted = _ours(id="pi-del", deleted_at="2026-09-02T00:00:00Z")
    unrelated = _ours(id="pi-x", vendor_reference="BILL-1", notes=None)
    with patch("httpx.AsyncClient") as cm:
        _lookup_client(cm, [_resp(200, _page([voided, deleted, unrelated]))])
        assert _find() is None


def test_the_lookup_never_names_another_invoices_bill(token):
    """Our marker is a whole token: ``corr-sage-1`` never matches the notes of
    ``corr-sage-10``. A live bill with our supplier reference but not our
    marker is not "none" either: ours with its notes edited is not knowable
    from someone else's."""
    namesake = _ours(id="pi-10", notes="FeohLedger corr-sage-10")
    with patch("httpx.AsyncClient") as cm:
        _lookup_client(cm, [_resp(200, _page([namesake]))])
        with pytest.raises(RuntimeError):
            _find()
    elsewhere = _ours(id="pi-10", vendor_reference="BILL-9", notes="FeohLedger corr-sage-10")
    with patch("httpx.AsyncClient") as cm:
        _lookup_client(cm, [_resp(200, _page([elsewhere]))])
        assert _find() is None


def test_two_bills_carrying_our_marker_raise(token):
    with patch("httpx.AsyncClient") as cm:
        _lookup_client(cm, [_resp(200, _page([_ours(), _ours(id="pi-2")]))])
        with pytest.raises(RuntimeError):
            _find()


@pytest.mark.parametrize(
    "pages",
    [
        [_resp(429, {}, {"Retry-After": "60"})],
        [_resp(503)],
        [_resp(200, _page([], next_url="https://next"))] * 10,
        [_resp(200, _page([_ours(id="")]))],
    ],
    ids=["rate_limited", "unavailable", "past_the_page_cap", "no_id"],
)
def test_a_lookup_that_cannot_finish_raises_never_none(token, pages):
    with patch("httpx.AsyncClient") as cm:
        _lookup_client(cm, pages)
        with pytest.raises(RuntimeError):
            _find()


@pytest.mark.parametrize(
    "overrides", [{"vendor_erp_id": None}, {"invoice_date": None}, {"correlation_id": " "}]
)
def test_a_lookup_the_push_would_refuse_raises_before_any_call(token, overrides):
    with patch("httpx.AsyncClient") as cm:
        client = _lookup_client(cm, [])
        with pytest.raises(ValueError):
            _find(_payload(**overrides))
    client.get.assert_not_awaited()


# ---------------------------------------------------------------------------
# Windows for each date an earlier attempt was sent with (decisions §616)
# ---------------------------------------------------------------------------

EARLIER = date(2026, 8, 28)


def _dated_listing(by_date: dict[str, list[httpx.Response]]):
    """A listing that answers each ``from_date`` window from its own pages
    (an empty page for a date with none) and records the dates asked."""
    pages = {when: iter(responses) for when, responses in by_date.items()}
    asked: list[str] = []

    async def listing(params):
        assert params["from_date"] == params["to_date"]
        asked.append(params["from_date"])
        queue = pages.get(params["from_date"])
        return next(queue) if queue is not None else _resp(200, _page([]))

    return listing, asked


def test_the_push_finds_a_bill_posted_under_an_earlier_date_and_never_posts_again(token):
    """An earlier attempt posted under the invoice's previous date and the
    date was edited since: the push's own lookup searches that date's window
    too, adopts the bill and creates nothing."""
    listing, asked = _dated_listing({EARLIER.isoformat(): [_resp(200, _page([_ours()]))]})

    async def get(url, params=None, headers=None):
        if url.endswith("/purchase_invoices"):
            return await listing(params)
        raise AssertionError(f"unexpected GET {url}")

    with patch("httpx.AsyncClient") as cm:
        client = _client(cm)
        client.get = AsyncMock(side_effect=get)
        client.post = AsyncMock(side_effect=AssertionError("must not create a second invoice"))
        result = _run(_adapter().post_invoice(_payload(prior_invoice_dates=[EARLIER])))
    assert result.success and result.erp_document_id == "pi-old"
    assert "idempotent" in result.message
    assert asked == ["2026-09-01", EARLIER.isoformat()]


def test_the_push_refuses_a_namesake_under_an_earlier_date_without_our_marker(token):
    namesake = _ours(id="pi-hand", notes=None)
    listing, _ = _dated_listing({EARLIER.isoformat(): [_resp(200, _page([namesake]))]})

    async def get(url, params=None, headers=None):
        if url.endswith("/purchase_invoices"):
            return await listing(params)
        raise AssertionError(f"unexpected GET {url}")

    with patch("httpx.AsyncClient") as cm:
        client = _client(cm)
        client.get = AsyncMock(side_effect=get)
        client.post = AsyncMock(side_effect=AssertionError("must not post"))
        result = _run(_adapter().post_invoice(_payload(prior_invoice_dates=[EARLIER])))
    assert result.message == "Sage Accounting post refused: duplicate_document_number"


def test_the_push_fails_closed_when_an_earlier_dates_window_cannot_be_read(token):
    listing, _ = _dated_listing({EARLIER.isoformat(): [_resp(503)]})

    async def get(url, params=None, headers=None):
        if url.endswith("/purchase_invoices"):
            return await listing(params)
        raise AssertionError(f"unexpected GET {url}")

    with patch("httpx.AsyncClient") as cm:
        client = _client(cm)
        client.get = AsyncMock(side_effect=get)
        client.post = AsyncMock(side_effect=AssertionError("must not post"))
        result = _run(_adapter().post_invoice(_payload(prior_invoice_dates=[EARLIER])))
    assert not result.success


def _dated_lookup_client(cm, by_date, detail: httpx.Response | None = None):
    listing, asked = _dated_listing(by_date)
    client = _client(cm)

    async def get(url, params=None, headers=None):
        if url.endswith("/purchase_invoices"):
            return await listing(params)
        if "/purchase_invoices/" in url:
            assert detail is not None, f"unexpected detail read {url}"
            return detail
        raise AssertionError(f"unexpected GET {url}")

    client.get = AsyncMock(side_effect=get)
    for write in ("post", "put", "patch", "delete"):
        setattr(client, write, AsyncMock(side_effect=AssertionError(f"lookup must not {write}")))
    return asked


def test_the_lookup_finds_a_bill_posted_under_an_earlier_date(token):
    detail = _resp(200, {"status": {"id": "UNPAID"}, "outstanding_amount": 1150.0})
    with patch("httpx.AsyncClient") as cm:
        asked = _dated_lookup_client(
            cm, {EARLIER.isoformat(): [_resp(200, _page([_ours()]))]}, detail
        )
        found = _find(_payload(prior_invoice_dates=[EARLIER]))
    assert found is not None and found.document_id == "pi-old"
    assert asked == ["2026-09-01", EARLIER.isoformat()]


@pytest.mark.parametrize(
    "earlier_pages",
    [
        [_resp(503)],
        [_resp(200, _page([], next_url="https://next"))] * 10,
        [_resp(200, _page([_ours(id="pi-hand", notes=None)]))],
    ],
    ids=["unavailable", "past_the_page_cap", "namesake_without_marker"],
)
def test_an_earlier_dates_window_it_cannot_settle_raises_never_none(token, earlier_pages):
    with patch("httpx.AsyncClient") as cm:
        _dated_lookup_client(cm, {EARLIER.isoformat(): earlier_pages})
        with pytest.raises(RuntimeError):
            _find(_payload(prior_invoice_dates=[EARLIER]))


def test_one_bill_in_two_windows_is_counted_once(token):
    """The same invoice read in both windows (a date edited back and forth
    never makes one bill two): ours, not "more than one carries our marker"."""
    detail = _resp(200, {"status": {"id": "UNPAID"}, "outstanding_amount": 1150.0})
    with patch("httpx.AsyncClient") as cm:
        _dated_lookup_client(
            cm,
            {
                "2026-09-01": [_resp(200, _page([_ours()]))],
                EARLIER.isoformat(): [_resp(200, _page([_ours()]))],
            },
            detail,
        )
        found = _find(_payload(prior_invoice_dates=[EARLIER]))
    assert found is not None and found.document_id == "pi-old"


# -- streamed chart and vendor listings (decisions §901) ----------------------


class FakeSage:
    """``GET /contacts`` and ``/ledger_accounts`` paged by ``page`` /
    ``items_per_page`` in Sage's ``$total`` / ``$next`` / ``$items`` envelope."""

    def __init__(self, contacts=(), ledgers=()):
        self.rows = {"contacts": list(contacts), "ledger_accounts": list(ledgers)}
        self.calls: list[tuple[str, dict]] = []
        #: call number (1-based) -> a response, or an exception to raise.
        self.forced: dict[int, object] = {}

    async def get(self, url, params=None, headers=None):
        path = url.rsplit("/", 1)[-1]
        self.calls.append((path, dict(params)))
        forced = self.forced.get(len(self.calls))
        if isinstance(forced, Exception):
            raise forced
        if forced is not None:
            return forced
        rows = self.rows[path]
        if path == "ledger_accounts":
            wanted = params["show_included_in_chart"] == "true"
            rows = [r for r in rows if r["included_in_chart"] is wanted]
        size, page = params["items_per_page"], params["page"]
        start = (page - 1) * size
        more = start + size < len(rows)
        return _resp(
            200,
            {
                "$total": len(rows),
                "$page": page,
                "$next": f"/{path}?page={page + 1}&items_per_page={size}" if more else None,
                "$back": None,
                "$itemsPerPage": size,
                "$items": rows[start : start + size],
            },
        )

    def pages(self, path: str) -> list[tuple]:
        return [
            (params.get("show_included_in_chart"), params["page"])
            for called, params in self.calls
            if called == path
        ]


def _contacts(n: int, start: int = 1) -> list[dict]:
    return [{"id": f"c{i}", "name": f"Supplier {i}"} for i in range(start, start + n)]


def _ledgers(n: int, start: int = 1, in_chart: bool = True) -> list[dict]:
    return [
        {"id": f"l{i}", "nominal_code": 10_000 + i, "included_in_chart": in_chart}
        for i in range(start, start + n)
    ]


_FETCH = {"contacts": "list_vendor_page", "ledger_accounts": "list_gl_account_page"}


def _with(fake: FakeSage, call):
    with patch("httpx.AsyncClient") as cm:
        _client(cm).get = AsyncMock(side_effect=fake.get)
        return _run(call())


def _walk(fake: FakeSage, path: str, on_page=None):
    fetch = getattr(_adapter(), _FETCH[path])
    return _with(
        fake,
        lambda: read_listing_pages(
            fetch, provider="Sage Accounting", collection=path, on_partial_page=on_page
        ),
    )


def test_streamed_vendor_walk_equals_the_one_shot_listing(token):
    fake = FakeSage(contacts=_contacts(450))
    walked = _walk(fake, "contacts")
    assert fake.pages("contacts") == [(None, 1), (None, 2), (None, 3)]
    assert all(params["items_per_page"] == 200 for _, params in fake.calls)
    one_shot = _with(fake, _adapter().list_vendors)
    assert walked == one_shot and len(walked) == 450


def test_streamed_chart_walk_reads_both_passes_and_equals_the_one_shot_listing(token):
    """Only the end of the out-of-chart pass ends the walk."""
    fake = FakeSage(ledgers=_ledgers(450) + _ledgers(250, start=1000, in_chart=False))
    walked = _walk(fake, "ledger_accounts")
    assert fake.pages("ledger_accounts") == [
        ("true", 1),
        ("true", 2),
        ("true", 3),
        ("false", 1),
        ("false", 2),
    ]
    one_shot = _with(fake, _adapter().list_gl_accounts)
    assert walked == one_shot and len(walked) == 700
    assert [a.active for a in walked].count(False) == 250


def test_the_chart_cursor_names_the_pass(token):
    fake = FakeSage(ledgers=_ledgers(250) + _ledgers(1, start=1000, in_chart=False))
    adapter = _adapter()
    first = _with(fake, lambda: adapter.list_gl_account_page(None))
    assert first.next_cursor == "true:2:250" and len(first.rows) == 200
    second = _with(fake, lambda: adapter.list_gl_account_page(first.next_cursor))
    assert second.next_cursor == "false:1:0" and len(second.rows) == 50
    last = _with(fake, lambda: adapter.list_gl_account_page(second.next_cursor))
    assert last.next_cursor is None
    assert [(a.erp_account_id, a.active) for a in last.rows] == [("l1000", False)]


def test_a_walk_past_the_one_shot_bound_completes(token):
    fake = FakeSage(contacts=_contacts(SYNC_LISTING_MAX_ROWS + 1))
    with pytest.raises(ErpListingIncomplete) as exc:
        _with(fake, _adapter().list_vendors)
    assert exc.value.gap is ListingGap.truncated
    assert len(_walk(fake, "contacts")) == SYNC_LISTING_MAX_ROWS + 1


@pytest.mark.parametrize("path", ["contacts", "ledger_accounts"])
def test_an_empty_collection_is_an_empty_walk(token, path):
    assert _walk(FakeSage(), path) == []


def test_a_full_last_page_ends_on_its_total(token):
    fake = FakeSage(contacts=_contacts(400))
    assert len(_walk(fake, "contacts")) == 400
    assert fake.pages("contacts") == [(None, 1), (None, 2)]


@pytest.mark.parametrize("path", ["contacts", "ledger_accounts"])
def test_a_row_deleted_mid_walk_fails_the_walk_rather_than_skip_a_live_row(token, path):
    """Page-number paging: deleting row 5 after page one slides row 201 onto
    page one, which is never asked for again. The total falls, so the walk
    fails and the sync unlinks nothing."""
    fake = FakeSage(contacts=_contacts(450), ledgers=_ledgers(450))

    async def delete_a_read_row(_page):
        del fake.rows[path][4]

    with pytest.raises(ErpListingIncomplete) as exc:
        _walk(fake, path, on_page=delete_a_read_row)
    assert exc.value.gap is ListingGap.fetch_failed
    assert exc.value.pages_applied == 1
    assert len(fake.calls) == 2


def test_a_row_created_after_the_rows_read_is_read(token):
    fake = FakeSage(contacts=_contacts(250))
    created = iter([_contacts(1, start=999)[0]])

    async def create(_page):
        fake.rows["contacts"].extend(created)

    walked = _walk(fake, "contacts", on_page=create)
    assert len(walked) == 251 and walked[-1].erp_vendor_id == "c999"


def test_a_row_created_ahead_of_the_rows_read_repeats_one_and_skips_no_older_row(token):
    """The row pushed over the page boundary is read twice (both syncs key a
    pull by id). The new row sits on a page already read: no link can point
    at it yet, and the next sync reads it."""
    fake = FakeSage(contacts=_contacts(250))
    created = iter([_contacts(1, start=999)[0]])

    async def create(_page):
        for row in created:
            fake.rows["contacts"].insert(0, row)

    walked = _walk(fake, "contacts", on_page=create)
    ids = [v.erp_vendor_id for v in walked]
    assert len(ids) == 251 and ids.count("c200") == 2
    assert set(ids) == {f"c{i}" for i in range(1, 251)}


@pytest.mark.parametrize("path", ["contacts", "ledger_accounts"])
def test_a_first_page_with_no_next_is_the_whole_collection_without_a_total(token, path):
    """One request holds it all, the end the one-shot listing reads."""
    fake = FakeSage()
    rows = _contacts(3) if path == "contacts" else _ledgers(3)
    body = {"$next": None, "$items": rows}
    fake.forced = {1: _resp(200, body), 2: _resp(200, {"$next": None, "$items": []})}
    assert len(_walk(fake, path)) == 3


@pytest.mark.parametrize("path", ["contacts", "ledger_accounts"])
def test_a_first_page_with_no_next_and_a_larger_total_is_a_failed_read(token, path):
    """A first page cut short (200 rows of a counted 450, no `$next`) is not
    the whole collection: the absence rules must not run on it."""
    fake = FakeSage()
    rows = _contacts(200) if path == "contacts" else _ledgers(200)
    fake.forced = {1: _resp(200, {"$total": 450, "$next": None, "$items": rows})}
    with pytest.raises(ErpListingIncomplete) as exc:
        _walk(fake, path)
    assert exc.value.gap is ListingGap.fetch_failed
    assert exc.value.pages_applied == 0


def _second_pages() -> list:
    more = "/contacts?page=3"
    return [
        _resp(503, {}),
        _resp(429, {}),
        httpx.Response(200, content=b"not json"),
        httpx.Response(200, content=b""),
        _resp(200, {"$total": 450, "$next": more}),
        _resp(200, {"$total": 450, "$next": more, "$items": {"id": "c201"}}),
        _resp(200, {"$total": 450, "$next": more, "$items": ["x"] * 200}),
        # No total, or one that is not a whole number.
        _resp(200, {"$next": more, "$items": _contacts(200, 201)}),
        _resp(200, {"$next": None, "$items": _contacts(50, 201)}),
        _resp(200, {"$total": "450", "$next": more, "$items": _contacts(200, 201)}),
        _resp(200, {"$total": True, "$next": None, "$items": _contacts(1, 201)}),
        _resp(200, {"$total": 450.0, "$next": more, "$items": _contacts(200, 201)}),
        # The total fell: a row went before this page.
        _resp(200, {"$total": 449, "$next": more, "$items": _contacts(200, 201)}),
        # Short before the total, with and without a next page.
        _resp(200, {"$total": 450, "$next": more, "$items": _contacts(50, 201)}),
        _resp(200, {"$total": 450, "$next": None, "$items": _contacts(50, 201)}),
        _resp(200, {"$total": 450, "$next": None, "$items": []}),
        # More rows than counted.
        _resp(200, {"$total": 450, "$next": None, "$items": _contacts(260, 201)}),
        # $next contradicts the count: a full page the total says is not the
        # last with no next, and a last page that names one.
        _resp(200, {"$total": 450, "$next": None, "$items": _contacts(200, 201)}),
        _resp(200, {"$total": 400, "$next": more, "$items": _contacts(200, 201)}),
        httpx.ConnectError("down"),
    ]


@pytest.mark.parametrize("index", range(len(_second_pages())))
@pytest.mark.parametrize("path", ["contacts", "ledger_accounts"])
def test_an_unusable_later_page_is_a_failed_read_never_an_end(token, path, index):
    fake = FakeSage()
    first = _contacts(200) if path == "contacts" else _ledgers(200)
    fake.forced = {
        1: _resp(200, {"$total": 450, "$next": "/x?page=2", "$items": first}),
        2: _second_pages()[index],
    }
    applied: list[int] = []

    async def on_page(rows):
        applied.append(len(rows))

    with pytest.raises(ErpListingIncomplete) as exc:
        _walk(fake, path, on_page=on_page)
    assert exc.value.gap is ListingGap.fetch_failed
    assert exc.value.pages_applied == 1 and applied == [200]
    assert len(fake.calls) == 2


def test_an_unusable_out_of_chart_page_fails_the_chart_walk(token):
    """The in-chart pass alone is not the chart."""
    fake = FakeSage(ledgers=_ledgers(3))
    fake.forced = {2: _resp(503, {})}
    with pytest.raises(ErpListingIncomplete) as exc:
        _walk(fake, "ledger_accounts")
    assert exc.value.gap is ListingGap.fetch_failed
    assert fake.pages("ledger_accounts") == [("true", 1), ("false", 1)]


@pytest.mark.parametrize(
    "cursor", ["", "1:450", "2", "2:200", "3:400", "2:-1", "02:450", "2:0450", "a:b", "2:450 "]
)
def test_a_vendor_cursor_never_issued_sends_nothing(token, cursor):
    fake = FakeSage(contacts=_contacts(450))
    with pytest.raises(ErpListingIncomplete) as exc:
        _with(fake, lambda: _adapter().list_vendor_page(cursor))
    assert exc.value.gap is ListingGap.fetch_failed
    assert fake.calls == []


@pytest.mark.parametrize(
    "cursor",
    ["", "2:450", "true:1:0", "false:1:5", "true:2:200", "TRUE:2:450", "maybe:2:450", "false:2"],
)
def test_a_chart_cursor_never_issued_sends_nothing(token, cursor):
    fake = FakeSage(ledgers=_ledgers(450))
    with pytest.raises(ErpListingIncomplete) as exc:
        _with(fake, lambda: _adapter().list_gl_account_page(cursor))
    assert exc.value.gap is ListingGap.fetch_failed
    assert fake.calls == []

"""Business Central holds a bill to the company's own Amount Rounding Precision.

BC rounds a purchase line to the precision the company set for the currency
(API v2.0 ``currency.amountRoundingPrecision``), which an admin may have left
at 0.01 for a three-decimal currency. Before the draft is created, a push with
an amount finer than the cent reads it once and refuses
``line_amount_precision`` off it. A currency BC does not list (usually the local
currency) gets §844's ISO check only, and the draft's total check is the
backstop for it and for a precision coarser than the cent (decisions §851).

The adapter runs against tools/fake-erp in-process (``httpx.ASGITransport``),
whose Currencies list is EUR at 0.01 and KWD at 0.001, with USD (its LCY)
unlisted.
"""

from __future__ import annotations

import asyncio
from datetime import date
from decimal import Decimal

import httpx
import pytest

from app.config import settings
from app.services.erp_adapters import dynamics_365_bc as bc
from app.services.erp_adapters.amount_precision import LINE_AMOUNT_PRECISION
from app.services.erp_adapters.base import (
    POSTED_TOTAL_MISMATCH,
    ErpPostResult,
    InvoicePayload,
    LineItemPayload,
)
from app.services.erp_adapters.dynamics_365_bc import (
    BusinessCentralAdapter,
    _bc_line,
    _BcLines,
    _read_rounding_precision,
)
from tests.fake_erp_module import load_fake_erp

API_BASE = "http://fake-erp.test/d365"
VENDOR = "5d115c9c-44e3-ea11-bb43-000d3a2feca1"
ACCOUNT = "a6100000-0000-0000-0000-000000006100"
_REAL_ASYNC_CLIENT = httpx.AsyncClient


@pytest.fixture
def fake(monkeypatch):
    """A fresh fake-erp as the adapter's only transport; every request is
    recorded as ``(method, path, query)``."""
    module = load_fake_erp()
    module.STATE = module._fresh_state()
    monkeypatch.setattr(settings, "erp_d365_api_base", API_BASE)
    monkeypatch.setattr(settings, "erp_d365_token_url", "http://fake-erp.test/d365/oauth2/token")
    transport = httpx.ASGITransport(app=module.app)
    calls: list[tuple[str, str, str]] = []

    async def record(request):
        calls.append((request.method, request.url.path, request.url.query.decode()))

    def client(*args, **kwargs):
        kwargs.setdefault("transport", transport)
        kwargs.setdefault("event_hooks", {"request": [record]})
        return _REAL_ASYNC_CLIENT(*args, **kwargs)

    monkeypatch.setattr(bc.httpx, "AsyncClient", client)
    module.calls = calls
    return module


def _adapter() -> BusinessCentralAdapter:
    return BusinessCentralAdapter(
        {
            "tenant_id": "tid",
            "client_id": "cid",
            "client_secret": "sec",
            "environment": "sandbox",
            "company_id": "fake-co",
        }
    )


def _payload(amount: Decimal, currency: str = "KWD", **overrides) -> InvoicePayload:
    base = dict(
        correlation_id="corr-bc-rounding",
        invoice_number="INV-ROUND-1",
        vendor_name="Fake BC Vendor A",
        amount=amount,
        currency=currency,
        invoice_date=date(2026, 1, 1),
        due_date=date(2026, 1, 31),
        vendor_erp_id=VENDOR,
        gl_account_erp_id=ACCOUNT,
        description="Office supplies",
    )
    base.update(overrides)
    return InvoicePayload(**base)


def _currency_reads(fake) -> list[str]:
    return [query for method, path, query in fake.calls if path.endswith("/currencies")]


def _creates(fake) -> int:
    return sum(
        1
        for method, path, _q in fake.calls
        if method == "POST" and path.endswith("/purchaseInvoices")
    )


def _set_precision(fake, monkeypatch, code: str, precision) -> None:
    rows = [dict(row) for row in fake.D365_CURRENCIES if row["code"] != code]
    if precision is not None:
        rows.append({"id": f"cur-{code}", "code": code, "amountRoundingPrecision": precision})
    monkeypatch.setattr(fake, "D365_CURRENCIES", rows)


# --- the company keeps the fils: the bill posts as approved -----------------


def test_a_fils_bill_posts_when_the_company_keeps_the_fils(fake):
    result = asyncio.run(_adapter().post_invoice(_payload(Decimal("115.005"))))

    assert result.success, result.message
    (record,) = fake.STATE["d365_invoices"].values()
    assert Decimal(str(record["purchaseInvoiceLines"][0]["unitCost"])) == Decimal("115.005")
    # One read, filtered on the bill's currency.
    assert len(_currency_reads(fake)) == 1
    assert httpx.QueryParams(_currency_reads(fake)[0])["$filter"] == "code eq 'KWD'"


# --- the company keeps the cent: refused before any draft --------------------


def test_a_fils_bill_is_refused_when_the_company_left_the_currency_at_the_cent(fake, monkeypatch):
    _set_precision(fake, monkeypatch, "KWD", 0.01)
    result = asyncio.run(_adapter().post_invoice(_payload(Decimal("115.005"))))

    assert not result.success and not result.retryable
    assert result.refusal_code == LINE_AMOUNT_PRECISION
    assert result.not_posted is True
    assert _creates(fake) == 0
    assert fake.STATE["d365_invoices"] == {}


def test_a_fils_line_is_refused_even_when_the_header_is_on_the_cent(fake, monkeypatch):
    _set_precision(fake, monkeypatch, "KWD", 0.01)
    payload = _payload(
        Decimal("115.000"),
        line_items=[
            LineItemPayload(line_number=1, total=Decimal("57.495"), gl_account_erp_id=ACCOUNT),
            LineItemPayload(line_number=2, total=Decimal("57.505"), gl_account_erp_id=ACCOUNT),
        ],
    )
    result = asyncio.run(_adapter().post_invoice(payload))

    assert result.refusal_code == LINE_AMOUNT_PRECISION
    assert _creates(fake) == 0


def _deletes(fake) -> int:
    return sum(1 for method, _path, _q in fake.calls if method == "DELETE")


def test_a_precision_coarser_than_the_cent_is_left_to_the_draft_total_check(fake, monkeypatch):
    """No read for a bill on the cent: a coarser precision (EUR at 1) makes BC
    round the draft, and the total check refuses it and deletes the draft."""
    _set_precision(fake, monkeypatch, "EUR", 1)
    result = asyncio.run(_adapter().post_invoice(_payload(Decimal("100.50"), "EUR")))

    assert result.refusal_code == POSTED_TOTAL_MISMATCH
    assert _currency_reads(fake) == []
    assert _creates(fake) == 1 and _deletes(fake) == 1
    assert fake.STATE["d365_invoices"] == {}


def test_a_whole_amount_off_a_grid_above_one_is_caught_too(fake, monkeypatch):
    """12 is whole but not a multiple of 5: BC books 10, so the draft's total
    check refuses it (the read is skipped, not the protection)."""
    _set_precision(fake, monkeypatch, "EUR", 5)
    result = asyncio.run(_adapter().post_invoice(_payload(Decimal("12.00"), "EUR")))

    assert result.refusal_code == POSTED_TOTAL_MISMATCH
    assert fake.STATE["d365_invoices"] == {}


def test_a_whole_amount_off_a_grid_above_one_is_refused_when_read(monkeypatch):
    """When the read happens (a fils amount elsewhere on the bill), the grid
    is a multiple, not a count of places: 12 on a 5 grid is refused."""
    _with_precision(monkeypatch, Decimal("5"))
    lines = _lines(["12.000", "3.005"], None)
    checked = asyncio.run(_adapter()._bc_rounding_refusal({}, _payload(Decimal("15.005")), lines))
    assert isinstance(checked, ErpPostResult)
    assert checked.refusal_code == LINE_AMOUNT_PRECISION


def test_a_multiple_of_the_stated_precision_posts(fake, monkeypatch):
    """A multiple of the precision, not just fewer places: 0.005 keeps 115.005
    and refuses 115.003."""
    _set_precision(fake, monkeypatch, "KWD", 0.005)
    result = asyncio.run(_adapter().post_invoice(_payload(Decimal("115.005"))))
    assert result.success, result.message

    fake.STATE = fake._fresh_state()
    result = asyncio.run(
        _adapter().post_invoice(_payload(Decimal("115.003"), invoice_number="INV-2"))
    )
    assert result.refusal_code == LINE_AMOUNT_PRECISION
    assert _creates(fake) == 1  # the first push's only


# --- the currency is not on BC's Currencies list: §844's check only ----------


def test_an_unlisted_currency_that_keeps_the_fils_posts(fake, monkeypatch):
    """The LCY is normally not on the Currencies list, and API v2.0's General
    Ledger Setup does not expose its precision. A KWD company whose ledger
    keeps the fils posts its fils bill, as under §844."""
    _set_precision(fake, monkeypatch, "KWD", None)
    monkeypatch.setattr(fake, "D365_LCY_ROUNDING_PRECISION", Decimal("0.001"))
    result = asyncio.run(_adapter().post_invoice(_payload(Decimal("115.005"))))

    assert result.success, result.message
    assert len(_currency_reads(fake)) == 1


def test_an_unlisted_currency_left_at_the_cent_is_refused_by_the_total_check(fake, monkeypatch):
    """The same bill where the ledger keeps the cent: BC rounds the draft to
    115.01, the total check refuses it and the draft is deleted."""
    _set_precision(fake, monkeypatch, "KWD", None)
    result = asyncio.run(_adapter().post_invoice(_payload(Decimal("115.005"))))

    assert result.refusal_code == POSTED_TOTAL_MISMATCH
    assert _creates(fake) == 1 and _deletes(fake) == 1
    assert fake.STATE["d365_invoices"] == {}


def test_an_unlisted_currency_lets_the_net_reprice_proceed(monkeypatch):
    _with_precision(monkeypatch, None)
    created: list[list[dict]] = []

    async def create(self, payload, lines, headers, own=None):
        created.append(lines)
        return ErpPostResult(success=False, message="stop here")

    monkeypatch.setattr(BusinessCentralAdapter, "_create_draft", create)
    lines = _lines(["115.000"], ["100.005"])
    asyncio.run(_adapter()._reprice_to_net(_payload(Decimal("115.000")), lines, {}))
    assert created == [lines.net]


# --- BC lists the currency but states no usable precision: the cent --------


@pytest.mark.parametrize("stated", [None, 0, -0.001, "not a number", "", True])
def test_an_unusable_stated_precision_is_the_cent(fake, monkeypatch, stated):
    rows = [r for r in fake.D365_CURRENCIES if r["code"] != "KWD"]
    rows.append({"id": "cur-kwd", "code": "KWD", "amountRoundingPrecision": stated})
    monkeypatch.setattr(fake, "D365_CURRENCIES", rows)
    result = asyncio.run(_adapter().post_invoice(_payload(Decimal("115.005"))))
    assert result.refusal_code == LINE_AMOUNT_PRECISION


def test_several_rows_for_the_code_are_the_cent(fake, monkeypatch):
    rows = [
        *fake.D365_CURRENCIES,
        {"id": "cur-kwd-2", "code": "KWD", "amountRoundingPrecision": 0.001},
    ]
    monkeypatch.setattr(fake, "D365_CURRENCIES", rows)
    result = asyncio.run(_adapter().post_invoice(_payload(Decimal("115.005"))))
    assert result.refusal_code == LINE_AMOUNT_PRECISION


# --- a failed read stops the push, retryably, with no draft ------------------


def _response(status: int, content: bytes = b"") -> httpx.Response:
    return httpx.Response(status, content=content)


@pytest.mark.parametrize(("status", "retryable"), [(503, True), (429, True), (403, False)])
def test_a_failed_read_is_the_http_failure_and_makes_no_draft(fake, monkeypatch, status, retryable):
    async def failing(self, headers, currency):
        return _read_rounding_precision(_response(status))

    monkeypatch.setattr(BusinessCentralAdapter, "_rounding_precision", failing)
    result = asyncio.run(_adapter().post_invoice(_payload(Decimal("115.005"))))

    assert not result.success
    assert result.retryable is retryable
    assert result.refusal_code is None
    assert _creates(fake) == 0


def test_an_unreadable_200_is_a_retryable_failure_not_the_cent():
    for content in (b"not json", b'{"value": {}}', b"[]"):
        result = _read_rounding_precision(_response(200, content))
        assert not isinstance(result, Decimal)
        assert result.success is False and result.retryable is True


def test_the_precision_is_read_exactly():
    body = b'{"value": [{"code": "KWD", "amountRoundingPrecision": 0.001}]}'
    assert _read_rounding_precision(_response(200, body)) == Decimal("0.001")
    assert _read_rounding_precision(_response(200, b'{"value": []}')) is None


# --- no read when it cannot matter; one read per push ------------------------


@pytest.mark.parametrize(
    ("amount", "currency"), [(Decimal("115.000"), "KWD"), (Decimal("100.25"), "EUR")]
)
def test_a_bill_on_the_cent_makes_no_read(fake, amount, currency):
    result = asyncio.run(_adapter().post_invoice(_payload(amount, currency)))
    assert result.success, result.message
    assert _currency_reads(fake) == []


def test_the_precision_is_read_once_per_push(fake):
    adapter = _adapter()
    adapter._push_precision = {}
    headers = {"Authorization": f"Bearer {fake.D365_TOKEN}"}
    first = asyncio.run(adapter._rounding_precision(headers, "KWD"))
    second = asyncio.run(adapter._rounding_precision(headers, "kwd"))
    assert first == second == Decimal("0.001")
    assert len(_currency_reads(fake)) == 1


def test_each_push_reads_afresh(fake, monkeypatch):
    """The cache never outlives a push: an admin's change is seen next time."""
    adapter = _adapter()
    assert asyncio.run(adapter.post_invoice(_payload(Decimal("115.005")))).success
    _set_precision(fake, monkeypatch, "KWD", 0.01)
    fake.STATE = fake._fresh_state()
    result = asyncio.run(adapter.post_invoice(_payload(Decimal("115.005"))))
    assert result.refusal_code == LINE_AMOUNT_PRECISION


# --- the net reprice is held to the same grid ---------------------------------


def _lines(gross: list[str], net: list[str] | None) -> _BcLines:
    return _BcLines(
        gross=[_bc_line(ACCOUNT, Decimal(a), "x") for a in gross],
        net=None if net is None else [_bc_line(ACCOUNT, Decimal(a), "x") for a in net],
    )


def _with_precision(monkeypatch, precision: Decimal | None) -> list[str]:
    asked: list[str] = []

    async def stated(self, headers, currency):
        asked.append(currency)
        return precision

    monkeypatch.setattr(BusinessCentralAdapter, "_rounding_precision", stated)
    return asked


def test_a_net_line_off_the_grid_drops_the_net_set(monkeypatch):
    _with_precision(monkeypatch, Decimal("0.01"))
    lines = _lines(["115.000"], ["100.005"])
    checked = asyncio.run(_adapter()._bc_rounding_refusal({}, _payload(Decimal("115.000")), lines))
    assert isinstance(checked, _BcLines)
    assert checked.gross == lines.gross
    assert checked.net is None and checked.net_refusal == LINE_AMOUNT_PRECISION


def test_lines_on_the_grid_are_returned_unchanged(monkeypatch):
    _with_precision(monkeypatch, Decimal("0.001"))
    lines = _lines(["115.005"], ["100.005"])
    checked = asyncio.run(_adapter()._bc_rounding_refusal({}, _payload(Decimal("115.005")), lines))
    assert checked is lines


def test_the_reprice_refuses_a_net_off_the_grid_before_creating_it(monkeypatch):
    """A found draft of ours repriced to net: the gross draft is already
    deleted, so the refusal leaves nothing in BC and no second draft is made."""
    _with_precision(monkeypatch, Decimal("0.01"))

    async def no_create(*_args, **_kwargs):
        raise AssertionError("no draft is created at a net BC would round")

    monkeypatch.setattr(BusinessCentralAdapter, "_create_draft", no_create)
    result = asyncio.run(
        _adapter()._reprice_to_net(
            _payload(Decimal("115.000")), _lines(["115.000"], ["100.005"]), {}
        )
    )
    assert result.success is False and result.retryable is False
    assert result.refusal_code == LINE_AMOUNT_PRECISION


def test_a_vat_company_drops_a_net_off_the_grid_and_refuses(fake, monkeypatch):
    """End to end: BC taxes the gross draft on top, the net set is off the
    company's grid, so the draft is deleted and the push refused with the
    precision code rather than reposted at a net BC would round."""
    _set_precision(fake, monkeypatch, "KWD", 0.01)
    adapter = BusinessCentralAdapter({**_adapter().config, "company_id": "fake-vat-co"})
    payload = _payload(Decimal("120.000"), tax_amount=Decimal("20.005"))
    result = asyncio.run(adapter.post_invoice(payload))

    assert result.refusal_code == LINE_AMOUNT_PRECISION
    assert fake.STATE["d365_invoices"] == {}


def test_the_create_body_carries_the_fils_exactly(fake):
    asyncio.run(_adapter().post_invoice(_payload(Decimal("115.005"))))
    (record,) = fake.STATE["d365_invoices"].values()
    assert record["totalAmountIncludingTax"] == 115.005

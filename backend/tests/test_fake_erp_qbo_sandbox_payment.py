"""fake-erp's QuickBooks sandbox company, from the consent screen to a paid bill.

The day-one journey (``frontend/tests-e2e/day-one/``) takes a first customer
through this company: connect in the browser, push a bill, a person pays it in
QuickBooks, the status comes back (decisions §938). Its stack is slow and runs
only in CI's day-one job, so the fake's half is proved here: the REAL adapter
over the fake's own app, in-process.
"""

from __future__ import annotations

import base64
import dataclasses
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from unittest.mock import AsyncMock, patch
from urllib.parse import parse_qs, urlparse

import httpx
import pytest

from app.config import settings
from app.services import erp_oauth
from app.services.erp_adapters import quickbooks_online
from app.services.erp_adapters.base import ErpBillState, InvoicePayload
from app.services.erp_adapters.quickbooks_online import QuickBooksOnlineAdapter
from tests.fake_erp_module import load_fake_erp

_BASE = "http://fake-erp.test"
_CALLBACK = "http://localhost:8000/api/erp/oauth/callback"
_REAL_CLIENT = httpx.AsyncClient

#: Norton Lumber and Building Materials, and Job Expenses:Job Materials.
_VENDOR, _ACCOUNT = "46", "63"


@pytest.fixture
def fake(monkeypatch):
    module = load_fake_erp()
    monkeypatch.setattr(module, "STATE", module._fresh_state())
    monkeypatch.setattr(module.qbo_sandbox, "STATE", module.qbo_sandbox._fresh())
    return module


@pytest.fixture
async def browser(fake):
    async with _REAL_CLIENT(transport=httpx.ASGITransport(app=fake.app), base_url=_BASE) as client:
        yield client


async def _consent(browser: httpx.AsyncClient, fake, realm: str | None) -> dict[str, str]:
    """The consent hop a browser makes; the callback's query parameters."""
    resp = await browser.get(
        "/qbo/oauth2/authorize",
        params={"client_id": fake.QBO_CLIENT_ID, "redirect_uri": _CALLBACK, "state": "s"},
        headers={"cookie": f"{fake.QBO_REALM_COOKIE}={realm}"} if realm else {},
    )
    assert resp.status_code == 302, resp.text
    location = urlparse(resp.headers["location"])
    assert f"{location.scheme}://{location.netloc}{location.path}" == _CALLBACK
    return {k: v[0] for k, v in parse_qs(location.query).items()}


@pytest.fixture
async def adapter(browser, fake, monkeypatch):
    """The real adapter, connected to the sandbox company the way a browser
    connects it (the token lifecycle itself is the e2e's)."""
    returned = await _consent(browser, fake, fake.qbo_sandbox.REALM)
    assert returned["realmId"] == fake.qbo_sandbox.REALM
    basic = base64.b64encode(f"{fake.QBO_CLIENT_ID}:{fake.QBO_CLIENT_SECRET}".encode()).decode()
    granted = await browser.post(
        "/qbo/oauth2/token",
        data={
            "grant_type": "authorization_code",
            "code": returned["code"],
            "redirect_uri": _CALLBACK,
        },
        headers={"authorization": f"Basic {basic}"},
    )
    assert granted.status_code == 200, granted.text
    monkeypatch.setattr(settings, "erp_qbo_api_base", f"{_BASE}/qbo")
    transport = httpx.ASGITransport(app=fake.app)
    with (
        patch.object(
            erp_oauth,
            "get_access_token",
            new=AsyncMock(return_value=granted.json()["access_token"]),
        ),
        patch.object(
            quickbooks_online.httpx,
            "AsyncClient",
            lambda *a, **k: _REAL_CLIENT(*a, **{**k, "transport": transport}),
        ),
    ):
        yield QuickBooksOnlineAdapter(
            {
                "type": "quickbooks_online",
                "integration_method": "direct",
                "oauth": {
                    "provider": "quickbooks_online",
                    "external_tenant_id": fake.qbo_sandbox.REALM,
                },
            }
        )


_BILL = InvoicePayload(
    correlation_id="0d9f7e0a-1111-4222-8333-444455556666",
    invoice_number="NL-2041",
    vendor_name="Norton Lumber and Building Materials",
    amount=Decimal("412.37"),
    invoice_date=date(2026, 12, 1),
    due_date=date(2026, 12, 31),
    vendor_erp_id=_VENDOR,
    gl_account="Job Expenses:Job Materials",
    gl_account_erp_id=_ACCOUNT,
)


async def _push(adapter, **changes) -> str:
    posted = await adapter.post_invoice(dataclasses.replace(_BILL, **changes))
    assert posted.success, posted.message
    return posted.erp_document_id


async def test_without_the_cookie_the_browser_reaches_the_default_company(browser, fake):
    assert (await _consent(browser, fake, None))["realmId"] == fake.QBO_REALM


async def test_a_bill_a_person_pays_reads_paid_at_what_left(adapter, browser):
    bill_id = await _push(adapter)
    before = await adapter.bill_report(bill_id)
    assert before.state is ErpBillState.open

    paid = await browser.post("/__qbo/pay-bill", json={"id": bill_id, "txn_date": "2026-12-20"})
    assert paid.status_code == 200, paid.text

    report = await adapter.bill_report(bill_id)
    assert report.state is ErpBillState.paid
    assert (report.paid_amount, report.paid_currency) == (Decimal("412.37"), "USD")
    assert report.paid_on == date(2026, 12, 20)
    assert report.external_payment_ids == (paid.json()["payment_id"],)
    assert not report.paid_only_by_us and not report.settled_by_credit


async def test_part_of_a_bill_can_be_paid(adapter, browser):
    bill_id = await _push(adapter)
    await browser.post("/__qbo/pay-bill", json={"id": bill_id, "amount": 100})
    assert (await adapter.bill_report(bill_id)).state is ErpBillState.partially_paid


async def test_the_sweeps_change_feed_names_the_paid_bill(adapter, browser):
    bill_id = await _push(adapter)
    other = await _push(
        adapter, correlation_id="0d9f7e0a-1111-4222-8333-000000000002", invoice_number="NL-2042"
    )
    paid = await browser.post("/__qbo/pay-bill", json={"id": bill_id})

    now = datetime.now(UTC)
    assert set(await adapter.changed_bills(now - timedelta(minutes=5))) == {bill_id, other}
    assert await adapter.changed_bills(now + timedelta(minutes=5)) == []
    assert await adapter.bills_for_payment(paid.json()["payment_id"]) == [bill_id]


async def test_paying_a_bill_neither_company_holds_is_a_404(browser, fake):
    resp = await browser.post("/__qbo/pay-bill", json={"id": "999"})
    assert resp.status_code == 404

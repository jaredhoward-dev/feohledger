"""International-tax compute + rules + rate endpoints (realdb).

Exercises the HTTP surface end-to-end: auth gating, the org-config →
rate-adapter wiring, and the VAT/GST/withholding/rules/rate routes.
"""

from __future__ import annotations

import pytest


@pytest.mark.asyncio
async def test_rules_list_and_detail(realdb):
    try:
        client = realdb.client(key="a", role="ap_clerk")
        async with client:
            resp = await client.get("/api/international-tax/rules")
            assert resp.status_code == 200, resp.text
            codes = {r["country_code"] for r in resp.json()}
            assert {"GB", "DE", "AU", "IN", "CA"} <= codes

            detail = await client.get("/api/international-tax/rules/AU")
            assert detail.status_code == 200
            assert detail.json()["regime"] == "gst"
            assert detail.json()["registration_label"] == "ABN"

            missing = await client.get("/api/international-tax/rules/ZZ")
            assert missing.status_code == 404
    finally:
        await realdb.cleanup()


@pytest.mark.asyncio
async def test_rate_lookup_uses_mock_default(realdb):
    try:
        client = realdb.client(key="a", role="ap_manager")
        async with client:
            resp = await client.get("/api/international-tax/rate/GB")
            assert resp.status_code == 200, resp.text
            body = resp.json()
            assert body["provider"] == "mock"
            assert body["rate"] == "20"
            assert body["regime"] == "vat"
    finally:
        await realdb.cleanup()


@pytest.mark.asyncio
async def test_vat_endpoint_reverse_charge(realdb):
    try:
        client = realdb.client(key="a", role="ap_manager")
        async with client:
            resp = await client.post(
                "/api/international-tax/vat",
                json={
                    "net_amount": "1000",
                    "currency": "EUR",
                    "supplier_country": "DE",
                    "buyer_country": "FR",
                    "buyer_vat_registered": True,
                },
            )
            assert resp.status_code == 200, resp.text
            body = resp.json()
            assert body["reverse_charge"] is True
            assert body["vat_payable"] == 0.0
            # Reportable VAT is self-accounted at the BUYER's (FR) domestic
            # rate — 20% of 1000 = 200 — not the supplier's (DE) 19% = 190.
            # See GH #165.
            assert body["reportable_vat"] == 200.0
            assert body["vat_amount"] == 190.0
    finally:
        await realdb.cleanup()


@pytest.mark.asyncio
async def test_vat_endpoint_reverse_charge_uses_buyer_country_rate_issue_165(realdb):
    # Regression for GH #165: the endpoint resolves a SECOND rate for
    # buyer_country and reports at the buyer's rate under reverse charge,
    # not the supplier's. Mock adapter rates: DE 19%, FR 20%.
    try:
        client = realdb.client(key="a", role="ap_manager")
        async with client:
            resp = await client.post(
                "/api/international-tax/vat",
                json={
                    "net_amount": "1000",
                    "currency": "EUR",
                    "supplier_country": "DE",
                    "buyer_country": "FR",
                    "buyer_vat_registered": True,
                },
            )
            assert resp.status_code == 200, resp.text
            body = resp.json()
            assert body["reverse_charge"] is True
            assert body["vat_rate"] == "19"
            assert body["vat_amount"] == 190.0
            assert body["reportable_vat"] == 200.0
            assert body["reportable_vat"] != body["vat_amount"]
    finally:
        await realdb.cleanup()


@pytest.mark.asyncio
async def test_gst_endpoint_india_split(realdb):
    try:
        client = realdb.client(key="a", role="ap_clerk")
        async with client:
            resp = await client.post(
                "/api/international-tax/gst",
                json={"net_amount": "1000", "currency": "INR", "country": "IN"},
            )
            assert resp.status_code == 200, resp.text
            body = resp.json()
            assert body["gst_amount"] == 180.0
            assert body["components"]["cgst"] == 90.0
            assert body["components"]["sgst"] == 90.0
    finally:
        await realdb.cleanup()


@pytest.mark.asyncio
async def test_withholding_endpoint(realdb):
    try:
        client = realdb.client(key="a", role="ap_manager")
        async with client:
            resp = await client.post(
                "/api/international-tax/withholding",
                json={
                    "gross_amount": "1000",
                    "currency": "AUD",
                    "supplier_country": "AU",
                    "category": "no_abn",
                },
            )
            assert resp.status_code == 200, resp.text
            body = resp.json()
            assert body["withholding_amount"] == 470.0
            assert body["net_payable"] == 530.0
    finally:
        await realdb.cleanup()


@pytest.mark.asyncio
async def test_compute_endpoints_require_auth(realdb):
    try:
        client = realdb.client(key="a", role=None)
        async with client:
            resp = await client.post(
                "/api/international-tax/vat",
                json={"net_amount": "100", "currency": "GBP", "supplier_country": "GB"},
            )
            assert resp.status_code == 401
    finally:
        await realdb.cleanup()


@pytest.mark.asyncio
async def test_calculators_label_and_round_in_the_requested_currency(realdb):
    """A figure is labelled with the currency the caller states, never the
    supplier country's. A German supplier invoicing in USD came back labelled
    EUR (`rule.currency`); a yen amount came back with a fraction. Now the
    response echoes the request's currency and rounds to its minor unit
    (decisions §622), and a request without one is a 422."""
    try:
        client = realdb.client(key="a", role="ap_manager")
        async with client:
            usd = await client.post(
                "/api/international-tax/vat",
                json={"net_amount": "1000", "currency": "usd", "supplier_country": "DE"},
            )
            jpy_gst = await client.post(
                "/api/international-tax/gst",
                json={"net_amount": "1005", "currency": "JPY", "country": "AU"},
            )
            jpy_wht = await client.post(
                "/api/international-tax/withholding",
                json={
                    "gross_amount": "1005",
                    "currency": "JPY",
                    "supplier_country": "AU",
                    "category": "no_abn",
                },
            )
            missing = [
                await client.post(
                    "/api/international-tax/vat",
                    json={"net_amount": "1000", "supplier_country": "DE"},
                ),
                await client.post(
                    "/api/international-tax/gst",
                    json={"net_amount": "1000", "country": "AU"},
                ),
                await client.post(
                    "/api/international-tax/withholding",
                    json={"gross_amount": "1000", "supplier_country": "AU"},
                ),
            ]
            malformed = await client.post(
                "/api/international-tax/vat",
                json={"net_amount": "1000", "currency": "€", "supplier_country": "DE"},
            )
        assert usd.status_code == 200, usd.text
        assert usd.json()["currency"] == "USD"
        assert usd.json()["vat_amount"] == 190.0
        assert jpy_gst.status_code == 200, jpy_gst.text
        body = jpy_gst.json()
        assert body["currency"] == "JPY"
        # 10% of 1005 is 100.5 → ¥101 (half-up to whole yen), never 100.50.
        assert body["gst_amount"] == 101
        assert body["gross_amount"] == 1106
        assert jpy_wht.status_code == 200, jpy_wht.text
        # 47% of 1005 is 472.35 → ¥472; the supplier receives ¥533.
        assert jpy_wht.json()["withholding_amount"] == 472
        assert jpy_wht.json()["net_payable"] == 533
        assert [r.status_code for r in missing] == [422, 422, 422]
        assert malformed.status_code == 422
    finally:
        await realdb.cleanup()


@pytest.mark.asyncio
async def test_a_base_finer_than_the_currency_allows_is_refused(realdb):
    """¥104.5 is not a yen amount. Computing 10% on it gave ¥10 beside an
    echoed base of ¥105, whose 10% is ¥11; it is a 422 instead."""
    try:
        client = realdb.client(key="a", role="ap_manager")
        async with client:
            vat = await client.post(
                "/api/international-tax/vat",
                json={"net_amount": "104.5", "currency": "JPY", "supplier_country": "DE"},
            )
            gst = await client.post(
                "/api/international-tax/gst",
                json={"net_amount": "104.5", "currency": "JPY", "country": "AU"},
            )
            wht = await client.post(
                "/api/international-tax/withholding",
                json={"gross_amount": "104.5", "currency": "JPY", "supplier_country": "AU"},
            )
            whole = await client.post(
                "/api/international-tax/vat",
                json={"net_amount": "105", "currency": "JPY", "supplier_country": "DE"},
            )
        assert [r.status_code for r in (vat, gst, wht)] == [422, 422, 422]
        assert whole.status_code == 200, whole.text
        assert whole.json()["vat_amount"] == 20  # 19% of ¥105 = 19.95 → ¥20
    finally:
        await realdb.cleanup()

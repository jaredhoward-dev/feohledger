"""Real-DB coverage for the `currency` filter on `GET /api/invoices`, its
`/counts` chip tally and money summary, and its `/ids` select-all resolver.

The advanced-search amount range used to have no currency in scope: "between
10 and 20" compared face values across dollars, yen and dinars at once, and the
web field stepped at two places, so a dinar bound with fils could not be typed.
`currency` names the money the range is in. It goes through the shared
`_invoice_list_filters` builder, so the list, its chips, its per-currency
totals and "select all N matching" describe one set (decisions §855).
"""

from decimal import Decimal

import pytest

from app.models.invoice import Invoice, InvoiceStatus


async def _add(mk, org_id, *, number: str, amount: str, currency: str | None) -> str:
    async with mk() as s:
        inv = Invoice(
            organization_id=org_id,
            invoice_number=number,
            vendor_name="Acme",
            amount=Decimal(amount),
            currency=currency,
            status=InvoiceStatus.new,
        )
        s.add(inv)
        await s.commit()
        await s.refresh(inv)
        return str(inv.id)


@pytest.mark.asyncio
async def test_currency_narrows_the_amount_range_on_list_counts_and_ids(realdb):
    """A KWD range at fils precision: the USD row of the same face value is
    out, a row just under the fils bound is out, and a stored code in lower
    case is the same currency (as the summary groups it)."""
    mk = realdb.sessionmaker("a")
    org_id = realdb.info("a").org_id
    kwd = await _add(mk, org_id, number="K-1", amount="12.345", currency="KWD")
    kwd_spaced = await _add(mk, org_id, number="K-2", amount="15.000", currency="kwd")
    await _add(mk, org_id, number="K-3", amount="12.344", currency="KWD")
    await _add(mk, org_id, number="U-1", amount="12.345", currency="USD")
    await _add(mk, org_id, number="U-2", amount="13.00", currency="USD")

    params = {"amount_min": "12.345", "amount_max": "20", "currency": "kwd"}
    async with realdb.client(key="a") as c:
        listing = await c.get("/api/invoices", params={**params, "page_size": 100})
        counts = await c.get("/api/invoices/counts", params=params)
        ids = await c.get("/api/invoices/ids", params=params)

    assert listing.status_code == 200, listing.text
    listed = {row["id"] for row in listing.json()["items"]}
    assert listed == {kwd, kwd_spaced}
    assert listing.json()["total"] == 2

    body = counts.json()
    assert body["counts"] == {"new": 2}
    assert body["total"] == 2
    assert [(t["currency"], t["count"]) for t in body["totals"]] == [("KWD", 2)]
    assert Decimal(body["totals"][0]["amount"]) == Decimal("27.345")

    assert set(ids.json()["ids"]) == listed
    assert ids.json()["total"] == 2


@pytest.mark.asyncio
async def test_amount_range_without_a_currency_still_spans_every_currency(realdb):
    """Compatibility: a caller that never sends `currency` sees what it did."""
    mk = realdb.sessionmaker("a")
    org_id = realdb.info("a").org_id
    a = await _add(mk, org_id, number="K-1", amount="12.345", currency="KWD")
    b = await _add(mk, org_id, number="U-1", amount="12.50", currency="USD")
    await _add(mk, org_id, number="U-2", amount="99.00", currency="USD")

    params = {"amount_min": "12", "amount_max": "13"}
    async with realdb.client(key="a") as c:
        listing = await c.get("/api/invoices", params=params)
        blank = await c.get("/api/invoices", params={**params, "currency": "  "})
        counts = await c.get("/api/invoices/counts", params=params)

    assert {row["id"] for row in listing.json()["items"]} == {a, b}
    # A blank code is "no currency chosen", the selector's empty option.
    assert {row["id"] for row in blank.json()["items"]} == {a, b}
    assert [t["currency"] for t in counts.json()["totals"]] == ["KWD", "USD"]


@pytest.mark.asyncio
async def test_currency_alone_filters_by_currency(realdb):
    """No amount: the currency still narrows (decisions §855)."""
    mk = realdb.sessionmaker("a")
    org_id = realdb.info("a").org_id
    eur = await _add(mk, org_id, number="E-1", amount="5.00", currency="EUR")
    await _add(mk, org_id, number="U-1", amount="5.00", currency="USD")
    await _add(mk, org_id, number="N-1", amount="5.00", currency=None)

    async with realdb.client(key="a") as c:
        listing = await c.get("/api/invoices", params={"currency": "EUR"})
        counts = await c.get("/api/invoices/counts", params={"currency": "EUR"})
        ids = await c.get("/api/invoices/ids", params={"currency": "EUR"})

    assert [row["id"] for row in listing.json()["items"]] == [eur]
    assert counts.json()["total"] == 1
    assert ids.json()["ids"] == [eur]


@pytest.mark.asyncio
async def test_malformed_currency_is_a_422_on_every_surface(realdb):
    """Never silently "no filter": a range the caller scoped to a currency must
    not come back spanning every currency."""
    async with realdb.client(key="a") as c:
        for path in ("/api/invoices", "/api/invoices/counts", "/api/invoices/ids"):
            for bad in ("US", "USDX", "uß", "12$"):
                resp = await c.get(path, params={"currency": bad, "amount_min": "1"})
                assert resp.status_code == 422, (path, bad, resp.text)

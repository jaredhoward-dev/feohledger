"""Real-DB coverage for GET /api/invoices/counts.

The list-page status chips ("All" + per-status) read this endpoint. It must
tally the *whole* tenant via a server-side GROUP BY — the previous
implementation counted client-side over the first page of results, so a
tenant with more invoices than the page window undercounted every chip.

These tests pin: an empty tenant returns zeros, mixed statuses tally per
status, and a status with more rows than the list page_size (25) is counted
in full — the exact case the old page-1 tally got wrong.
"""

import uuid
from decimal import Decimal

import pytest

from app.models.invoice import Invoice, InvoiceStatus


async def _add_invoices(
    mk,
    org_id,
    status: InvoiceStatus,
    n: int,
    *,
    vendor_name: str = "Acme",
    number_prefix: str | None = None,
) -> None:
    async with mk() as s:
        for i in range(n):
            s.add(
                Invoice(
                    organization_id=org_id,
                    invoice_number=f"{number_prefix or 'INV'}-{status.value}-{i}",
                    vendor_name=vendor_name,
                    amount=Decimal("100.00"),
                    currency="USD",
                    status=status,
                )
            )
        await s.commit()


@pytest.mark.asyncio
async def test_counts_empty_tenant(realdb):
    async with realdb.client(key="a") as c:
        resp = await c.get("/api/invoices/counts")
    assert resp.status_code == 200
    assert resp.json() == {"counts": {}, "total": 0, "totals": []}


@pytest.mark.asyncio
async def test_counts_group_by_status_full_tenant(realdb):
    mk = realdb.sessionmaker("a")
    org_id = realdb.info("a").org_id
    # 30 'new' exceeds the list page_size (25): the old client-side tally
    # over page 1 would have reported at most 25 here.
    await _add_invoices(mk, org_id, InvoiceStatus.new, 30)
    await _add_invoices(mk, org_id, InvoiceStatus.approved, 4)
    await _add_invoices(mk, org_id, InvoiceStatus.paid, 2)

    async with realdb.client(key="a") as c:
        resp = await c.get("/api/invoices/counts")

    assert resp.status_code == 200
    body = resp.json()
    assert body["counts"] == {"new": 30, "approved": 4, "paid": 2}
    assert body["total"] == 36


@pytest.mark.asyncio
async def test_counts_honour_the_list_population_filters(realdb):
    """The chips must describe the SAME rows the table shows. `search` (and the
    advanced filters) run through the same `_invoice_list_filters` builder as
    `GET /api/invoices`, so searching a vendor no longer leaves the chips
    reading the whole tenant over a filtered table."""
    mk = realdb.sessionmaker("a")
    org_id = realdb.info("a").org_id
    await _add_invoices(mk, org_id, InvoiceStatus.new, 5, vendor_name="Globex Corp")
    await _add_invoices(mk, org_id, InvoiceStatus.approved, 3, vendor_name="Globex Corp")
    await _add_invoices(mk, org_id, InvoiceStatus.new, 7, vendor_name="Initech LLC")

    async with realdb.client(key="a") as c:
        unfiltered = (await c.get("/api/invoices/counts")).json()
        assert unfiltered["counts"] == {"new": 12, "approved": 3}
        assert unfiltered["total"] == 15

        # `search=globex` → only that vendor's rows, tallied per status.
        searched = (await c.get("/api/invoices/counts", params={"search": "globex"})).json()
        assert searched["counts"] == {"new": 5, "approved": 3}
        assert searched["total"] == 8

        # `vendor=` advanced filter, same result.
        by_vendor = (await c.get("/api/invoices/counts", params={"vendor": "Initech"})).json()
        assert by_vendor["counts"] == {"new": 7}
        assert by_vendor["total"] == 7


@pytest.mark.asyncio
async def test_counts_are_whole_set_within_a_filter_not_just_within_the_tenant(realdb):
    """The two halves of this defect compose, and each hides the other.

    Before PR #352 the chips ignored the filters; before that they were tallied
    client-side over page 1. A *filtered* population that is itself larger than
    the list window is the only case that fails if EITHER half regresses:
    a page-scoped tally caps at the window, and a filter-blind tally reports
    the whole tenant.
    """
    mk = realdb.sessionmaker("a")
    org_id = realdb.info("a").org_id
    # 26 matching rows (past the 20-row list window) + 9 that must not be counted.
    await _add_invoices(mk, org_id, InvoiceStatus.new, 18, vendor_name="Globex Corp")
    await _add_invoices(
        mk, org_id, InvoiceStatus.approved, 8, vendor_name="Globex Corp", number_prefix="GLB2"
    )
    await _add_invoices(mk, org_id, InvoiceStatus.new, 9, vendor_name="Initech LLC")

    async with realdb.client(key="a") as c:
        page = (await c.get("/api/invoices", params={"search": "globex"})).json()
        counts = (await c.get("/api/invoices/counts", params={"search": "globex"})).json()

    # The filtered set really does paginate …
    assert len(page["items"]) == 20 < page["total"] == 26
    # … and the chips describe all 26 of it, not the 20 loaded and not all 35.
    assert counts["counts"] == {"new": 18, "approved": 8}
    assert counts["total"] == 26


@pytest.mark.asyncio
async def test_counts_ignore_a_status_param(realdb):
    """`status` is the dimension being tallied — passing it (an inline-chip
    toggle re-uses the same param builder) must NOT zero the other chips."""
    mk = realdb.sessionmaker("a")
    org_id = realdb.info("a").org_id
    await _add_invoices(mk, org_id, InvoiceStatus.new, 4)
    await _add_invoices(mk, org_id, InvoiceStatus.approved, 2)

    async with realdb.client(key="a") as c:
        resp = await c.get("/api/invoices/counts", params={"status": "approved"})

    assert resp.json()["counts"] == {"new": 4, "approved": 2}


@pytest.mark.asyncio
async def test_counts_requires_auth(realdb):
    async with realdb.client(key="a", role=None) as c:
        resp = await c.get("/api/invoices/counts")
    assert resp.status_code == 401


# ---------------------------------------------------------------------------
# `totals`: the money of the counted rows, per currency
# ---------------------------------------------------------------------------


async def _add_priced(mk, org_id, rows, *, entity_id=None, vendor_name="Priced Co") -> None:
    """`rows` is `(status, amount, currency)` per invoice."""
    async with mk() as s:
        for i, (status, amount, currency) in enumerate(rows):
            s.add(
                Invoice(
                    organization_id=org_id,
                    entity_id=entity_id,
                    invoice_number=f"PR-{vendor_name[:3]}-{i}",
                    vendor_name=vendor_name,
                    amount=Decimal(amount),
                    currency=currency,
                    status=status,
                )
            )
        await s.commit()


def _totals(body: dict) -> list[tuple]:
    """`totals` as `(currency, exact amount, count)`, in the order served."""
    # The amount is an exact decimal string on the wire (decisions §823).
    assert all(isinstance(r["amount"], str) for r in body["totals"])
    return [(r["currency"], Decimal(r["amount"]), r["count"]) for r in body["totals"]]


@pytest.mark.asyncio
async def test_totals_are_per_currency_at_face_value_and_never_blended(realdb):
    """One row per currency, each the exact sum of its own invoices' header
    amounts across every status counted. Codes are grouped as written modulo
    case and padding; an invoice with no code (NULL or blank) is its own
    group, served last with `currency: null`, never folded into another."""
    mk = realdb.sessionmaker("a")
    org_id = realdb.info("a").org_id
    await _add_priced(
        mk,
        org_id,
        [
            (InvoiceStatus.new, "0.10", "USD"),
            (InvoiceStatus.approved, "0.20", "USD"),  # 0.1 + 0.2 is 0.30 exactly
            (InvoiceStatus.new, "4310.00", "usd"),
            (InvoiceStatus.new, "250.55", "EUR"),
            (InvoiceStatus.paid, "99.45", "EUR"),
            (InvoiceStatus.new, "7.00", None),
            (InvoiceStatus.new, "3.00", ""),
        ],
    )

    async with realdb.client(key="a") as c:
        body = (await c.get("/api/invoices/counts")).json()

    assert _totals(body) == [
        ("EUR", Decimal("350.00"), 2),
        ("USD", Decimal("4310.30"), 3),
        (None, Decimal("10.00"), 2),
    ]
    # Counts and totals are one statement: they describe the same rows.
    assert sum(r["count"] for r in body["totals"]) == body["total"] == 7
    assert body["counts"] == {"new": 5, "approved": 1, "paid": 1}


@pytest.mark.asyncio
async def test_totals_follow_the_same_filters_as_the_counts(realdb):
    """A filter narrows the money exactly as it narrows the chips, and
    `status` (the tallied dimension) narrows neither."""
    mk = realdb.sessionmaker("a")
    org_id = realdb.info("a").org_id
    await _add_priced(
        mk,
        org_id,
        [(InvoiceStatus.new, "100.00", "USD"), (InvoiceStatus.approved, "40.00", "EUR")],
        vendor_name="Globex Corp",
    )
    await _add_priced(mk, org_id, [(InvoiceStatus.new, "999.00", "USD")], vendor_name="Initech")

    async with realdb.client(key="a") as c:
        searched = (await c.get("/api/invoices/counts", params={"search": "globex"})).json()
        with_status = (
            await c.get("/api/invoices/counts", params={"search": "globex", "status": "new"})
        ).json()
        nothing = (await c.get("/api/invoices/counts", params={"search": "zzz-none"})).json()

    assert _totals(searched) == [("EUR", Decimal("40.00"), 1), ("USD", Decimal("100.00"), 1)]
    assert searched["total"] == 2
    assert with_status == searched
    assert nothing == {"counts": {}, "total": 0, "totals": []}


# Creates a second entity: multi-entity is plan-gated (docs/decisions.md §258).
@pytest.mark.plan("scale")
@pytest.mark.asyncio
async def test_totals_are_scoped_to_the_selected_entity(realdb):
    mk = realdb.sessionmaker("a")
    org_id = realdb.info("a").org_id
    async with realdb.client(key="a", role="admin") as c:
        r = await c.post("/api/entities", json={"name": "Totals Sub", "slug": "totals-sub"})
        assert r.status_code == 201, r.text
        sub_id = r.json()["id"]
        default_id = next(e["id"] for e in (await c.get("/api/entities")).json() if e["is_default"])
    await _add_priced(
        mk, org_id, [(InvoiceStatus.new, "10.00", "USD")], entity_id=uuid.UUID(default_id)
    )
    await _add_priced(
        mk,
        org_id,
        [(InvoiceStatus.new, "25.00", "USD"), (InvoiceStatus.new, "5.00", "GBP")],
        entity_id=uuid.UUID(sub_id),
        vendor_name="Sub Vendor",
    )

    async with realdb.client(key="a", role="admin") as c:
        consolidated = (await c.get("/api/invoices/counts")).json()
        scoped = (await c.get("/api/invoices/counts", headers={"X-Entity-ID": sub_id})).json()

    assert _totals(consolidated) == [("GBP", Decimal("5.00"), 1), ("USD", Decimal("35.00"), 2)]
    assert _totals(scoped) == [("GBP", Decimal("5.00"), 1), ("USD", Decimal("25.00"), 1)]
    assert scoped["total"] == 2


@pytest.mark.asyncio
async def test_totals_keep_a_three_decimal_currencys_fils_and_cents_stay_cents(realdb):
    """A KWD sum keeps its third decimal as a string; a USD sum is served at
    two places exactly as before the columns widened (decisions §823)."""
    mk = realdb.sessionmaker("a")
    org_id = realdb.info("a").org_id
    await _add_priced(
        mk,
        org_id,
        [
            (InvoiceStatus.new, "1.234", "KWD"),
            (InvoiceStatus.new, "2.000", "KWD"),
            (InvoiceStatus.new, "10.10", "USD"),
        ],
        vendor_name="Fils Co",
    )
    async with realdb.client(key="a") as c:
        body = (await c.get("/api/invoices/counts")).json()
    served = {r["currency"]: r["amount"] for r in body["totals"]}
    assert served == {"KWD": "3.234", "USD": "10.10"}

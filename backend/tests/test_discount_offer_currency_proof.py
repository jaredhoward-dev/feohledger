"""A list of discount offers proves its currencies in ONE read (decisions §841).

`currency_unproven` (§831) used to cost a query per offer, on the offers page
and in every optimizer run. `OfferCurrencyProof.load` now reads the open-invoice
currencies of every listed vendor at once. Two properties are held here:

  * **the grouped read answers exactly as the single read does** — the same
    set of currencies per offer as `vendor_open_currencies` (the read `POST
    /offers` refuses on), and so the same flag, across every shape the rule
    distinguishes: no open invoice, one currency, several, a missing code,
    closed invoices only, an invoice-scoped offer, and each entity scope; and
  * **the cost does not grow with the list** — the offers page issues the same
    number of statements for 2 rows as for 20, and the page, the optimizer and
    the dashboard each issue exactly one currency read.
"""

from __future__ import annotations

import uuid
from datetime import timedelta
from decimal import Decimal

import pytest
from sqlalchemy import select

from app.models.discount import (
    OFFER_SCOPE_INVOICE,
    OFFER_SCOPE_VENDOR,
    OFFER_STATUS_OFFERED,
    DiscountOffer,
)
from app.models.entity import Entity
from app.models.invoice import Invoice, InvoiceStatus
from app.models.invoice_status import OPEN_AP_STATUSES
from app.models.vendor import Vendor
from app.services.discount_opportunities import (
    OfferCurrencyProof,
    offer_currency_unproven,
    vendor_open_currencies,
)
from app.utils.dates import utc_today
from tests.query_counter import QueryCounter

pytestmark = pytest.mark.asyncio

TENANT = "a"

#: The grouped read, and nothing else: the only statement that selects an
#: invoice's vendor, entity and currency together.
_CURRENCY_READ = r"SELECT DISTINCT invoices\.vendor_id, invoices\.entity_id, invoices\.currency"


async def _default_entity_id(s) -> uuid.UUID:
    return (
        await s.execute(select(Entity.id).where(Entity.is_default.is_(True)).limit(1))
    ).scalar_one()


def _vendor(org_id, entity_id) -> Vendor:
    return Vendor(organization_id=org_id, name=f"Proof {uuid.uuid4().hex[:8]}", entity_id=entity_id)


def _invoice(
    org_id, entity_id, vendor_id, currency: str | None, *, status=InvoiceStatus.approved
) -> Invoice:
    return Invoice(
        organization_id=org_id,
        entity_id=entity_id,
        invoice_number=f"PRF-{uuid.uuid4().hex[:10]}",
        vendor_name="Proof",
        vendor_id=vendor_id,
        amount=Decimal("2000.00"),
        currency=currency,
        due_date=utc_today() + timedelta(days=30),
        status=status,
        uploaded_by_id=None,  # seeded fixture rows, no employee author
    )


def _offer(
    org_id, entity_id, vendor_id, currency: str | None, *, scope=OFFER_SCOPE_VENDOR, invoice_id=None
) -> DiscountOffer:
    return DiscountOffer(
        organization_id=org_id,
        entity_id=entity_id,
        vendor_id=vendor_id,
        invoice_id=invoice_id,
        scope=scope,
        status=OFFER_STATUS_OFFERED,
        currency=currency,
        base_amount=Decimal("1000.00"),
        tiers=[{"days": 5, "percent": "3.00"}],
        valid_until=utc_today() + timedelta(days=30),
    )


async def test_the_grouped_read_answers_as_the_single_read_does_for_every_offer_shape(realdb):
    """Each case states the set of open-invoice currencies and the flag it
    expects outright (so the two reads cannot agree on a wrong answer), then
    the single read and the grouped read are both held to it."""
    org_id = realdb.info(TENANT).org_id
    async with realdb.sessionmaker(TENANT)() as s:
        default = await _default_entity_id(s)
        sibling = Entity(
            organization_id=org_id,
            name=f"Sibling {uuid.uuid4().hex[:4]}",
            slug=f"sib-{uuid.uuid4().hex[:6]}",
        )
        s.add(sibling)
        vendors = {
            name: _vendor(org_id, default)
            for name in ("bare", "single", "mixed", "uncoded", "closed", "split", "invoiced")
        }
        s.add_all(vendors.values())
        await s.flush()
        v = {name: vendor.id for name, vendor in vendors.items()}

        scoped_invoice = _invoice(org_id, default, v["invoiced"], "EUR")
        s.add_all(
            [
                _invoice(org_id, default, v["single"], "EUR"),
                _invoice(org_id, default, v["single"], "EUR"),
                _invoice(org_id, default, v["mixed"], "EUR"),
                _invoice(org_id, default, v["mixed"], "gbp"),
                # A missing code and a malformed one are both `None` to a run.
                _invoice(org_id, default, v["uncoded"], None),
                _invoice(org_id, default, v["uncoded"], "??"),
                # Not open: neither a paid invoice nor one still in review counts.
                _invoice(org_id, default, v["closed"], "EUR", status=InvoiceStatus.paid),
                _invoice(
                    org_id, default, v["closed"], "EUR", status=InvoiceStatus.ready_for_review
                ),
                # One vendor billed in two entities, a different currency in each.
                _invoice(org_id, default, v["split"], "USD"),
                _invoice(org_id, sibling.id, v["split"], "EUR"),
                scoped_invoice,
            ]
        )
        await s.flush()

        cases: list[tuple[str, DiscountOffer, set[str | None], bool]] = [
            ("no open invoice", _offer(org_id, default, v["bare"], "USD"), set(), False),
            ("one currency, in it", _offer(org_id, default, v["single"], "EUR"), {"EUR"}, False),
            ("one currency, not in it", _offer(org_id, default, v["single"], "USD"), {"EUR"}, True),
            (
                "several, in one",
                _offer(org_id, default, v["mixed"], "GBP"),
                {"EUR", "GBP"},
                False,
            ),
            (
                "several, in none",
                _offer(org_id, default, v["mixed"], "USD"),
                {"EUR", "GBP"},
                True,
            ),
            ("offer with no code", _offer(org_id, default, v["single"], None), {"EUR"}, True),
            ("uncoded invoices", _offer(org_id, default, v["uncoded"], "USD"), {None}, True),
            ("closed invoices only", _offer(org_id, default, v["closed"], "USD"), set(), False),
            ("default entity", _offer(org_id, default, v["split"], "USD"), {"USD"}, False),
            ("default entity, other's", _offer(org_id, default, v["split"], "EUR"), {"USD"}, True),
            ("sibling entity", _offer(org_id, sibling.id, v["split"], "EUR"), {"EUR"}, False),
            (
                "sibling entity, other's",
                _offer(org_id, sibling.id, v["split"], "USD"),
                {"EUR"},
                True,
            ),
            # No entity on the offer: every entity's invoices prove it.
            ("no entity", _offer(org_id, None, v["split"], "EUR"), {"USD", "EUR"}, False),
            ("no entity, in none", _offer(org_id, None, v["split"], "GBP"), {"USD", "EUR"}, True),
            # An invoice-scoped offer is never proven against the vendor, even
            # when it names one whose open invoices are all in another currency.
            (
                "invoice-scoped",
                _offer(
                    org_id,
                    default,
                    v["invoiced"],
                    "USD",
                    scope=OFFER_SCOPE_INVOICE,
                    invoice_id=scoped_invoice.id,
                ),
                {"EUR"},
                False,
            ),
        ]
        s.add_all(offer for _label, offer, _open, _flag in cases)
        await s.commit()

        offers = [offer for _label, offer, _open, _flag in cases]
        with QueryCounter() as grouped:
            proof = await OfferCurrencyProof.load(s, offers)
        assert len(grouped) == 1, grouped.statements
        assert grouped.count_matching(_CURRENCY_READ) == 1
        # The vendors travel as ONE array parameter, whatever their number.
        assert grouped.max_params == len(OPEN_AP_STATUSES) + 1

        for label, offer, expected_open, expected_flag in cases:
            single_open = await vendor_open_currencies(s, offer.vendor_id, offer.entity_id)
            assert single_open == expected_open, label
            if offer.scope == OFFER_SCOPE_VENDOR:
                assert proof.open_currencies(offer) == single_open, label
            assert offer_currency_unproven(offer, single_open) is expected_flag, label
            assert proof.unproven(offer) is expected_flag, label


async def test_no_vendor_wide_offer_means_no_currency_read(realdb):
    """A page of invoice-scoped offers (or an empty one) has nothing to prove."""
    org_id = realdb.info(TENANT).org_id
    async with realdb.sessionmaker(TENANT)() as s:
        default = await _default_entity_id(s)
        vendor = _vendor(org_id, default)
        s.add(vendor)
        await s.flush()
        invoice = _invoice(org_id, default, vendor.id, "EUR")
        s.add(invoice)
        await s.flush()
        offer = _offer(
            org_id, default, vendor.id, "USD", scope=OFFER_SCOPE_INVOICE, invoice_id=invoice.id
        )
        s.add(offer)
        await s.commit()

        with QueryCounter() as counter:
            empty = await OfferCurrencyProof.load(s, [])
            scoped = await OfferCurrencyProof.load(s, [offer])
        assert len(counter) == 0, counter.statements
        assert scoped.unproven(offer) is False
        assert empty.unproven(offer) is False


ROWS = 24
SMALL, BIG = 2, 20


async def _seed_vendor_wide_offers(realdb) -> None:
    """ROWS vendor-wide offers, each on its own vendor with its own open
    invoice — the shape that cost one currency read per row. Every other one
    is in a currency its vendor's invoice does not prove."""
    org_id = realdb.info(TENANT).org_id
    async with realdb.sessionmaker(TENANT)() as s:
        default = await _default_entity_id(s)
        vendors = [_vendor(org_id, default) for _ in range(ROWS)]
        s.add_all(vendors)
        await s.flush()
        for i, vendor in enumerate(vendors):
            s.add(_invoice(org_id, default, vendor.id, "EUR"))
            s.add(_offer(org_id, default, vendor.id, "EUR" if i % 2 else "USD"))
        await s.commit()


async def test_the_offers_page_costs_the_same_statements_at_any_size(realdb):
    await _seed_vendor_wide_offers(realdb)
    path = "/api/discounts/offers?scope=vendor&page=1&page_size="
    async with realdb.client(key=TENANT, role="ap_manager") as c:
        await c.get(f"{path}1")  # warm per-process setup
        with QueryCounter() as small:
            r_small = await c.get(f"{path}{SMALL}")
        with QueryCounter() as big:
            r_big = await c.get(f"{path}{BIG}")

    assert r_small.status_code == 200, r_small.text
    assert r_big.status_code == 200, r_big.text
    assert len(r_small.json()["items"]) == SMALL
    assert len(r_big.json()["items"]) == BIG, "fixture too small to prove anything"
    assert len(small) == len(big), (
        "GET /api/discounts/offers issues more SQL statements for a bigger page — an N+1: "
        f"{len(small)} for {SMALL} rows vs {len(big)} for {BIG}.\n"
        f"page_size={BIG} statements:\n" + "\n".join(big.statements)
    )
    assert small.count_matching(_CURRENCY_READ) == 1
    assert big.count_matching(_CURRENCY_READ) == 1, big.matching(r"invoices\.currency")
    # The page really exercised the flag: both answers are on it.
    assert {o["currency_unproven"] for o in r_big.json()["items"]} == {True, False}


async def test_an_optimizer_run_and_the_dashboard_each_read_currencies_once(realdb):
    """`build_opportunity` still reads per offer for other reasons (its
    invoice's status, its due date), so the whole count is not pinned here:
    the currency proof's own share is, at exactly one statement for ROWS
    offers."""
    await _seed_vendor_wide_offers(realdb)
    async with realdb.client(key=TENANT, role="cfo") as c:
        with QueryCounter() as optimize:
            optimized = await c.post("/api/discounts/optimize", json={})
        with QueryCounter() as dashboard:
            dash = await c.get("/api/discounts/dashboard")

    assert optimized.status_code == 200, optimized.text
    assert dash.status_code == 200, dash.text
    body = optimized.json()
    assert len(body["recommendations"]) == ROWS
    # The unproven half (USD offers on EUR-billed vendors) is unconvertible.
    unproven = [r for r in body["recommendations"] if r["currency"] == "USD"]
    assert len(unproven) == ROWS // 2
    assert all(r["unconvertible"] is True for r in unproven)
    assert optimize.count_matching(_CURRENCY_READ) == 1, optimize.matching(r"invoices\.currency")
    assert dashboard.count_matching(_CURRENCY_READ) == 1, dashboard.matching(r"invoices\.currency")

"""An optimizer run reads its offers' invoices in TWO statements (decisions §845).

`build_opportunity` used to ask, per offer, whether the offer's invoice was
already settled (`settled_invoice_status`) and what its net due date was
(`_resolve_due_date`: the current payment schedule, else the invoice's own due
date). `POST /api/discounts/optimize`, the dashboard's `projected_savings` and
the assistant's optimizer tool therefore cost a few statements per open offer.
`OfferInvoiceFacts.load` now reads both for the whole list. Two properties are
held here:

  * **the grouped reads answer exactly as the single reads do** — the same
    settled status and due date per offer as `settled_invoice_status` and
    `_resolve_due_date`, each held to a stated answer across every shape the
    rules distinguish: no invoice, no schedule, a schedule, a newer schedule
    over an older one, no due date at all, a settled invoice (`paid`, `done`),
    and an invoice in another entity; and
  * **the cost does not grow with the offers** — each of the three callers
    issues the same number of statements for a handful of offers as for many,
    with exactly one status read and one due-date read.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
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
from app.models.payment import PaymentSchedule
from app.models.vendor import Vendor
from app.services.assistant.tools.optimizer import run_discount_optimization
from app.services.discount_auto_trigger import _resolve_due_date, settled_invoice_status
from app.services.discount_opportunities import (
    OfferCurrencyProof,
    OfferInvoiceFacts,
    build_opportunity,
)
from app.utils.dates import utc_today
from tests.query_counter import QueryCounter

pytestmark = pytest.mark.asyncio

TENANT = "a"

#: The grouped status read: the only statement selecting an invoice's id and
#: status alone.
_STATUS_READ = r"SELECT invoices\.id, invoices\.status FROM invoices"
#: The grouped due-date read: the current schedule joined laterally.
_DUE_READ = r"current_payment_schedule"
#: The grouped "discount already agreed" read: the only one joining offers to
#: their invoices (decisions §1016).
_AGREED_READ = r"FROM discount_offers JOIN invoices"
#: The per-offer schedule read `_resolve_due_date` used to issue: one invoice
#: id bound as a parameter (the lateral join correlates on `invoices.id`).
_PER_OFFER_SCHEDULE_READ = r"payment_schedules\.invoice_id = \$\d"


async def _default_entity_id(s) -> uuid.UUID:
    return (
        await s.execute(select(Entity.id).where(Entity.is_default.is_(True)).limit(1))
    ).scalar_one()


def _invoice(org_id, entity_id, vendor_id, *, due, status=InvoiceStatus.approved) -> Invoice:
    return Invoice(
        organization_id=org_id,
        entity_id=entity_id,
        invoice_number=f"FCT-{uuid.uuid4().hex[:10]}",
        vendor_name="Facts",
        vendor_id=vendor_id,
        amount=Decimal("2000.00"),
        currency="USD",
        due_date=due,
        status=status,
        uploaded_by_id=None,  # seeded fixture rows, no employee author
    )


def _offer(org_id, entity_id, vendor_id, *, invoice_id=None) -> DiscountOffer:
    return DiscountOffer(
        organization_id=org_id,
        entity_id=entity_id,
        vendor_id=vendor_id,
        invoice_id=invoice_id,
        scope=OFFER_SCOPE_INVOICE if invoice_id else OFFER_SCOPE_VENDOR,
        status=OFFER_STATUS_OFFERED,
        currency="USD",
        base_amount=Decimal("1000.00"),
        tiers=[{"days": 5, "percent": "3.00"}],
        valid_until=utc_today() + timedelta(days=45),
    )


def _schedule(invoice_id, due, *, created_at=None) -> PaymentSchedule:
    sched = PaymentSchedule(invoice_id=invoice_id, due_date=due)
    if created_at is not None:
        sched.created_at = created_at
        sched.updated_at = created_at
    return sched


async def test_the_grouped_reads_answer_as_the_single_reads_do_for_every_offer_shape(realdb):
    """Each case states its settled status and due date outright (so the two
    paths cannot agree on a wrong answer), then the single reads and
    `OfferInvoiceFacts` are both held to it."""
    org_id = realdb.info(TENANT).org_id
    today = utc_today()
    d_invoice = today + timedelta(days=30)
    d_schedule = today + timedelta(days=12)
    d_older = today + timedelta(days=50)
    d_newer = today + timedelta(days=20)
    d_sibling = today + timedelta(days=25)
    async with realdb.sessionmaker(TENANT)() as s:
        default = await _default_entity_id(s)
        sibling = Entity(
            organization_id=org_id,
            name=f"Sibling {uuid.uuid4().hex[:4]}",
            slug=f"sib-{uuid.uuid4().hex[:6]}",
        )
        s.add(sibling)
        vendor = Vendor(organization_id=org_id, name=f"Facts {uuid.uuid4().hex[:8]}")
        s.add(vendor)
        await s.flush()

        invoices = {
            "no_schedule": _invoice(org_id, default, vendor.id, due=d_invoice),
            "scheduled": _invoice(org_id, default, vendor.id, due=d_invoice),
            "rescheduled": _invoice(org_id, default, vendor.id, due=d_invoice),
            "no_due_date": _invoice(org_id, default, vendor.id, due=None),
            "paid": _invoice(org_id, default, vendor.id, due=d_invoice, status=InvoiceStatus.paid),
            "done": _invoice(org_id, default, vendor.id, due=d_invoice, status=InvoiceStatus.done),
            "sibling": _invoice(org_id, sibling.id, vendor.id, due=d_sibling),
        }
        s.add_all(invoices.values())
        await s.flush()
        earlier = datetime.now(UTC) - timedelta(days=3)
        s.add_all(
            [
                _schedule(invoices["scheduled"].id, d_schedule),
                _schedule(invoices["rescheduled"].id, d_older, created_at=earlier),
                _schedule(invoices["rescheduled"].id, d_newer),
            ]
        )
        offers = {
            name: _offer(
                org_id, sibling.id if name == "sibling" else default, vendor.id, invoice_id=inv.id
            )
            for name, inv in invoices.items()
        }
        offers["no_invoice"] = _offer(org_id, default, vendor.id)
        s.add_all(offers.values())
        await s.commit()

        expected = {
            "no_invoice": (None, None),
            "no_schedule": (None, d_invoice),
            "scheduled": (None, d_schedule),
            "rescheduled": (None, d_newer),
            "no_due_date": (None, None),
            "paid": ("paid", d_invoice),
            "done": ("done", d_invoice),
            "sibling": (None, d_sibling),
        }
        facts = await OfferInvoiceFacts.load(s, offers.values(), as_of=today)
        for name, offer in offers.items():
            single = (await settled_invoice_status(s, offer), await _resolve_due_date(s, offer))
            grouped = (facts.settled_status(offer), facts.due_date(offer))
            assert single == expected[name], (name, single)
            assert grouped == expected[name], (name, grouped)

        # And the opportunity built from them: a settled invoice is no
        # opportunity; otherwise the due date is the facts', else the offer's
        # own `valid_until` (an offer with no invoice, an invoice with no date).
        proof = await OfferCurrencyProof.load(s, offers.values())
        for name, offer in offers.items():
            opp = build_opportunity(offer, today=today, currency_proof=proof, invoice_facts=facts)
            settled, due = expected[name]
            if settled is not None:
                assert opp is None, name
            else:
                assert opp is not None, name
                assert opp.due_date == (due or offer.valid_until), name


async def test_facts_refuse_an_offer_they_were_not_loaded_for(realdb):
    """A silent `None` would read as "not settled, no due date" and rank an
    offer nobody can take; the facts raise instead."""
    async with realdb.sessionmaker(TENANT)() as s:
        facts = await OfferInvoiceFacts.load(s, [], as_of=utc_today())
    stray = DiscountOffer(id=uuid.uuid4(), invoice_id=uuid.uuid4())
    with pytest.raises(KeyError):
        facts.settled_status(stray)
    with pytest.raises(KeyError):
        facts.due_date(stray)
    with pytest.raises(KeyError):
        facts.discount_agreed(stray)


async def _seed_offer_batches(realdb, batches: int) -> None:
    """`batches` x four offers, one of each shape the reads distinguish: an
    invoice with a schedule, one without, a paid one, and a vendor-wide offer
    with no invoice."""
    org_id = realdb.info(TENANT).org_id
    today = utc_today()
    async with realdb.sessionmaker(TENANT)() as s:
        default = await _default_entity_id(s)
        for _ in range(batches):
            vendor = Vendor(organization_id=org_id, name=f"Facts {uuid.uuid4().hex[:8]}")
            s.add(vendor)
            await s.flush()
            scheduled = _invoice(org_id, default, vendor.id, due=today + timedelta(days=30))
            plain = _invoice(org_id, default, vendor.id, due=today + timedelta(days=35))
            paid = _invoice(
                org_id,
                default,
                vendor.id,
                due=today + timedelta(days=30),
                status=InvoiceStatus.paid,
            )
            s.add_all([scheduled, plain, paid])
            await s.flush()
            s.add(_schedule(scheduled.id, today + timedelta(days=20)))
            s.add_all(
                [
                    _offer(org_id, default, vendor.id, invoice_id=scheduled.id),
                    _offer(org_id, default, vendor.id, invoice_id=plain.id),
                    _offer(org_id, default, vendor.id, invoice_id=paid.id),
                    _offer(org_id, default, vendor.id),
                ]
            )
        await s.commit()


async def _measure_endpoints(realdb) -> tuple[QueryCounter, QueryCounter, QueryCounter, dict]:
    org_id = realdb.info(TENANT).org_id
    async with realdb.client(key=TENANT, role="cfo") as c:
        await c.post("/api/discounts/optimize", json={})  # warm per-process setup
        with QueryCounter() as optimize:
            optimized = await c.post("/api/discounts/optimize", json={})
        with QueryCounter() as dashboard:
            dash = await c.get("/api/discounts/dashboard")
    assert optimized.status_code == 200, optimized.text
    assert dash.status_code == 200, dash.text
    async with realdb.sessionmaker(TENANT)() as s:
        with QueryCounter() as assistant:
            await run_discount_optimization(
                s,
                org_id=org_id,
                entity_id=None,
                control_db=None,
                cash_budget=None,
                cost_of_capital_pct=None,
                today=utc_today(),
            )
    return optimize, dashboard, assistant, optimized.json()


async def test_an_optimizer_run_costs_the_same_statements_for_any_number_of_offers(realdb):
    small_batches, big_batches = 1, 6
    await _seed_offer_batches(realdb, small_batches)
    small = await _measure_endpoints(realdb)
    await _seed_offer_batches(realdb, big_batches - small_batches)
    big = await _measure_endpoints(realdb)

    # The big run really ranked more: every batch's paid offer is dropped, the
    # other three are recommendations.
    assert len(small[3]["recommendations"]) == 3 * small_batches
    assert len(big[3]["recommendations"]) == 3 * big_batches, "fixture too small"

    for label, s_count, b_count in zip(
        ("POST /optimize", "GET /dashboard", "assistant optimizer"),
        small[:3],
        big[:3],
        strict=True,
    ):
        assert len(s_count) == len(b_count), (
            f"{label} issues more SQL statements for more open offers — an N+1: "
            f"{len(s_count)} for {4 * small_batches} offers vs "
            f"{len(b_count)} for {4 * big_batches}.\n" + "\n".join(b_count.statements)
        )
        for counter in (s_count, b_count):
            assert counter.count_matching(_STATUS_READ) == 1, (
                label,
                counter.matching(r"invoices\.status"),
            )
            assert counter.count_matching(_DUE_READ) == 1, label
            assert counter.count_matching(_PER_OFFER_SCHEDULE_READ) == 0, label
            assert counter.count_matching(_AGREED_READ) == 1, label
        # Each read binds one array of ids, not a parameter per offer: past
        # asyncpg's 32 767-parameter ceiling a growing bind list stops being
        # slow and starts failing.
        assert b_count.max_params == s_count.max_params, (label, b_count.statements)

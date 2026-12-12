"""`GET /api/payments/queue` is paginated, and `/queue/ids` resolves the whole
selectable set for "select all N matching".

The queue used to return the tenant's entire approved-unpaid invoice set on
every page view (persona-power-user, issue #328). It now returns one
`page`/`page_size` page with an `id`-tie-broken order, while the money totals
and the `total` / `selectable_total` / `blocked_total` counts still describe
the WHOLE queue — a KPI/banner over one page would contradict the list.

Requires the dev Postgres (`pnpm db:up`).
"""

from __future__ import annotations

import uuid
from decimal import Decimal

import pytest
from sqlalchemy import select

from app.models.entity import Entity
from app.models.exception import Exception as ExceptionModel
from app.models.invoice import Invoice, InvoiceStatus

pytestmark = pytest.mark.asyncio

TENANT = "a"
SEEDED = 25  # > the 20-row page


async def _default_entity_id(s) -> uuid.UUID:
    return (await s.execute(select(Entity.id).where(Entity.is_default))).scalar_one()


async def _seed_queue(
    mk, org_id, *, prefix: str, n: int, currency: str | None = "USD"
) -> list[str]:
    numbers = [f"{prefix}-{i:03d}" for i in range(n)]
    async with mk() as s:
        ent = await _default_entity_id(s)
        for num in numbers:
            s.add(
                Invoice(
                    id=uuid.uuid4(),
                    organization_id=org_id,
                    entity_id=ent,
                    invoice_number=num,
                    vendor_name="Queue Pager",
                    amount=Decimal("10.00"),
                    currency=currency,
                    status=InvoiceStatus.approved,
                    correlation_id=uuid.uuid4(),
                )
            )
        await s.commit()
    return numbers


async def test_queue_pages_and_ids_resolver(realdb):
    org_id = realdb.info(TENANT).org_id
    mk = realdb.sessionmaker(TENANT)
    seeded = await _seed_queue(mk, org_id, prefix="QP", n=SEEDED)

    async with realdb.client(key=TENANT, role="admin") as c:
        p1 = (await c.get("/api/payments/queue", params={"page": 1, "page_size": 20})).json()
        p2 = (await c.get("/api/payments/queue", params={"page": 2, "page_size": 20})).json()
        ids_resp = (await c.get("/api/payments/queue/ids")).json()

    # Page 1 is capped; `total` is the whole set (plus any pre-existing seed rows).
    assert len(p1["items"]) == 20
    assert p1["total"] >= SEEDED
    assert p1["page"] == 1 and p1["page_size"] == 20

    # Page 2 appends the tail with no id appearing twice across the pages.
    n1 = {i["invoice_number"] for i in p1["items"]}
    n2 = {i["invoice_number"] for i in p2["items"]}
    assert not (n1 & n2), "a row appeared on both pages — missing id tie-breaker"
    assert n1 | n2 >= set(seeded[:40])  # every seeded row reachable within 2 pages
    ids1 = [i["id"] for i in p1["items"]]
    ids2 = [i["id"] for i in p2["items"]]
    assert len(set(ids1 + ids2)) == len(ids1) + len(ids2)

    # `/queue/ids` resolves the WHOLE selectable set, not one page.
    assert ids_resp["total"] >= SEEDED
    assert len(ids_resp["ids"]) == ids_resp["total"]  # under the cap
    assert ids_resp["truncated"] is False
    assert set(ids1) <= set(ids_resp["ids"])
    # Per-currency breakdown covers the whole selectable set.
    usd = next(b for b in ids_resp["by_currency"] if b["currency"] == "USD")
    assert usd["count"] >= SEEDED
    assert Decimal(usd["total_amount"]) >= Decimal("10.00") * SEEDED


async def test_blocked_row_stays_blocked_and_is_excluded_from_ids(realdb):
    org_id = realdb.info(TENANT).org_id
    mk = realdb.sessionmaker(TENANT)
    seeded = await _seed_queue(mk, org_id, prefix="QPB", n=3)

    # Block the first one with a payment-blocking exception.
    async with mk() as s:
        blocked_inv = (
            await s.execute(select(Invoice.id).where(Invoice.invoice_number == seeded[0]))
        ).scalar_one()
        s.add(
            ExceptionModel(
                id=uuid.uuid4(),
                invoice_id=blocked_inv,
                exception_type="duplicate",
                severity="error",
                status="open",
                organization_id=org_id,
            )
        )
        await s.commit()

    async with realdb.client(key=TENANT, role="admin") as c:
        page = (await c.get("/api/payments/queue", params={"page": 1, "page_size": 100})).json()
        ids_resp = (await c.get("/api/payments/queue/ids")).json()

    by_num = {i["invoice_number"]: i for i in page["items"]}
    assert by_num[seeded[0]]["blocked"] is True
    assert by_num[seeded[0]]["blocked_reason"] == "duplicate"
    assert by_num[seeded[1]]["blocked"] is False

    # blocked_total / selectable_total split the whole queue.
    assert page["total"] == page["selectable_total"] + page["blocked_total"]
    assert page["blocked_total"] >= 1

    # The blocked id is not in the "select all matching" set.
    assert str(blocked_inv) not in ids_resp["ids"]


async def test_queue_requires_a_payments_role(realdb):
    """`/queue/ids` inherits the same RBAC as `/queue` — an ap_clerk is refused."""
    async with realdb.client(key=TENANT, role="ap_clerk") as c:
        assert (await c.get("/api/payments/queue")).status_code == 403
        assert (await c.get("/api/payments/queue/ids")).status_code == 403


async def test_queue_row_discount_rounds_half_up_matching_the_rollup(realdb):
    """The per-row `discount_amount` and `_payment_queue_rollup`'s attribution
    of the same invoice must agree on a half-cent boundary. The rollup rounds
    in SQL (`round(x, 2)` — half away from zero); a plain Python `.quantize()`
    (half-to-even) here made `21.00 @ 2.50%` = `0.525` render as `0.52` in the
    row and `0.53` in the totals."""
    from datetime import timedelta

    from app.models.payment import PaymentSchedule
    from app.utils.dates import utc_today

    org_id = realdb.info(TENANT).org_id
    mk = realdb.sessionmaker(TENANT)
    inv_id = uuid.uuid4()
    async with mk() as s:
        ent = await _default_entity_id(s)
        s.add(
            Invoice(
                id=inv_id,
                organization_id=org_id,
                entity_id=ent,
                invoice_number="HALFCENT-001",
                vendor_name="Rounding Co",
                amount=Decimal("21.00"),
                currency="USD",
                status=InvoiceStatus.approved,
                correlation_id=uuid.uuid4(),
            )
        )
        s.add(
            PaymentSchedule(
                id=uuid.uuid4(),
                invoice_id=inv_id,
                due_date=utc_today() + timedelta(days=30),
                discount_date=utc_today() + timedelta(days=10),
                discount_percent=Decimal("2.50"),
            )
        )
        await s.commit()

    async with realdb.client(key=TENANT, role="admin") as c:
        page = (await c.get("/api/payments/queue", params={"page_size": 100})).json()
        summary = (await c.get("/api/payments/queue")).json()

    row = next(r for r in page["items"] if r["id"] == str(inv_id))
    assert row["discount_amount"] == "0.53"  # half-UP, not "0.52"
    # And the whole-set savings total attributes the same figure.
    assert Decimal(summary["total_savings"]) >= Decimal("0.53")


async def test_ids_resolve_in_the_queue_page_order(realdb):
    """`/queue/ids` and `/queue` order rows by the same effective due date
    (current schedule's, else the invoice's own; ties by id), so "select all N"
    resolves the rows in the order the operator saw them. They reach the
    current schedule by two routes (the page joins the schedule row it shows;
    the ids read its due date alone, decisions §569), which is why this is
    pinned end to end: a rescheduled row, a row whose newest schedule moved it
    LATER than an older one, a row with no schedule, and tied dates."""
    from datetime import timedelta

    from app.models.payment import PaymentSchedule
    from app.utils.dates import utc_today

    org_id = realdb.info(TENANT).org_id
    mk = realdb.sessionmaker(TENANT)
    today = utc_today()
    # (own due offset, [schedule due offsets, oldest first]) — None = no date.
    shapes = [
        (40, []),
        (40, []),  # ties the row above on date; id breaks it
        (90, [5]),  # rescheduled earlier
        (3, [60]),  # rescheduled later
        (10, [1, 70]),  # newest schedule wins over an older, earlier one
        (None, []),  # untimeable: last
        (None, [20]),  # timed only by its schedule
    ]
    seeded: list[str] = []
    async with mk() as s:
        ent = await _default_entity_id(s)
        for n, (own, schedules) in enumerate(shapes):
            inv_id = uuid.uuid4()
            s.add(
                Invoice(
                    id=inv_id,
                    organization_id=org_id,
                    entity_id=ent,
                    invoice_number=f"QORD-{n:02d}",
                    vendor_name="Queue Order",
                    amount=Decimal("10.00"),
                    currency="USD",
                    status=InvoiceStatus.approved,
                    due_date=None if own is None else today + timedelta(days=own),
                    correlation_id=uuid.uuid4(),
                )
            )
            await s.flush()
            for due in schedules:
                s.add(
                    PaymentSchedule(
                        id=uuid.uuid4(),
                        invoice_id=inv_id,
                        due_date=today + timedelta(days=due),
                    )
                )
                # Separate transactions so `created_at` orders the schedules.
                await s.commit()
            seeded.append(str(inv_id))
        await s.commit()

    async with realdb.client(key=TENANT, role="admin") as c:
        page = (await c.get("/api/payments/queue", params={"page_size": 100})).json()
        ids_resp = (await c.get("/api/payments/queue/ids")).json()

    assert page["total"] <= 100, "the comparison needs the whole queue on one page"
    selectable = [
        r["id"] for r in page["items"] if not r["blocked"] and r.get("required_method") is None
    ]
    assert ids_resp["ids"] == selectable
    # And the effective date is what orders the seeded rows.
    mine = [i for i in ids_resp["ids"] if i in set(seeded)]
    by_id = {r["id"]: r for r in page["items"]}
    dues = [by_id[i]["due_date"] for i in mine]
    timed = [d for d in dues if d is not None]
    assert timed == sorted(timed)
    assert dues[-1] is None and mine[-1] == seeded[5]
    assert by_id[seeded[2]]["due_date"] == (today + timedelta(days=5)).isoformat()
    assert by_id[seeded[4]]["due_date"] == (today + timedelta(days=70)).isoformat()


async def test_queue_and_ids_narrow_to_one_currency(realdb):
    """A run pays one currency, so a mixed "select all" is narrowed by asking
    `/queue/ids?currency=` for one: every id returned, every slice, and the
    list's own rows and counts are that currency's alone."""
    org_id = realdb.info(TENANT).org_id
    mk = realdb.sessionmaker(TENANT)
    eur = await _seed_queue(mk, org_id, prefix="QCUR-EUR", n=3, currency="EUR")
    await _seed_queue(mk, org_id, prefix="QCUR-USD", n=2, currency="USD")
    # A lower-case code is the same currency on the rollup's key.
    await _seed_queue(mk, org_id, prefix="QCUR-EURP", n=1, currency="eur")

    async with realdb.client(key=TENANT, role="admin") as c:
        ids_resp = await c.get("/api/payments/queue/ids", params={"currency": "eur"})
        page = await c.get("/api/payments/queue", params={"currency": "EUR", "page_size": 100})
        bad = await c.get("/api/payments/queue/ids", params={"currency": "EURO"})
    assert ids_resp.status_code == 200, ids_resp.text
    assert page.status_code == 200, page.text
    assert bad.status_code == 422, bad.text

    body = ids_resp.json()
    assert [s["currency"] for s in body["by_currency"]] == ["EUR"]
    assert body["by_currency"][0]["count"] == body["total"] == len(body["ids"])
    async with mk() as s:
        currencies = (
            (
                await s.execute(
                    select(Invoice.currency).where(
                        Invoice.id.in_([uuid.UUID(i) for i in body["ids"]])
                    )
                )
            )
            .scalars()
            .all()
        )
    assert {c.strip().upper() for c in currencies} == {"EUR"}
    assert body["total"] >= len(eur) + 1

    listed = page.json()
    assert {i["currency"].strip().upper() for i in listed["items"]} == {"EUR"}
    assert listed["total"] == len(listed["items"])
    assert [s["currency"] for s in listed["by_currency"]] == ["EUR"]
    # Every id carries the rail it starts on.
    assert set(body["suggested_methods"]) == set(body["ids"])


async def test_queue_filters_to_the_rows_that_record_no_currency(realdb):
    """`currency=none` selects the rows the rollups group under `None` (NULL,
    blank or malformed, decisions §473), so the "No currency" chip's count and
    the rows it lists are one set. None of them can join a run, so the
    selectable set under that filter is empty and every row is blocked."""
    org_id = realdb.info(TENANT).org_id
    mk = realdb.sessionmaker(TENANT)
    unknown = [
        *await _seed_queue(mk, org_id, prefix="QNONE-NULL", n=2, currency=None),
        *await _seed_queue(mk, org_id, prefix="QNONE-BLANK", n=1, currency="  "),
        *await _seed_queue(mk, org_id, prefix="QNONE-BAD", n=1, currency="1AB"),
    ]
    coded = await _seed_queue(mk, org_id, prefix="QNONE-EUR", n=2, currency="EUR")

    async with realdb.client(key=TENANT, role="admin") as c:
        everything = (await c.get("/api/payments/queue", params={"page_size": 1})).json()
        page = await c.get("/api/payments/queue", params={"currency": "none", "page_size": 100})
        ids_resp = await c.get("/api/payments/queue/ids", params={"currency": "none"})
        # Only the exact sentinel: a four-letter look-alike is no ISO code and
        # no sentinel either.
        upper = await c.get("/api/payments/queue", params={"currency": "NONE"})
    assert page.status_code == 200, page.text
    assert ids_resp.status_code == 200, ids_resp.text
    assert upper.status_code == 422, upper.text

    listed = page.json()
    numbers = {i["invoice_number"] for i in listed["items"]}
    assert set(unknown) <= numbers
    assert not numbers & set(coded)
    assert listed["total"] == len(listed["items"])
    assert [s["currency"] for s in listed["by_currency"]] == [None]
    # The unfiltered roster's `None` slice is the count the chip shows.
    [none_slice] = [s for s in everything["by_currency"] if s["currency"] is None]
    assert none_slice["count"] == listed["total"]
    # A run refuses every one of them (`currency_unknown`).
    assert all(i["blocked"] for i in listed["items"])
    assert listed["blocked_total"] == listed["total"]
    assert listed["selectable_total"] == 0
    assert ids_resp.json()["ids"] == []


async def test_queue_net_reads_only_the_filtered_currencys_rows(realdb, monkeypatch):
    """`/queue?currency=` caps its net on the filtered count, so the ids it
    loads for that net must be the filtered ones too — not the whole queue,
    which the cap was never measured against."""
    from app.api import payments as payments_api

    info = realdb.info(TENANT)
    mk, org_id = realdb.sessionmaker(TENANT), info.org_id
    await _seed_queue(mk, org_id, prefix="QNET-GBP", n=2, currency="GBP")
    await _seed_queue(mk, org_id, prefix="QNET-USD", n=3, currency="USD")

    seen: list[list[str]] = []
    real = payments_api._with_payable_totals

    async def spy(db, slices, ids, *, today):
        seen.append(list(ids))
        return await real(db, slices, ids, today=today)

    monkeypatch.setattr(payments_api, "_with_payable_totals", spy)
    async with realdb.client(key=TENANT, role="admin") as c:
        resp = await c.get("/api/payments/queue", params={"currency": "GBP", "page_size": 100})
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert [s["currency"] for s in body["by_currency"]] == ["GBP"]
    assert body["by_currency"][0]["payable_amount"] is not None

    [ids] = seen
    async with mk() as s:
        currencies = (
            (
                await s.execute(
                    select(Invoice.currency).where(Invoice.id.in_([uuid.UUID(i) for i in ids]))
                )
            )
            .scalars()
            .all()
        )
    assert {c.strip().upper() for c in currencies} == {"GBP"}
    assert len(ids) == body["total"]

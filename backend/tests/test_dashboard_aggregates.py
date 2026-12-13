"""`GET /api/dashboard` — the four aggregates that were each wrong in their own
way, pinned against a real Postgres tenant.

  1. `total_paid` sums the raw `Payment.amount` column, which is denominated in
     the INVOICE's currency; `total_paid_reporting` is the converted figure.
  2. `discount_capture` counted every still-OPEN discount window as already
     missed — the one consumer of these economics that never applied the
     elapsed-window gate — and summed the discount amounts across currencies.
  3. `touchless_rate` omitted `sending_to_erp` from both legs, so an invoice
     sitting in the ERP export hop vanished from a metric it had already
     earned a place in; `failed` was omitted wholesale even though half the
     invoices in it are approved ones whose ERP export failed; and `done` /
     `paid` counted as "cleared review" on status alone, even for the rows
     that reached them WITHOUT ever being approved (`new -> done`, or a CSV
     import that bypasses the workflow engine).
  4. `monthly_trend` bounded a CALENDAR-MONTH `GROUP BY` with a rolling
     180-day window — two units that never line up, so the oldest bar was a
     partial slice of a month (or a seventh, stub bucket).

Each test is written to FAIL against the previous implementation; the
docstrings say how.

DO NOT run this file standalone in a concurrent build — the ``realdb`` fixture
truncates all tables sequentially.
"""

from __future__ import annotations

import uuid
from datetime import UTC, date, datetime, time, timedelta
from decimal import Decimal

import pytest
from sqlalchemy import select

from app.models.entity import Entity
from app.models.exception import Exception as APException
from app.models.invoice import Invoice, InvoiceStatus
from app.models.payment import Payment, PaymentSchedule
from app.models.workflow import AuditLog
from app.services.csv_import import (
    IMPORT_PROVENANCE_KEY,
    build_import_provenance,
    import_invoices_csv,
)
from app.services.open_ap_due import DUE_SOON_DAYS
from app.utils.dates import utc_today

TENANT = "a"

# EUR -> USD locked rate used throughout: 1000.00 EUR books as 1086.96 USD.
_EUR_FACE = Decimal("1000.00")
_EUR_AS_USD = Decimal("1086.96")
_USD_FACE = Decimal("1000.00")


async def _default_entity_id(s):
    return (await s.execute(select(Entity.id).where(Entity.is_default))).scalar_one()


def _inv(org_id, ent, *, currency="USD", **kw) -> Invoice:
    kw.setdefault("invoice_number", f"DA-{uuid.uuid4().hex[:8]}")
    kw.setdefault("vendor_name", "Dashboard Aggregates Co")
    kw.setdefault("amount", _USD_FACE)
    return Invoice(organization_id=org_id, entity_id=ent, currency=currency, **kw)


# ---------------------------------------------------------------------------
# 1. total_paid — cross-currency SUM vs the converted counterpart
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_total_paid_reporting_converts_where_the_raw_sum_mixes_currencies(realdb):
    """Two completed payments — one USD, one EUR carrying the rate-locked
    home-currency debit leg `international_payments` writes.

    `total_paid` adds 1000 USD to 1000 EUR as though they were the same unit;
    `total_paid_reporting` resolves the EUR leg to its locked 1086.96 USD. The
    two MUST differ — an implementation that reported the raw sum under the
    org's currency code fails here.
    """
    org_id = realdb.info(TENANT).org_id
    mk = realdb.sessionmaker(TENANT)
    today = utc_today()
    async with mk() as s:
        ent = await _default_entity_id(s)
        usd = _inv(org_id, ent, status=InvoiceStatus.paid, invoice_date=today)
        eur = _inv(
            org_id,
            ent,
            amount=_EUR_FACE,
            currency="EUR",
            status=InvoiceStatus.paid,
            invoice_date=today,
        )
        s.add_all([usd, eur])
        await s.flush()
        s.add(
            Payment(
                entity_id=ent,
                invoice_id=usd.id,
                amount=_USD_FACE,
                method="ach",
                provider="mock",
                status="completed",
                completed_at=today,
            )
        )
        s.add(
            Payment(
                entity_id=ent,
                invoice_id=eur.id,
                # Denominated in the INVOICE's currency.
                amount=_EUR_FACE,
                # The home-currency (USD) debit, locked at submission.
                source_amount=_EUR_AS_USD,
                source_currency="USD",
                method="wire",
                provider="mock",
                status="completed",
                completed_at=today,
            )
        )
        await s.commit()

    async with realdb.client(key=TENANT, role="admin") as c:
        body = (await c.get("/api/dashboard")).json()

    assert Decimal(str(body["total_paid"])) == _USD_FACE + _EUR_FACE
    assert Decimal(str(body["total_paid_reporting"])) == _USD_FACE + _EUR_AS_USD
    assert body["total_paid_reporting"] != body["total_paid"]
    assert body["total_paid_unconverted_count"] == 0


# ---------------------------------------------------------------------------
# 2. discount_capture — the elapsed-window gate, and the currency
# ---------------------------------------------------------------------------


async def _seed_discount_invoice(
    realdb,
    *,
    discount_offset_days: int,
    paid: bool,
    currency: str = "USD",
    amount: Decimal = _USD_FACE,
    reporting_amount: Decimal | None = None,
    paid_at: datetime | None = None,
    discount_percent: Decimal = Decimal("10.00"),
) -> None:
    """One invoice on 10%-early-pay terms whose discount deadline is
    `discount_offset_days` from today (negative = elapsed)."""
    org_id = realdb.info(TENANT).org_id
    mk = realdb.sessionmaker(TENANT)
    today = utc_today()
    async with mk() as s:
        ent = await _default_entity_id(s)
        kw = {}
        if reporting_amount is not None:
            kw = {"reporting_currency": "USD", "reporting_amount": reporting_amount}
        inv = _inv(
            org_id,
            ent,
            amount=amount,
            currency=currency,
            status=InvoiceStatus.approved,
            invoice_date=today - timedelta(days=30),
            **kw,
        )
        s.add(inv)
        await s.flush()
        ddate = today + timedelta(days=discount_offset_days)
        s.add(
            PaymentSchedule(
                invoice_id=inv.id,
                due_date=today + timedelta(days=45),
                discount_date=ddate,
                discount_percent=discount_percent,
            )
        )
        if paid:
            s.add(
                Payment(
                    entity_id=ent,
                    invoice_id=inv.id,
                    amount=amount,
                    method="ach",
                    provider="mock",
                    status="completed",
                    # Paid inside the window unless the caller pins an instant.
                    completed_at=paid_at if paid_at is not None else ddate - timedelta(days=1),
                )
            )
        await s.commit()


@pytest.mark.asyncio
async def test_discount_capture_open_window_is_pending_not_missed(realdb):
    """A discount deadline 10 days in the FUTURE, unpaid.

    The old fold had exactly two buckets — captured and everything-else — so
    this row landed in `missed_count` / `missed_amount` and dragged
    `capture_rate_pct` to 0%: the dashboard reported forgone savings that were
    still fully on the table, and every newly-scheduled discount joined the
    pile the moment it was written. Pre-fix this asserts
    `missed_count == 1`; post-fix the row is `pending`.
    """
    await _seed_discount_invoice(realdb, discount_offset_days=10, paid=False)
    async with realdb.client(key=TENANT, role="admin") as c:
        d = (await c.get("/api/dashboard")).json()["discount_capture"]

    assert d["eligible_count"] == 1
    assert d["missed_count"] == 0
    assert Decimal(str(d["missed_amount"])) == Decimal("0.00")
    assert d["pending_count"] == 1
    assert Decimal(str(d["pending_amount"])) == Decimal("100.00")
    # Nothing decided yet — a 0% capture rate would read as "we captured none
    # of the discounts we could have", the opposite of the truth.
    assert d["capture_rate_pct"] is None
    assert d["insufficient_data"] is True


@pytest.mark.asyncio
async def test_discount_capture_elapsed_window_is_still_a_miss(realdb):
    """The gate must not swallow real misses: a deadline that passed 10 days
    ago with no payment IS forgone savings."""
    await _seed_discount_invoice(realdb, discount_offset_days=-10, paid=False)
    async with realdb.client(key=TENANT, role="admin") as c:
        d = (await c.get("/api/dashboard")).json()["discount_capture"]

    assert d["missed_count"] == 1
    assert d["pending_count"] == 0
    assert Decimal(str(d["missed_amount"])) == Decimal("100.00")
    assert d["capture_rate_pct"] == 0.0
    assert d["insufficient_data"] is False


@pytest.mark.asyncio
async def test_discount_capture_amounts_are_in_the_reporting_currency(realdb):
    """A EUR invoice with a rate-locked `reporting_amount`, captured.

    The discount is a percentage of the invoice, so summing 10% of the FACE
    EUR amount into a figure labelled with the org's currency is the same
    cross-currency SUM the rest of this page already fixed. `captured_amount`
    keeps the face figure (100.00 EUR); `captured_amount_reporting` is 10% of
    the locked 1086.96 USD. Pre-fix there was no reporting field at all.
    """
    await _seed_discount_invoice(
        realdb,
        discount_offset_days=-5,
        paid=True,
        currency="EUR",
        amount=_EUR_FACE,
        reporting_amount=_EUR_AS_USD,
    )
    async with realdb.client(key=TENANT, role="admin") as c:
        d = (await c.get("/api/dashboard")).json()["discount_capture"]

    assert d["captured_count"] == 1
    assert Decimal(str(d["captured_amount"])) == Decimal("100.00")
    assert Decimal(str(d["captured_amount_reporting"])) == Decimal("108.70")
    assert d["reporting_currency"] == "USD"
    assert d["unconverted_count"] == 0


@pytest.mark.asyncio
async def test_discount_capture_unconvertible_row_is_disclosed(realdb):
    """A EUR invoice with NO rate lock falls back to face value — which is the
    right call for a spend figure (dropping it would understate) but must be
    ON SCREEN, not silent (`docs/decisions.md` §35)."""
    await _seed_discount_invoice(
        realdb,
        discount_offset_days=-5,
        paid=True,
        currency="EUR",
        amount=_EUR_FACE,
        reporting_amount=None,
    )
    async with realdb.client(key=TENANT, role="admin") as c:
        d = (await c.get("/api/dashboard")).json()["discount_capture"]

    assert d["captured_count"] == 1
    assert d["unconverted_count"] == 1


@pytest.mark.asyncio
async def test_discount_capture_partitions_every_bucket_in_one_request(realdb):
    """All three buckets, several rows each, mixed currencies, one response.

    The classification moved out of a Python `for` loop and into a SQL `CASE`
    + `GROUP BY`, so this is the shape that would catch the port going wrong:
    a mis-built CASE puts rows in the wrong bucket, a mis-built GROUP BY
    collapses two buckets into one, and either shows up as counts that don't
    add back to `eligible_count`.
    """
    # Captured: paid inside a window that has since closed.
    await _seed_discount_invoice(realdb, discount_offset_days=-5, paid=True)
    await _seed_discount_invoice(
        realdb,
        discount_offset_days=-3,
        paid=True,
        currency="EUR",
        amount=_EUR_FACE,
        reporting_amount=_EUR_AS_USD,
    )
    # Missed: the window closed unused.
    await _seed_discount_invoice(realdb, discount_offset_days=-7, paid=False)
    # ...one of them unconvertible, so the disclosure survives the grouping.
    await _seed_discount_invoice(
        realdb,
        discount_offset_days=-9,
        paid=False,
        currency="EUR",
        amount=_EUR_FACE,
        reporting_amount=None,
    )
    # Pending: the deadline is still ahead.
    await _seed_discount_invoice(realdb, discount_offset_days=6, paid=False)

    async with realdb.client(key=TENANT, role="admin") as c:
        d = (await c.get("/api/dashboard")).json()["discount_capture"]

    assert d["eligible_count"] == 5
    assert d["captured_count"] == 2
    assert d["missed_count"] == 2
    assert d["pending_count"] == 1
    # 10% of 1000.00 per row, in each row's own currency.
    assert Decimal(str(d["captured_amount"])) == Decimal("200.00")
    assert Decimal(str(d["missed_amount"])) == Decimal("200.00")
    assert Decimal(str(d["pending_amount"])) == Decimal("100.00")
    # The reporting leg converts what it can: 100.00 USD + 108.70 (10% of the
    # locked 1086.96) captured; 100.00 USD + an unconvertible 100.00 EUR at
    # face value missed.
    assert Decimal(str(d["captured_amount_reporting"])) == Decimal("208.70")
    assert Decimal(str(d["missed_amount_reporting"])) == Decimal("200.00")
    assert d["unconverted_count"] == 1
    # 2 captured of 4 decided — the pending row is not in the denominator.
    assert d["capture_rate_pct"] == 50.0
    assert d["insufficient_data"] is False


@pytest.mark.asyncio
async def test_discount_capture_counts_a_payment_on_the_deadline_itself(realdb):
    """The window's own last day still captures, and "day" means the UTC day.

    `completed_at` is `timestamptz`. The Python fold compared
    `paid_at.date()` — the UTC date, because asyncpg hands back UTC-aware
    datetimes — against `discount_date`. A bare `::date` in the SQL port would
    read the Postgres SESSION's TimeZone instead, so a payment at 23:30 UTC on
    the deadline reads as the NEXT day (and misses) on any server configured
    east of UTC. The conversion is explicit for that reason; this pins it.
    """
    ddate = utc_today() - timedelta(days=2)
    await _seed_discount_invoice(
        realdb,
        discount_offset_days=-2,
        paid=True,
        paid_at=datetime.combine(ddate, time(23, 30), tzinfo=UTC),
    )
    async with realdb.client(key=TENANT, role="admin") as c:
        d = (await c.get("/api/dashboard")).json()["discount_capture"]

    assert d["captured_count"] == 1
    assert d["missed_count"] == 0


@pytest.mark.asyncio
async def test_discount_amount_rounds_a_half_cent_tie_away_from_zero(realdb):
    """The one figure this tile's SQL port deliberately changed.

    2.50% of 399.40 is exactly 9.985 — a half-cent tie, which is the only
    input class where the two rounding modes disagree. The Python fold used
    `Decimal.quantize`'s default context (`ROUND_HALF_EVEN` → 9.98); Postgres
    `round(numeric, 2)` goes away from zero (→ 9.99), which is the project's
    documented money convention and what `discount_offers.discount_savings`
    already returns for this same quantity (base × percent ÷ 100).

    Pinned because it is a deliberate convention alignment rather than a bug
    fix: without a test on the boundary itself, the next reader has the comment
    and the doc but no evidence the code does what they say, and a future
    refactor could quietly restore half-even with the whole suite still green.
    """
    await _seed_discount_invoice(
        realdb,
        discount_offset_days=-4,
        paid=True,
        amount=Decimal("399.40"),
        discount_percent=Decimal("2.50"),
    )
    async with realdb.client(key=TENANT, role="admin") as c:
        d = (await c.get("/api/dashboard")).json()["discount_capture"]

    assert d["captured_count"] == 1
    assert Decimal(str(d["captured_amount"])) == Decimal("9.99")
    # The USD row needs no conversion, so the reporting leg rounds identically
    # — both legs go through the same `round(…, 2)`.
    assert Decimal(str(d["captured_amount_reporting"])) == Decimal("9.99")
    assert d["unconverted_count"] == 0


# ---------------------------------------------------------------------------
# 3. touchless_rate
# ---------------------------------------------------------------------------


async def _seed_statuses(realdb, rows: list[tuple]) -> list[uuid.UUID]:
    """`rows` is [(status, has_approval_stamp)], optionally with a third
    element: a `meta` dict to persist on the row (the import provenance
    marker, or another `meta` tenant such as a cached audit summary).

    A stamped row is seeded as an UNTOUCHED AUTOMATIC approval — an
    `invoice.auto_approved` row on its trail and nothing else — so these
    population tests read the rate off rows that are touchless by the shared
    definition (`services/touchless`). The human-vs-automatic legs are pinned
    in section 3c below. Returns the new invoice ids, in order."""
    org_id = realdb.info(TENANT).org_id
    mk = realdb.sessionmaker(TENANT)
    today = utc_today()
    ids: list[uuid.UUID] = []
    async with mk() as s:
        ent = await _default_entity_id(s)
        for row in rows:
            status, approved = row[0], row[1]
            extra = {"meta": row[2]} if len(row) > 2 else {}
            # `meta` is OMITTED, not passed as None, when no dict is supplied:
            # SQLAlchemy's JSON type persists a Python `None` as JSON `null`,
            # which is a different value from SQL NULL and behaves differently
            # under the `?` operator. Omitting the column is what real invoices
            # that never touch `meta` produce.
            inv = _inv(
                org_id,
                ent,
                status=status,
                invoice_date=today,
                approval_date=today if approved else None,
                approved_by="system (auto-approve)" if approved else None,
                **extra,
            )
            s.add(inv)
            await s.flush()
            ids.append(inv.id)
            if approved:
                s.add(_audit(org_id, inv.id, "invoice.auto_approved"))
        await s.commit()
    return ids


def _audit(org_id, entity_id, action, *, entity_type="invoice", actor_id=None, details=None):
    return AuditLog(
        organization_id=org_id,
        correlation_id=uuid.uuid4(),
        actor_id=actor_id,
        action=action,
        entity_type=entity_type,
        entity_id=entity_id,
        details=details,
    )


def _import_marker() -> dict:
    return {IMPORT_PROVENANCE_KEY: build_import_provenance()}


async def _import_invoices(realdb, csv_text: str) -> None:
    """Run the REAL importer against the tenant DB, so these tests pin the
    end-to-end wiring (importer stamps -> dashboard excludes) rather than a
    hand-written restatement of the marker."""
    org_id = realdb.info(TENANT).org_id
    mk = realdb.sessionmaker(TENANT)
    async with mk() as s:
        ent = await _default_entity_id(s)
        result = await import_invoices_csv(s, org_id, csv_text, entity_id=ent)
        assert not result.errors, result.to_dict()
        await s.commit()


@pytest.mark.asyncio
async def test_touchless_rate_counts_invoices_in_the_erp_export_hop(realdb):
    """`sending_to_erp` is reachable ONLY from `approved`, so an invoice there
    has provably cleared review — yet it appeared in NEITHER leg.

    One `sending_to_erp` + one `rejected`. Pre-fix the numerator was 0 and the
    denominator 1 → 0.0%. Post-fix it is 1/2 → 50.0%.
    """
    await _seed_statuses(
        realdb,
        [(InvoiceStatus.sending_to_erp, True), (InvoiceStatus.rejected, False)],
    )
    async with realdb.client(key=TENANT, role="admin") as c:
        body = (await c.get("/api/dashboard")).json()

    assert body["pipeline"]["sending_to_erp"] == 1
    assert body["touchless_rate"] == 50.0


@pytest.mark.asyncio
async def test_touchless_rate_counts_a_failed_invoice_that_had_been_approved(realdb):
    """`failed` is reachable from `sending_to_erp` (approved, then the ERP
    export blew up). That invoice cleared review; it belongs in both legs.

    One such `failed` invoice (carrying the durable `approval_date` stamp) plus
    one `rejected`. Pre-fix: 0/1 → 0.0%. Post-fix: 1/2 → 50.0%.
    """
    await _seed_statuses(
        realdb,
        [(InvoiceStatus.failed, True), (InvoiceStatus.rejected, False)],
    )
    async with realdb.client(key=TENANT, role="admin") as c:
        body = (await c.get("/api/dashboard")).json()

    assert body["touchless_rate"] == 50.0


@pytest.mark.asyncio
async def test_touchless_rate_ignores_a_failed_invoice_that_never_reached_review(realdb):
    """The other `failed` edge: `pending -> failed` is an EXTRACTION failure.
    That invoice never finished review, so it is evidence neither for nor
    against touchless processing and must be in neither leg — counting it as
    cleared would inflate the board metric off invoices nobody ever approved.

    One extraction-failed invoice (no approval stamp) + one approved. The rate
    stays 100.0% rather than dropping to 50.0%.
    """
    await _seed_statuses(
        realdb,
        [(InvoiceStatus.failed, False), (InvoiceStatus.approved, True)],
    )
    async with realdb.client(key=TENANT, role="admin") as c:
        body = (await c.get("/api/dashboard")).json()

    assert body["touchless_rate"] == 100.0


@pytest.mark.asyncio
async def test_touchless_rate_excludes_a_done_invoice_that_skipped_approval(realdb):
    """`new -> done` is a legal transition that skips approval outright (and
    the Day-0 CSV importer lands historical rows there by default). Such an
    invoice never cleared review — it bypassed it — so counting it as
    touchless inflates a board-reported automation figure.

    One shortcut `done` (no approval stamp) + one rejected. Pre-fix the `done`
    row counted as cleared and the rate read 50.0%; it is now out of the
    population entirely, and with nothing left that cleared review the honest
    answer is 0.0%.
    """
    await _seed_statuses(
        realdb,
        [(InvoiceStatus.done, False), (InvoiceStatus.rejected, False)],
    )
    async with realdb.client(key=TENANT, role="admin") as c:
        body = (await c.get("/api/dashboard")).json()

    assert body["pipeline"]["done"] == 1
    assert body["touchless_rate"] == 0.0


@pytest.mark.asyncio
async def test_touchless_rate_counts_a_done_invoice_that_cleared_a_real_approval(realdb):
    """The other `done`: approved (untouched) and carried through to terminal.
    It has the durable `approval_date` stamp, so it counts exactly as before —
    the change narrows the numerator, it does not gut it."""
    await _seed_statuses(
        realdb,
        [(InvoiceStatus.done, True), (InvoiceStatus.rejected, False)],
    )
    async with realdb.client(key=TENANT, role="admin") as c:
        body = (await c.get("/api/dashboard")).json()

    assert body["touchless_rate"] == 50.0


@pytest.mark.asyncio
async def test_touchless_rate_excludes_an_imported_paid_invoice(realdb):
    """`services/csv_import` may also land a historical row straight at `paid`,
    bypassing the workflow engine — the same hole as `done`. One imported
    `paid` (unstamped) + one genuine untouched approval: the rate is 100% off
    the ONE invoice that really cleared review, not 100% off two.
    """
    await _seed_statuses(
        realdb,
        [(InvoiceStatus.paid, False), (InvoiceStatus.approved, True)],
    )
    async with realdb.client(key=TENANT, role="admin") as c:
        body = (await c.get("/api/dashboard")).json()

    assert body["pipeline"]["paid"] == 1
    assert body["touchless_rate"] == 100.0

    # And it is genuinely absent from BOTH legs, not just the numerator: an
    # unstamped `paid` sitting beside a rejection cannot drag the rate down
    # either, because it never finished review.
    await _seed_statuses(realdb, [(InvoiceStatus.rejected, False)])
    async with realdb.client(key=TENANT, role="admin") as c:
        body = (await c.get("/api/dashboard")).json()
    assert body["touchless_rate"] == 50.0


# ---------------------------------------------------------------------------
# 3b. touchless_rate — imported rows are outside BOTH legs
#
# The numerator fix above narrowed on EVIDENCE (`approval_date`). The
# denominator has the mirror hole and evidence cannot close it: nothing writes
# an approval stamp on a rejection, so gating the bounced leg would zero it
# outright. Provenance closes it instead — `services/csv_import` stamps
# `meta["imported"]` on every row it creates, and marked rows leave both legs.
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_touchless_rate_excludes_a_csv_imported_rejection(realdb):
    """A migrated historical `rejected` row is not a reviewer HERE bouncing an
    invoice back — the workflow engine never ran on it — so it must not
    deflate the automation figure.

    One genuine untouched approval + one CSV-imported rejection. Pre-fix the
    imported row padded the denominator: 1/2 -> 50.0%. It is now out of the
    population and the honest rate is 100.0%, off ONE invoice.
    """
    await _seed_statuses(realdb, [(InvoiceStatus.approved, True)])
    await _import_invoices(
        realdb,
        "invoice_number,vendor_name,amount,currency,status\n"
        "HIST-R1,Legacy Supplies,500.00,USD,rejected\n",
    )
    async with realdb.client(key=TENANT, role="admin") as c:
        body = (await c.get("/api/dashboard")).json()

    # The row really is there — this is an exclusion from the metric, not from
    # the tenant's data.
    assert body["pipeline"]["rejected"] == 1
    assert body["touchless_rate"] == 100.0


@pytest.mark.asyncio
async def test_touchless_rate_excludes_a_csv_imported_done_row_from_both_legs(realdb):
    """An imported `done` row was already out of the NUMERATOR (it carries no
    approval stamp). Confirm it is now out of the DENOMINATOR too, so it can
    never be promoted back into the population by an evidence count.

    Baseline: one stamped `done` + one native rejection = 50.0%. Importing
    three more historical `done` rows leaves it at 50.0% — and the stamped
    imported row in the second half proves provenance beats evidence: even
    carrying `approval_date`, it does not re-enter the numerator.
    """
    await _seed_statuses(
        realdb,
        [(InvoiceStatus.done, True), (InvoiceStatus.rejected, False)],
    )
    async with realdb.client(key=TENANT, role="admin") as c:
        assert (await c.get("/api/dashboard")).json()["touchless_rate"] == 50.0

    await _import_invoices(
        realdb,
        "invoice_number,vendor_name,amount,currency,status\n"
        "HIST-D1,Legacy Supplies,100.00,USD,done\n"
        "HIST-D2,Legacy Supplies,200.00,USD,done\n"
        "HIST-D3,Legacy Supplies,300.00,USD,paid\n",
    )
    async with realdb.client(key=TENANT, role="admin") as c:
        body = (await c.get("/api/dashboard")).json()
    assert body["pipeline"]["done"] == 3
    assert body["touchless_rate"] == 50.0

    # An imported row that DOES carry an approval stamp (a future importer, or
    # a hand-repaired row) still stays out: provenance, not evidence, is what
    # removes it.
    await _seed_statuses(realdb, [(InvoiceStatus.done, True, _import_marker())])
    async with realdb.client(key=TENANT, role="admin") as c:
        assert (await c.get("/api/dashboard")).json()["touchless_rate"] == 50.0


@pytest.mark.asyncio
async def test_touchless_rate_still_counts_a_native_rejection(realdb):
    """Only PROVABLY imported rows leave the bounced leg. A tenant that never
    imports sees no change at all from this edit."""
    await _seed_statuses(
        realdb,
        [
            (InvoiceStatus.approved, True),
            (InvoiceStatus.rejected, False),
            (InvoiceStatus.rejected, False),
        ],
    )
    async with realdb.client(key=TENANT, role="admin") as c:
        body = (await c.get("/api/dashboard")).json()

    assert body["pipeline"]["rejected"] == 2
    assert body["touchless_rate"] == 33.3


@pytest.mark.asyncio
async def test_touchless_rate_treats_an_unmarked_row_as_native(realdb):
    """No marker means "we do not know", and the marker is written only going
    forward — so a row that predates it stays in the population rather than
    being reclassified on a guess.

    Both unmarked shapes are covered, because they behave differently in SQL:
    a row whose `meta` column was never written (SQL NULL — every invoice
    predating the marker) and one carrying OTHER keys (a cached audit summary,
    an `archived_at`). The rows are stamped `done`, which routes them through
    the evidence-count query where the distinction bites: Postgres' `?`
    operator returns NULL, not false, on a SQL-NULL jsonb, so a naive
    `NOT (meta ? 'imported')` drops every meta-less legacy row out of the
    NUMERATOR while leaving it in the denominator — 33.3% instead of 50.0%.
    """
    summary_meta = {"audit_summary": {"text": "auto-approved", "generated_at": "2026-01-01"}}
    await _seed_statuses(
        realdb,
        [
            (InvoiceStatus.done, True),  # meta IS NULL
            (InvoiceStatus.done, True, summary_meta),  # meta present, no marker
            (InvoiceStatus.rejected, False),  # meta IS NULL
            (InvoiceStatus.rejected, False, summary_meta),  # meta present, no marker
        ],
    )
    async with realdb.client(key=TENANT, role="admin") as c:
        body = (await c.get("/api/dashboard")).json()

    assert body["touchless_rate"] == 50.0


# ---------------------------------------------------------------------------
# 3c. touchless_rate — touchless means NO PERSON intervened
#
# The figure used to count every invoice that CLEARED review, whoever approved
# it — so it measured cleared-vs-rejected, not automation. It now uses the one
# definition in `services/touchless`: approved automatically, no human field /
# line-item correction, no exception a person decided. The experiments readout
# calls the same predicates; the last test proves the two agree.
# ---------------------------------------------------------------------------


async def _add_rows(realdb, *rows) -> None:
    async with realdb.sessionmaker(TENANT)() as s:
        s.add_all(rows)
        await s.commit()


async def _dashboard_rate(realdb) -> float:
    async with realdb.client(key=TENANT, role="admin") as c:
        return (await c.get("/api/dashboard")).json()["touchless_rate"]


@pytest.mark.asyncio
async def test_a_human_approved_invoice_is_not_touchless(realdb):
    """Both invoices cleared review and both carry the approval stamp — under
    the old definition this read 100.0%. Only the auto-approved one went
    straight through; the one a reviewer approved is in the denominator only.
    """
    org_id = realdb.info(TENANT).org_id
    auto_id, human_id = await _seed_statuses(
        realdb, [(InvoiceStatus.approved, True), (InvoiceStatus.approved, False)]
    )
    async with realdb.sessionmaker(TENANT)() as s:
        inv = await s.get(Invoice, human_id)
        inv.approval_date = utc_today()
        inv.approved_by = "Reviewer"
        s.add(_audit(org_id, human_id, "invoice.approved", actor_id=uuid.uuid4()))
        await s.commit()

    assert await _dashboard_rate(realdb) == 50.0


@pytest.mark.asyncio
async def test_an_auto_approved_untouched_invoice_is_touchless(realdb):
    await _seed_statuses(realdb, [(InvoiceStatus.payment_scheduled, True)])
    assert await _dashboard_rate(realdb) == 100.0


@pytest.mark.asyncio
async def test_a_cleared_invoice_with_no_auto_approval_evidence_is_not_touchless(realdb):
    """Positive evidence is required: a cleared invoice whose trail carries no
    `invoice.auto_approved` row (seeded, or approved before the action existed)
    is counted as decided, never as touchless."""
    org_id = realdb.info(TENANT).org_id
    async with realdb.sessionmaker(TENANT)() as s:
        ent = await _default_entity_id(s)
        s.add(_inv(org_id, ent, status=InvoiceStatus.approved, approval_date=utc_today()))
        await s.commit()
    assert await _dashboard_rate(realdb) == 0.0


@pytest.mark.parametrize(
    "action", ["invoice.edited", "invoice.line_items_edited", "invoice.gl_recoded"]
)
@pytest.mark.asyncio
async def test_an_auto_approved_invoice_a_person_corrected_is_not_touchless(realdb, action):
    """The machine approved it, but a person fixed the captured data first (or
    after) — that is manual intervention, whichever correction door it took."""
    org_id = realdb.info(TENANT).org_id
    _clean, corrected = await _seed_statuses(
        realdb, [(InvoiceStatus.approved, True), (InvoiceStatus.approved, True)]
    )
    await _add_rows(
        realdb,
        _audit(
            org_id,
            corrected,
            action,
            actor_id=uuid.uuid4(),
            details={"changes": {"amount": {"old": "100.00", "new": "110.00"}}},
        ),
    )
    assert await _dashboard_rate(realdb) == 50.0


@pytest.mark.asyncio
async def test_a_rejected_invoice_counts_in_the_denominator(realdb):
    await _seed_statuses(realdb, [(InvoiceStatus.approved, True), (InvoiceStatus.rejected, False)])
    assert await _dashboard_rate(realdb) == 50.0


@pytest.mark.asyncio
async def test_an_exception_a_person_decided_breaks_touchless_but_an_agent_decision_does_not(
    realdb,
):
    """Three auto-approved invoices, each with an exception: one resolved by a
    person, one escalated by a person, one resolved by the AP agent
    (`via: "agent"`). Only the agent-handled one stays touchless → 1/3."""
    org_id = realdb.info(TENANT).org_id
    ids = await _seed_statuses(realdb, [(InvoiceStatus.approved, True)] * 3)
    human_resolved, human_escalated, agent_resolved = ids
    rows = []
    for inv_id, action, details in (
        (human_resolved, "exception.resolved", {"new_status": "resolved"}),
        (human_escalated, "exception.escalated", {"new_status": "escalated"}),
        (agent_resolved, "exception.resolved", {"new_status": "resolved", "via": "agent"}),
    ):
        exc = APException(
            id=uuid.uuid4(),
            organization_id=org_id,
            invoice_id=inv_id,
            exception_type="po_mismatch",
            description="PO mismatch",
        )
        rows += [
            exc,
            _audit(
                org_id,
                exc.id,
                action,
                entity_type="exception",
                actor_id=uuid.uuid4(),
                details={"invoice_id": str(inv_id), **details},
            ),
        ]
    async with realdb.sessionmaker(TENANT)() as s:
        ent = await _default_entity_id(s)
        for r in rows:
            if isinstance(r, APException):
                r.entity_id = ent
        s.add_all([r for r in rows if isinstance(r, APException)])
        await s.flush()
        s.add_all([r for r in rows if isinstance(r, AuditLog)])
        await s.commit()

    assert await _dashboard_rate(realdb) == 33.3


@pytest.mark.asyncio
async def test_experiments_readout_and_dashboard_agree_on_the_same_invoices(realdb):
    """One definition everywhere: put every invoice of a mixed population in one
    experiment arm and the arm's `touchless_rate_pct` must equal the dashboard's
    `touchless_rate` — including the rows that are in neither leg."""
    from types import SimpleNamespace

    from app.api.workflow_experiments import _experiment_metric_rows
    from app.services.workflow_experiments import VARIANT_A, compute_experiment_results

    org_id = realdb.info(TENANT).org_id
    ids = await _seed_statuses(
        realdb,
        [
            (InvoiceStatus.approved, True),  # touchless
            (InvoiceStatus.done, True),  # touchless
            (InvoiceStatus.approved, True),  # corrected below → not touchless
            (InvoiceStatus.posted_in_erp, True),  # human-approved below
            (InvoiceStatus.rejected, False),  # denominator only
            (InvoiceStatus.done, False),  # skipped approval → neither leg
            (InvoiceStatus.ready_for_review, False),  # in flight → neither leg
        ],
    )
    await _add_rows(
        realdb,
        _audit(org_id, ids[2], "invoice.edited", actor_id=uuid.uuid4()),
        _audit(org_id, ids[3], "invoice.approved", actor_id=uuid.uuid4()),
    )

    dashboard = await _dashboard_rate(realdb)
    async with realdb.sessionmaker(TENANT)() as s:
        rows_a, rows_b = await _experiment_metric_rows(
            s, SimpleNamespace(assignments={str(i): VARIANT_A for i in ids})
        )
    res = compute_experiment_results(rows_a, rows_b, min_sample_per_variant=1)

    assert res.variant_a.completed_count == 5
    assert res.variant_a.touchless_count == 2
    assert res.variant_a.touchless_rate_pct == Decimal("40.0")
    assert Decimal(str(dashboard)) == res.variant_a.touchless_rate_pct


# ---------------------------------------------------------------------------
# 4. monthly_trend — a calendar-month GROUP BY needs a calendar-month window
# ---------------------------------------------------------------------------


def _anchor(today: date) -> date:
    """First day of the month five calendar months back — the window the
    endpoint anchors to."""
    n = today.year * 12 + (today.month - 1) - 5
    return today.replace(year=n // 12, month=n % 12 + 1, day=1)


async def _seed_trend(realdb, dates: list[date]) -> None:
    org_id = realdb.info(TENANT).org_id
    mk = realdb.sessionmaker(TENANT)
    async with mk() as s:
        ent = await _default_entity_id(s)
        for d in dates:
            s.add(_inv(org_id, ent, status=InvoiceStatus.approved, invoice_date=d))
        await s.commit()


@pytest.mark.asyncio
async def test_monthly_trend_oldest_bucket_is_a_whole_month(realdb, monkeypatch):
    """`today = 2026-12-31`: the anchor is 2026-07-01, but `today - 180 days`
    is 2026-07-04 — three days INTO the oldest bucket's month.

    So the old window produced a "2026-07" bar built from 4–31 July only: a
    partial month drawn beside five whole ones, which reads as a spend
    collapse and shifts every single day as the window slides. An invoice
    dated 2026-07-02 is inside that month but outside the old window — pre-fix
    it is missing from the trend entirely.
    """
    frozen = date(2026, 12, 31)
    monkeypatch.setattr("app.api.dashboard.utc_today", lambda: frozen)
    anchor = _anchor(frozen)
    assert anchor == date(2026, 7, 1)
    assert anchor < frozen - timedelta(days=180)  # the partial-bucket shape

    await _seed_trend(realdb, [anchor + timedelta(days=1), date(2026, 12, 15)])
    async with realdb.client(key=TENANT, role="admin") as c:
        trend = (await c.get("/api/dashboard")).json()["monthly_trend"]

    months = [r["month"] for r in trend]
    assert months == sorted(months)
    assert len(months) == len(set(months)) <= 6
    assert months[0] == "2026-07"
    assert next(r for r in trend if r["month"] == "2026-07")["count"] == 1


@pytest.mark.asyncio
async def test_monthly_trend_has_no_seventh_stub_bucket(realdb, monkeypatch):
    """The mirror shape. `today = 2026-06-15`: the anchor is 2026-01-01 but
    `today - 180 days` is 2025-12-17, so the old window reached back into a
    SEVENTH month and drew a bar for 17–31 December — 15 days of data labelled
    as a month, next to six whole ones.

    Pre-fix `months[0] == "2025-12"` and there are seven buckets.
    """
    frozen = date(2026, 6, 15)
    monkeypatch.setattr("app.api.dashboard.utc_today", lambda: frozen)
    anchor = _anchor(frozen)
    assert anchor == date(2026, 1, 1)
    assert anchor > frozen - timedelta(days=180)  # the seventh-bucket shape

    await _seed_trend(realdb, [date(2025, 12, 20), anchor, date(2026, 6, 1)])
    async with realdb.client(key=TENANT, role="admin") as c:
        trend = (await c.get("/api/dashboard")).json()["monthly_trend"]

    months = [r["month"] for r in trend]
    assert "2025-12" not in months
    assert months[0] == "2026-01"
    assert len(months) <= 6


# ---------------------------------------------------------------------------
# 5. overdue / due soon — counted over the whole book, not the capped list
# ---------------------------------------------------------------------------


async def _seed_due(mk, org_id, ent, today) -> None:
    """Twelve approved USD invoices a week overdue, more than the ten rows
    `upcoming_payments` carries, plus the edges of the predicate."""
    past = today - timedelta(days=7)
    async with mk() as s:
        rows = [
            _inv(org_id, ent, status=InvoiceStatus.approved, due_date=past, amount=Decimal("10.00"))
            for _ in range(12)
        ]
        rows += [
            # In review is projected outflow: the /cfo overdue card counts it.
            _inv(org_id, ent, status=InvoiceStatus.ready_for_review, due_date=past),
            # Another currency groups on its own code, at face value.
            _inv(
                org_id,
                ent,
                status=InvoiceStatus.approved,
                due_date=past,
                amount=_EUR_FACE,
                currency="EUR",
            ),
            # Terminal or settled: not owed, never overdue.
            _inv(org_id, ent, status=InvoiceStatus.rejected, due_date=past),
            _inv(org_id, ent, status=InvoiceStatus.paid, due_date=past),
            # Due today is on time: due soon, not overdue.
            _inv(org_id, ent, status=InvoiceStatus.approved, due_date=today),
            # No due date: cannot be timed, so neither.
            _inv(org_id, ent, status=InvoiceStatus.approved, due_date=None),
        ]
        rescheduled = _inv(org_id, ent, status=InvoiceStatus.approved, due_date=past)
        slipped = _inv(
            org_id, ent, status=InvoiceStatus.approved, due_date=today + timedelta(days=30)
        )
        s.add_all([*rows, rescheduled, slipped])
        await s.flush()
        # The payment schedule's date wins over the invoice's, both ways.
        s.add(PaymentSchedule(invoice_id=rescheduled.id, due_date=today + timedelta(days=3)))
        s.add(PaymentSchedule(invoice_id=slipped.id, due_date=past))
        await s.commit()


@pytest.mark.asyncio
async def test_overdue_counts_the_whole_book_and_matches_the_cfo_card(realdb):
    """Fourteen USD invoices and one EUR invoice are owed and past due (twelve
    approved, one in review, one whose schedule slipped into the past, the EUR
    one). `upcoming_payments` stops at ten, so a count derived from it read 10;
    `overdue_count` reads 15, and it is the same count the forecast's overdue
    leg reports (the /cfo "Overdue (owed now)" card, decisions §449), because
    both read `services/open_ap_due`.
    """
    org_id = realdb.info(TENANT).org_id
    mk = realdb.sessionmaker(TENANT)
    today = utc_today()
    async with mk() as s:
        ent = await _default_entity_id(s)
    await _seed_due(mk, org_id, ent, today)

    async with realdb.client(key=TENANT, role="admin") as c:
        r = await c.get("/api/dashboard")
        forecast = (await c.get("/api/analytics/cashflow_forecast")).json()
    assert r.status_code == 200, r.text
    body = r.json()

    assert len(body["upcoming_payments"]) == 10
    assert body["overdue_count"] == 15
    assert forecast["totals"]["overdue_count"] == body["overdue_count"]
    assert body["overdue_total"] == [
        {"currency": "EUR", "amount": float(_EUR_FACE), "count": 1},
        # 12 × 10.00 + the in-review 1000.00 + the slipped 1000.00.
        {"currency": "USD", "amount": 2120.0, "count": 14},
    ]
    # Due soon: due today, and the past-dated invoice rescheduled three days out.
    assert body["due_soon_count"] == 2
    assert body["due_soon_total"] == [{"currency": "USD", "amount": 2000.0, "count": 2}]
    # Every overdue row here fell due seven days ago, by its own date or by
    # its schedule's; the rescheduled one is no longer late and does not count.
    assert body["overdue_oldest_days"] == 7


@pytest.mark.asyncio
async def test_due_soon_window_edges_and_a_twice_scheduled_invoice(realdb):
    """`DUE_SOON_DAYS` out is inside the window and a day later is not, for
    the due-soon count and for `upcoming_payments` alike (both read the one
    constant). An invoice with two schedule rows is one invoice, timed by the
    newer row and counted once at its full amount, not once per row."""
    org_id = realdb.info(TENANT).org_id
    mk = realdb.sessionmaker(TENANT)
    today = utc_today()
    edge = today + timedelta(days=DUE_SOON_DAYS)
    async with mk() as s:
        ent = await _default_entity_id(s)
        last_day = _inv(org_id, ent, status=InvoiceStatus.approved, due_date=edge)
        day_after = _inv(
            org_id, ent, status=InvoiceStatus.approved, due_date=edge + timedelta(days=1)
        )
        twice = _inv(
            org_id,
            ent,
            status=InvoiceStatus.approved,
            due_date=today + timedelta(days=60),
            amount=Decimal("250.00"),
        )
        s.add_all([last_day, day_after, twice])
        await s.flush()
        then = datetime.now(UTC)
        s.add_all(
            [
                # Older row: outside the window. Newer row: inside it.
                PaymentSchedule(
                    invoice_id=twice.id,
                    due_date=today + timedelta(days=30),
                    created_at=then - timedelta(days=1),
                ),
                PaymentSchedule(
                    invoice_id=twice.id, due_date=today + timedelta(days=2), created_at=then
                ),
            ]
        )
        await s.commit()

    async with realdb.client(key=TENANT, role="admin") as c:
        body = (await c.get("/api/dashboard")).json()
    assert body["due_soon_count"] == 2
    assert body["due_soon_total"] == [{"currency": "USD", "amount": 1250.0, "count": 2}]
    assert body["overdue_count"] == 0
    upcoming = {p["id"] for p in body["upcoming_payments"]}
    assert str(last_day.id) in upcoming
    assert str(day_after.id) not in upcoming


@pytest.mark.asyncio
async def test_overdue_with_nothing_owed_is_zero_and_empty(realdb):
    async with realdb.client(key=TENANT, role="admin") as c:
        body = (await c.get("/api/dashboard")).json()
    assert body["overdue_count"] == 0
    assert body["overdue_total"] == []
    assert body["overdue_oldest_days"] is None
    assert body["due_soon_count"] == 0
    assert body["due_soon_total"] == []


@pytest.mark.asyncio
async def test_overdue_oldest_days_is_the_oldest_row_the_overdue_count_counts(realdb):
    """`overdue_oldest_days` is read off the rows `overdue_count` counts, by
    the date that makes them overdue (the current schedule's, else the
    invoice's own), across currencies.

    An older date on a row that is NOT counted must not set it: a paid
    invoice, a rejected one, and one whose schedule moved it back into the
    future. A row counted only because its schedule slipped is aged by the
    schedule, not by its own later date. One day late is 1; due today is not
    late at all.
    """
    org_id = realdb.info(TENANT).org_id
    mk = realdb.sessionmaker(TENANT)
    today = utc_today()
    async with mk() as s:
        ent = await _default_entity_id(s)

        def owed(days_late: int, **kw) -> Invoice:
            kw.setdefault("status", InvoiceStatus.approved)
            return _inv(org_id, ent, due_date=today - timedelta(days=days_late), **kw)

        s.add_all([owed(0), owed(1)])
        await s.commit()
    async with realdb.client(key=TENANT, role="admin") as c:
        body = (await c.get("/api/dashboard")).json()
    assert body["overdue_count"] == 1
    assert body["overdue_oldest_days"] == 1

    async with mk() as s:
        # Not owed, so not overdue, however old.
        s.add_all([owed(400, status=InvoiceStatus.paid), owed(300, status=InvoiceStatus.rejected)])
        rescheduled = owed(200)
        slipped = _inv(org_id, ent, status=InvoiceStatus.approved, due_date=today)
        # In review and in another currency: counted, and the oldest.
        s.add_all([rescheduled, slipped, owed(12, status=InvoiceStatus.ready_for_review)])
        s.add(owed(9, currency="EUR"))
        await s.flush()
        s.add(PaymentSchedule(invoice_id=rescheduled.id, due_date=today + timedelta(days=5)))
        s.add(PaymentSchedule(invoice_id=slipped.id, due_date=today - timedelta(days=4)))
        await s.commit()
    async with realdb.client(key=TENANT, role="admin") as c:
        body = (await c.get("/api/dashboard")).json()
        listed = (await c.get("/api/invoices", params={"overdue": "true"})).json()
    # 1, 4 (slipped), 9 (EUR) and 12 days late.
    assert body["overdue_count"] == listed["total"] == 4
    assert body["overdue_oldest_days"] == 12

    # The oldest one is paid off: the figure moves to the next oldest.
    async with mk() as s:
        oldest = (
            await s.execute(select(Invoice).where(Invoice.status == InvoiceStatus.ready_for_review))
        ).scalar_one()
        oldest.status = InvoiceStatus.paid
        await s.commit()
    async with realdb.client(key=TENANT, role="ap_clerk") as c:
        body = (await c.get("/api/dashboard")).json()
    assert body["overdue_count"] == 3
    assert body["overdue_oldest_days"] == 9


# Creates a second entity: multi-entity is plan-gated (docs/decisions.md §258).
@pytest.mark.plan("scale")
@pytest.mark.asyncio
async def test_overdue_is_scoped_to_the_selected_entity(realdb):
    org_id = realdb.info(TENANT).org_id
    mk = realdb.sessionmaker(TENANT)
    today = utc_today()
    async with realdb.client(key=TENANT, role="admin") as c:
        r = await c.post("/api/entities", json={"name": "Overdue Sub", "slug": "overdue-sub"})
        assert r.status_code == 201, r.text
        sub_id = r.json()["id"]
        default_id = next(e["id"] for e in (await c.get("/api/entities")).json() if e["is_default"])

    async with mk() as s:
        s.add(
            _inv(
                org_id,
                uuid.UUID(default_id),
                status=InvoiceStatus.approved,
                due_date=today - timedelta(days=20),
            )
        )
        for _ in range(2):
            s.add(
                _inv(
                    org_id,
                    uuid.UUID(sub_id),
                    status=InvoiceStatus.approved,
                    due_date=today - timedelta(days=2),
                )
            )
        await s.commit()

    async with realdb.client(key=TENANT, role="admin") as c:
        consolidated = (await c.get("/api/dashboard")).json()
        scoped = (await c.get("/api/dashboard", headers={"X-Entity-ID": sub_id})).json()

    assert consolidated["overdue_count"] == 3
    assert scoped["overdue_count"] == 2
    assert scoped["overdue_total"] == [{"currency": "USD", "amount": 2000.0, "count": 2}]
    # The oldest overdue row is the default entity's: out of the sub's scope.
    assert consolidated["overdue_oldest_days"] == 20
    assert scoped["overdue_oldest_days"] == 2


# ---------------------------------------------------------------------------
# 6. `GET /api/invoices?overdue=true` — the list the mobile Overdue card opens
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_overdue_list_filter_returns_exactly_the_rows_the_dashboard_counts(realdb):
    """The card's tap-through lands on `?overdue=true`, so the list must hold the
    same fifteen invoices `overdue_count` counts — past ten, the in-review row,
    the slipped schedule and the EUR row in; the due-today, undated, settled,
    rejected and rescheduled-forward rows out — and `/counts` and `/ids` must
    describe that same set (`services/open_ap_due.overdue_invoice_ids`)."""
    org_id = realdb.info(TENANT).org_id
    mk = realdb.sessionmaker(TENANT)
    today = utc_today()
    async with mk() as s:
        ent = await _default_entity_id(s)
    await _seed_due(mk, org_id, ent, today)

    async with realdb.client(key=TENANT, role="admin") as c:
        dash = (await c.get("/api/dashboard")).json()
        r = await c.get("/api/invoices", params={"overdue": "true", "page_size": 50})
        counts = (await c.get("/api/invoices/counts", params={"overdue": "true"})).json()
        ids = (await c.get("/api/invoices/ids", params={"overdue": "true"})).json()
    assert r.status_code == 200, r.text
    body = r.json()

    assert body["total"] == dash["overdue_count"] == 15
    assert len(body["items"]) == 15
    assert {row["status"] for row in body["items"]} == {"approved", "ready_for_review"}
    assert sorted(row["currency"] for row in body["items"]).count("EUR") == 1
    assert counts["total"] == 15

    # `/counts` prices the rows it counts, so over the overdue set its money
    # is the dashboard's `overdue_total`, row for row.
    # `/counts` sends each amount as an exact decimal string (decisions §823)
    # and the dashboard as a JSON number, so compare the values, not the wire.
    def _priced(rows):
        return [(r["currency"], Decimal(str(r["amount"])), r["count"]) for r in rows]

    assert _priced(counts["totals"]) == _priced(dash["overdue_total"])
    assert all(isinstance(r["amount"], str) for r in counts["totals"])
    assert counts["counts"] == {"approved": 14, "ready_for_review": 1}
    assert ids["total"] == 15
    assert set(ids["ids"]) == {row["id"] for row in body["items"]}


@pytest.mark.asyncio
async def test_overdue_list_filter_excludes_a_row_due_today_and_composes_with_status(realdb):
    org_id = realdb.info(TENANT).org_id
    mk = realdb.sessionmaker(TENANT)
    today = utc_today()
    async with mk() as s:
        ent = await _default_entity_id(s)
        late = _inv(org_id, ent, status=InvoiceStatus.approved, due_date=today - timedelta(days=1))
        on_time = _inv(org_id, ent, status=InvoiceStatus.approved, due_date=today)
        in_review = _inv(
            org_id,
            ent,
            status=InvoiceStatus.ready_for_review,
            due_date=today - timedelta(days=1),
        )
        s.add_all([late, on_time, in_review])
        await s.commit()
        late_id, on_time_id, review_id = str(late.id), str(on_time.id), str(in_review.id)

    async with realdb.client(key=TENANT, role="admin") as c:
        overdue = (await c.get("/api/invoices", params={"overdue": "true"})).json()
        approved_overdue = (
            await c.get("/api/invoices", params={"overdue": "true", "status": "approved"})
        ).json()
        unfiltered = (
            await c.get("/api/invoices", params={"overdue": "false", "page_size": 100})
        ).json()

    assert {row["id"] for row in overdue["items"]} == {late_id, review_id}
    assert [row["id"] for row in approved_overdue["items"]] == [late_id]
    # `overdue=false` is "not filtered", not "not overdue".
    assert {late_id, on_time_id, review_id} <= {row["id"] for row in unfiltered["items"]}


# Creates a second entity: multi-entity is plan-gated (docs/decisions.md §258).
@pytest.mark.plan("scale")
@pytest.mark.asyncio
async def test_overdue_list_filter_is_scoped_to_the_selected_entity(realdb):
    org_id = realdb.info(TENANT).org_id
    mk = realdb.sessionmaker(TENANT)
    today = utc_today()
    async with realdb.client(key=TENANT, role="admin") as c:
        r = await c.post("/api/entities", json={"name": "Overdue List", "slug": "overdue-list"})
        assert r.status_code == 201, r.text
        sub_id = r.json()["id"]
        default_id = next(e["id"] for e in (await c.get("/api/entities")).json() if e["is_default"])

    async with mk() as s:
        s.add(
            _inv(
                org_id,
                uuid.UUID(default_id),
                status=InvoiceStatus.approved,
                due_date=today - timedelta(days=2),
            )
        )
        for _ in range(2):
            s.add(
                _inv(
                    org_id,
                    uuid.UUID(sub_id),
                    status=InvoiceStatus.approved,
                    due_date=today - timedelta(days=2),
                )
            )
        await s.commit()

    async with realdb.client(key=TENANT, role="admin") as c:
        consolidated = (await c.get("/api/invoices", params={"overdue": "true"})).json()
        scoped = (
            await c.get(
                "/api/invoices", params={"overdue": "true"}, headers={"X-Entity-ID": sub_id}
            )
        ).json()
        scoped_dash = (await c.get("/api/dashboard", headers={"X-Entity-ID": sub_id})).json()

    assert consolidated["total"] == 3
    assert scoped["total"] == scoped_dash["overdue_count"] == 2


# ---------------------------------------------------------------------------
# 7. One effective due date across the count, the upcoming list, the payment
#    queue row and the aging bands (decisions §565)
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_a_rescheduled_invoice_reads_the_same_overdue_state_everywhere(realdb):
    """Two approved invoices whose payment schedule moved their due date, one
    each way, and one whose payment completed before its `paid` sync-back.

    * `pushed`: own date 20 days past, rescheduled 3 days out. Not overdue in
      the count, not flagged in the upcoming list or the queue row, `current`
      in both aging builders.
    * `pulled`: own date 30 days out, rescheduled 10 days past. Overdue in the
      count, flagged in the list and the queue row, in the 1-30 band.
    * `paid_out`: overdue by any date, but a completed payment means the money
      has left: neither counted nor listed (`open_ap_due.paid_out`).

    Each list row shows the effective date and carries the invoice's own.
    """
    from app.services.ap_commitments import aging_snapshot_buckets

    org_id = realdb.info(TENANT).org_id
    mk = realdb.sessionmaker(TENANT)
    today = utc_today()
    async with mk() as s:
        ent = await _default_entity_id(s)
        pushed = _inv(
            org_id,
            ent,
            status=InvoiceStatus.approved,
            due_date=today - timedelta(days=20),
            amount=Decimal("100.00"),
        )
        pulled = _inv(
            org_id,
            ent,
            status=InvoiceStatus.approved,
            due_date=today + timedelta(days=30),
            amount=Decimal("200.00"),
        )
        paid_out = _inv(
            org_id,
            ent,
            status=InvoiceStatus.payment_scheduled,
            due_date=today - timedelta(days=5),
            amount=Decimal("400.00"),
        )
        s.add_all([pushed, pulled, paid_out])
        await s.flush()
        s.add_all(
            [
                PaymentSchedule(invoice_id=pushed.id, due_date=today + timedelta(days=3)),
                PaymentSchedule(invoice_id=pulled.id, due_date=today - timedelta(days=10)),
                Payment(
                    entity_id=ent,
                    invoice_id=paid_out.id,
                    amount=Decimal("400.00"),
                    method="ach",
                    provider="mock",
                    status="completed",
                    completed_at=today,
                ),
            ]
        )
        await s.commit()

    async with realdb.client(key=TENANT, role="admin") as c:
        dash = (await c.get("/api/dashboard")).json()
        overdue_list = (await c.get("/api/invoices", params={"overdue": "true"})).json()
        queue_r = await c.get("/api/payments/queue", params={"page_size": 100})
    assert queue_r.status_code == 200, queue_r.text
    queue = {row["id"]: row for row in queue_r.json()["items"]}

    # The count and the list it opens.
    assert dash["overdue_count"] == 1
    assert {row["id"] for row in overdue_list["items"]} == {str(pulled.id)}
    assert dash["due_soon_count"] == 1

    # The upcoming list: same flags, effective date shown, own date carried.
    upcoming = {row["id"]: row for row in dash["upcoming_payments"]}
    assert set(upcoming) == {str(pushed.id), str(pulled.id)}
    assert upcoming[str(pushed.id)]["is_overdue"] is False
    assert upcoming[str(pushed.id)]["due_date"] == (today + timedelta(days=3)).isoformat()
    assert upcoming[str(pushed.id)]["own_due_date"] == (today - timedelta(days=20)).isoformat()
    assert upcoming[str(pulled.id)]["is_overdue"] is True
    assert upcoming[str(pulled.id)]["due_date"] == (today - timedelta(days=10)).isoformat()
    # Overdue first: the list is ordered on the effective date.
    assert [row["id"] for row in dash["upcoming_payments"]] == [str(pulled.id), str(pushed.id)]

    # The payment queue row (the paid-out invoice has a live payment, so it is
    # not a queue row at all).
    assert str(paid_out.id) not in queue
    assert queue[str(pushed.id)]["is_overdue"] is False
    assert queue[str(pushed.id)]["due_date"] == (today + timedelta(days=3)).isoformat()
    assert queue[str(pushed.id)]["own_due_date"] == (today - timedelta(days=20)).isoformat()
    assert queue[str(pulled.id)]["is_overdue"] is True
    assert queue[str(pulled.id)]["due_date"] == (today - timedelta(days=10)).isoformat()
    queue_order = [i for i in queue if i in {str(pushed.id), str(pulled.id)}]
    assert queue_order == [str(pulled.id), str(pushed.id)]

    # The aging bands, dashboard and snapshot alike. Aging keeps the AP
    # balance's population (F-4), so the paid-out invoice still bands, on its
    # own date (no schedule): 1-30.
    assert dash["aging"]["current"] == 100.0
    assert dash["aging"]["days_30"] == 600.0
    async with mk() as s:
        snap = await aging_snapshot_buckets(s, today=today, reporting_currency="USD")
    assert snap["current"] == Decimal("100.00")
    assert snap["days_30"] == Decimal("600.00")


@pytest.mark.asyncio
async def test_a_completed_payment_that_does_not_discharge_leaves_the_invoice_owed(realdb):
    """`paid_out` is `payment_coverage`'s `covered`, not `status == completed`
    (decisions §569). Four invoices due five days ago, each with a `completed`
    payment:

    * `minted`: a run's card leg, card minted but never charged: in flight,
      still owed, so overdue in the count, the list and the forecast.
    * `settled_card`: card leg whose card SETTLED in full: discharged, gone.
    * `short`: a rail settled 9,500 of 10,000: held short, still owed.
    * `full`: a rail settled in full: discharged, gone.
    """
    from app.models.virtual_card import VirtualCard

    org_id = realdb.info(TENANT).org_id
    mk = realdb.sessionmaker(TENANT)
    today = utc_today()
    past = today - timedelta(days=5)
    face = Decimal("10000.00")
    async with mk() as s:
        ent = await _default_entity_id(s)
        minted, settled_card, short, full = (
            _inv(org_id, ent, status=InvoiceStatus.payment_scheduled, due_date=past, amount=face)
            for _ in range(4)
        )
        s.add_all([minted, settled_card, short, full])
        await s.flush()

        def _pay(inv, **kw):
            return Payment(
                entity_id=ent,
                invoice_id=inv.id,
                amount=face,
                provider="mock",
                status="completed",
                completed_at=today,
                **{"method": "ach", **kw},
            )

        minted_pay = _pay(minted, method="virtual_card")
        card_pay = _pay(settled_card, method="virtual_card")
        s.add_all(
            [
                minted_pay,
                card_pay,
                _pay(short, settled_amount=Decimal("9500.00"), settled_currency="USD"),
                _pay(full, settled_amount=face, settled_currency="USD"),
            ]
        )
        await s.flush()
        for inv, pay, status, charged in (
            (minted, minted_pay, "active", None),
            (settled_card, card_pay, "completed", face),
        ):
            s.add(
                VirtualCard(
                    organization_id=org_id,
                    entity_id=ent,
                    invoice_id=inv.id,
                    payment_id=pay.id,
                    card_provider="mock",
                    provider_card_id=f"pc-{uuid.uuid4().hex[:12]}",
                    amount_limit=face,
                    amount_charged=charged,
                    status=status,
                )
            )
        await s.commit()

    async with realdb.client(key=TENANT, role="admin") as c:
        dash = (await c.get("/api/dashboard")).json()
        overdue_list = (await c.get("/api/invoices", params={"overdue": "true"})).json()
        forecast = (await c.get("/api/analytics/cashflow_forecast")).json()

    owed = {str(minted.id), str(short.id)}
    assert {row["id"] for row in overdue_list["items"]} == owed
    assert dash["overdue_count"] == 2
    assert forecast["totals"]["overdue_count"] == 2

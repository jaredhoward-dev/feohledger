"""Endpoint tests for the tax (1099) router — backend/app/api/tax.py.

The pure 1099-report dataclass/threshold logic is covered in
``test_tax_1099.py``; the W-9 S3-key sanitisation in
``test_file_upload_security.py``. This file covers the HTTP surface end
to end against the real-Postgres harness:

  - GET /api/tax/1099-report            — aggregates completed payments by vendor
  - PATCH /api/tax/vendors/{id}/w9      — update W-9 fields without a file
  - POST  /api/tax/vendors/{id}/w9      — upload the W-9 PDF (S3 mocked)

Plus the cross-cutting invariants: RBAC (admin/ap_manager vs ap_clerk/cfo),
tenant isolation (a row inserted under tenant A is invisible to tenant B),
and the year-Query validation bounds.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from decimal import Decimal

import pytest
from sqlalchemy import text

from app.models.invoice import Invoice, InvoiceStatus
from app.models.payment import Payment
from app.models.vendor import Vendor

# ---------------------------------------------------------------------------
from app.utils.dates import utc_today

# Arrange helpers
# ---------------------------------------------------------------------------


async def _make_vendor(realdb, key: str, **overrides) -> uuid.UUID:
    mk = realdb.sessionmaker(key)
    vendor_id = uuid.uuid4()
    fields = dict(
        id=vendor_id,
        name="Acme Supplies",
        organization_id=realdb.info(key).org_id,
    )
    fields.update(overrides)
    async with mk() as s:
        s.add(Vendor(**fields))
        await s.commit()
    return vendor_id


async def _make_paid_vendor(
    realdb,
    key: str,
    *,
    name: str,
    amount: str,
    year: int,
    eligible: bool = True,
    w9: bool = True,
    currency: str | None = "USD",
) -> uuid.UUID:
    """Vendor + invoice + completed payment in the target year.

    ``currency`` is the INVOICE's currency, which is also what ``Payment.amount``
    is denominated in (``prepare_international_payment`` sets
    ``amount=invoice.amount``). The 1099 total only counts a payment it can
    resolve into US dollars, so a payment on a non-USD invoice is correctly
    excluded as unconvertible. See
    ``currency_conversion.payment_reporting_amount_sql``.
    """
    mk = realdb.sessionmaker(key)
    org_id = realdb.info(key).org_id
    vendor_id = uuid.uuid4()
    invoice_id = uuid.uuid4()
    async with mk() as s:
        s.add(
            Vendor(
                id=vendor_id,
                name=name,
                organization_id=org_id,
                tax_id="12-3456789",
                is_1099_eligible=eligible,
                w9_file_key=("w9/key.pdf" if w9 else None),
                tax_classification="individual",
            )
        )
        s.add(
            Invoice(
                id=invoice_id,
                organization_id=org_id,
                invoice_number="INV-1",
                vendor_name=name,
                vendor_id=vendor_id,
                amount=Decimal(amount),
                currency=currency,
                status=InvoiceStatus.paid,
            )
        )
        # Flush so the vendor + invoice rows exist before the Payment's FKs are
        # checked (no ORM relationship links them, so the unit-of-work won't
        # order the inserts on its own).
        await s.flush()
        s.add(
            Payment(
                id=uuid.uuid4(),
                invoice_id=invoice_id,
                amount=Decimal(amount),
                status="completed",
                completed_at=datetime(year, 6, 1),
            )
        )
        await s.commit()
    return vendor_id


# ---------------------------------------------------------------------------
# GET /api/tax/1099-report
# ---------------------------------------------------------------------------


async def _set_reporting_currency(realdb, org_id, currency: str | None) -> None:
    """Set (or clear) ``Organization.settings.reporting_currency`` on the
    control plane — the report labels its totals with the resolved value."""
    from sqlalchemy import select

    from app.models.organization import Organization

    mk = realdb.control_sessionmaker()
    async with mk() as s:
        org = (await s.execute(select(Organization).where(Organization.id == org_id))).scalar_one()
        settings = dict(org.settings or {})
        if currency is None:
            settings.pop("reporting_currency", None)
        else:
            settings["reporting_currency"] = currency
        org.settings = settings
        await s.commit()


async def test_1099_report_aggregates_completed_payments(realdb):
    await _make_paid_vendor(realdb, "a", name="Contractor", amount="2500.00", year=2026)

    async with realdb.client(key="a", role="ap_manager") as c:
        resp = await c.get("/api/tax/1099-report", params={"year": 2026})

    assert resp.status_code == 200
    body = resp.json()
    assert body["year"] == 2026
    # OBBBA: $2,000 for payments made after 2025 (tests/test_tax_1099_thresholds.py).
    assert body["threshold_usd"] == "2000"
    row = next(r for r in body["rows"] if r["vendor_name"] == "Contractor")
    assert row["ytd_paid"] == "2500.00"
    assert row["over_threshold"] is True
    assert row["payment_count"] == 1
    assert body["vendor_count_eligible_over_threshold"] == 1
    assert body["total_reportable"] == "2500.00"
    # Back-compat alias still present with the same value.
    assert body["total_reportable_usd"] == "2500.00"
    # Currency is explicit — the org default resolves to USD here.
    assert body["currency"] == "USD"


async def test_1099_report_is_in_dollars_whatever_the_reporting_currency(realdb):
    """A 1099 is filed in US dollars and its thresholds are dollar figures, so a
    EUR-reporting tenant's report is still in USD.

    It used to resolve payments into the reporting currency: €2,500 was compared
    against the $2,000 threshold, flagged over it and offered for filing in a
    box the IRS reads as dollars, while the $2,500 actually paid to a US
    contractor was dropped as unconvertible. Now the dollar payment is reported
    and the euro one, which has no dollar figure on record, is left out and
    counted (decisions §35), never added at face value.
    """
    org_id = realdb.info("a").org_id
    await _set_reporting_currency(realdb, org_id, "EUR")
    try:
        await _make_paid_vendor(
            realdb, "a", name="EuroContractor", amount="2500.00", year=2026, currency="EUR"
        )
        await _make_paid_vendor(
            realdb, "a", name="DollarContractor", amount="2500.00", year=2026, currency="USD"
        )
        async with realdb.client(key="a", role="ap_manager") as c:
            resp = await c.get("/api/tax/1099-report", params={"year": 2026})
            dash = await c.get("/api/tax/1099-dashboard", params={"year": 2026})
        assert resp.status_code == 200, resp.text
        body = resp.json()
        assert body["currency"] == "USD"
        assert body["total_reportable"] == "2500.00"
        assert body["unconverted_payment_count"] == 1
        euro = next(r for r in body["rows"] if r["vendor_name"] == "EuroContractor")
        dollar = next(r for r in body["rows"] if r["vendor_name"] == "DollarContractor")
        assert Decimal(euro["ytd_paid"]) == 0
        assert euro["over_threshold"] is False
        assert euro["unconverted_payment_count"] == 1
        assert dollar["ytd_paid"] == "2500.00"
        assert dollar["over_threshold"] is True
        # The dashboard is the same aggregation, so the same currency.
        assert dash.status_code == 200, dash.text
        assert dash.json()["currency"] == "USD"
        assert dash.json()["total_reportable"] == "2500.00"
    finally:
        await _set_reporting_currency(realdb, org_id, None)


async def test_1099_report_leaves_out_a_payment_on_an_unknown_currency_invoice(realdb):
    """A completed 700.00 payment on an invoice that records no currency
    (decisions §473) is in no stated currency, so `payment_reporting_amount_sql`
    cannot express it in USD: it is absent from the USD 1099 figure and counted
    as unconverted, never added at face value beside the 2500.00 USD one."""
    await _make_paid_vendor(realdb, "a", name="Contractor", amount="2500.00", year=2026)
    await _make_paid_vendor(
        realdb, "a", name="NoCurrency", amount="700.00", year=2026, currency=None
    )

    async with realdb.client(key="a", role="ap_manager") as c:
        resp = await c.get("/api/tax/1099-report", params={"year": 2026})

    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["currency"] == "USD"
    assert body["total_reportable"] == "2500.00"
    assert body["unconverted_payment_count"] == 1
    usd_row = next(r for r in body["rows"] if r["vendor_name"] == "Contractor")
    unknown_row = next(r for r in body["rows"] if r["vendor_name"] == "NoCurrency")
    assert usd_row["ytd_paid"] == "2500.00"
    assert usd_row["unconverted_payment_count"] == 0
    assert Decimal(unknown_row["ytd_paid"]) == 0
    assert unknown_row["unconverted_payment_count"] == 1


async def _add_paid_invoice(
    realdb, key: str, vendor_id: uuid.UUID, *, amount: str, currency: str, year: int
) -> None:
    """One more paid invoice + completed payment for an existing vendor."""
    mk = realdb.sessionmaker(key)
    invoice_id = uuid.uuid4()
    async with mk() as s:
        s.add(
            Invoice(
                id=invoice_id,
                organization_id=realdb.info(key).org_id,
                invoice_number=f"INV-{currency}",
                vendor_name="Contractor",
                vendor_id=vendor_id,
                amount=Decimal(amount),
                currency=currency,
                status=InvoiceStatus.paid,
            )
        )
        await s.flush()
        s.add(
            Payment(
                id=uuid.uuid4(),
                invoice_id=invoice_id,
                amount=Decimal(amount),
                status="completed",
                completed_at=datetime(year, 7, 1),
            )
        )
        await s.commit()


async def test_a_1099_with_an_unconverted_payment_is_not_filed_or_rendered(realdb):
    """A CAD-home tenant pays a US contractor CAD 3,000 and USD 1,500. The
    1099 counts the USD 1,500 (under the $2,000 threshold) and leaves the CAD
    payment out as unconverted, so the batch used to file nothing and nothing
    stopped it: a contractor who may be over the threshold went unreported.

    Now the e-file batch is refused whole, naming the counts (never the CAD
    amount), and claims no idempotency slot; the vendor's form download is
    refused the same way."""
    from sqlalchemy import select

    from app.models.tax_filing import Tax1099Filing

    org_id = realdb.info("a").org_id
    await _set_reporting_currency(realdb, org_id, "CAD")
    try:
        vendor_id = await _make_paid_vendor(
            realdb, "a", name="Contractor", amount="1500.00", year=2026, currency="USD"
        )
        await _add_paid_invoice(realdb, "a", vendor_id, amount="3000.00", currency="CAD", year=2026)
        async with realdb.client(key="a", role="ap_manager") as c:
            report = await c.get("/api/tax/1099-report", params={"year": 2026})
            filed = await c.post(
                "/api/tax/1099/file", json={"year": 2026, "idempotency_key": "cad-mix"}
            )
            pdf = await c.get(f"/api/tax/vendors/{vendor_id}/1099", params={"year": 2026})

        row = next(r for r in report.json()["rows"] if r["vendor_id"] == str(vendor_id))
        assert row["ytd_paid"] == "1500.00"
        assert row["unconverted_payment_count"] == 1

        assert filed.status_code == 409, filed.text
        detail = filed.json()["detail"]
        assert detail["code"] == "tax_1099_batch_unconverted"
        assert detail["params"] == {"vendor_count": 1, "payment_count": 1}
        assert "3000" not in detail["message"] and "CAD" not in detail["message"]

        assert pdf.status_code == 409, pdf.text
        assert pdf.json()["detail"]["code"] == "tax_1099_vendor_unconverted"
        assert pdf.json()["detail"]["params"] == {"count": 1}

        # Refused before the slot is claimed: the retry, once the dollar
        # figure is on record, is not answered `already_filed`.
        async with realdb.sessionmaker("a")() as s:
            claimed = (
                await s.execute(
                    select(Tax1099Filing).where(Tax1099Filing.idempotency_key == "cad-mix")
                )
            ).scalar_one_or_none()
        assert claimed is None
    finally:
        await _set_reporting_currency(realdb, org_id, None)


# ---------------------------------------------------------------------------
# PUT /api/payments/{id}/usd-reported-amount  (decisions §901)
# ---------------------------------------------------------------------------


async def _only_payment_id(realdb, key: str, vendor_id: uuid.UUID, *, currency: str) -> uuid.UUID:
    """The id of the one payment on the vendor's one invoice in ``currency``."""
    from sqlalchemy import select

    async with realdb.sessionmaker(key)() as s:
        return (
            await s.execute(
                select(Payment.id)
                .join(Invoice, Invoice.id == Payment.invoice_id)
                .where(Invoice.vendor_id == vendor_id, Invoice.currency == currency)
            )
        ).scalar_one()


async def _usd_figure_audit_rows(realdb, key: str, payment_id: uuid.UUID) -> list:
    from sqlalchemy import select

    from app.models.workflow import AuditLog

    async with realdb.sessionmaker(key)() as s:
        return list(
            (
                await s.execute(
                    select(AuditLog)
                    .where(
                        AuditLog.entity_id == payment_id,
                        AuditLog.action.like("payment.usd_figure_%"),
                    )
                    .order_by(AuditLog.created_at)
                )
            ).scalars()
        )


_FIGURE = {
    "usd_amount": "2190.00",
    "rate_source": "Bank of Canada daily rate",
    "rate_as_of": "2026-07-01",
}


async def test_a_recorded_usd_figure_is_what_the_1099_counts_for_a_cad_payment(realdb):
    """The CAD-home tenant of the test above records the dollar figure of its
    CAD 3,000 payment. The 1099 then counts USD 1,500 + 2,190, nothing is left
    unconverted, the vendor is over the threshold, and the batch is no longer
    refused for a missing figure. Recording the same figure again writes no
    second audit row."""
    org_id = realdb.info("a").org_id
    await _set_reporting_currency(realdb, org_id, "CAD")
    try:
        vendor_id = await _make_paid_vendor(
            realdb, "a", name="Contractor", amount="1500.00", year=2026, currency="USD"
        )
        await _add_paid_invoice(realdb, "a", vendor_id, amount="3000.00", currency="CAD", year=2026)
        payment_id = await _only_payment_id(realdb, "a", vendor_id, currency="CAD")

        async with realdb.client(key="a", role="ap_manager") as c:
            recorded = await c.put(f"/api/payments/{payment_id}/usd-reported-amount", json=_FIGURE)
            again = await c.put(f"/api/payments/{payment_id}/usd-reported-amount", json=_FIGURE)
            report = await c.get("/api/tax/1099-report", params={"year": 2026})
            filed = await c.post(
                "/api/tax/1099/file", json={"year": 2026, "idempotency_key": "cad-recorded"}
            )

        assert recorded.status_code == 200, recorded.text
        body = recorded.json()
        assert body["usd_reported_amount"] == 2190.0
        assert body["usd_reported_rate_source"] == "Bank of Canada daily rate"
        assert body["usd_reported_as_of"] == "2026-07-01"
        assert body["usd_reported_at"]
        # The payment's own amount is untouched: still CAD 3,000.
        assert body["amount"] == 3000.0
        assert again.status_code == 200, again.text

        row = next(r for r in report.json()["rows"] if r["vendor_id"] == str(vendor_id))
        assert row["ytd_paid"] == "3690.00"
        assert row["unconverted_payment_count"] == 0
        assert row["over_threshold"] is True

        # Whatever else the batch answers, it is no longer refused for a
        # payment without a dollar figure, and it does not fail.
        assert filed.status_code < 500, filed.text
        detail = filed.json().get("detail") if filed.status_code >= 400 else None
        code = detail.get("code") if isinstance(detail, dict) else None
        assert code != "tax_1099_batch_unconverted", filed.text

        rows = await _usd_figure_audit_rows(realdb, "a", payment_id)
        assert [r.action for r in rows] == ["payment.usd_figure_recorded"]
        details = rows[0].details
        assert details["usd_amount"] == "2190.00"
        assert details["rate_source"] == "Bank of Canada daily rate"
        assert details["rate_as_of"] == "2026-07-01"
        assert details["payment_currency"] == "CAD"
        assert details["tax_year"] == 2026
        assert details["tax_year_had_filing"] is False
        assert rows[0].actor_id is not None
    finally:
        await _set_reporting_currency(realdb, org_id, None)


async def test_a_usd_figure_correction_keeps_the_old_figure_and_stops_at_a_filing(realdb):
    """A different figure is a correction: the audit row carries the figure it
    replaced. Once a 1099 filing exists for the payment's year (anything but a
    batch the partner rejected whole) a correction is refused and the recorded
    figure stands; the same figure again is still answered 200."""
    from app.models.tax_filing import Tax1099Filing

    org_id = realdb.info("a").org_id
    vendor_id = await _make_paid_vendor(
        realdb, "a", name="Contractor", amount="3000.00", year=2026, currency="CAD"
    )
    payment_id = await _only_payment_id(realdb, "a", vendor_id, currency="CAD")
    corrected = {**_FIGURE, "usd_amount": "2205.50", "rate_source": "IRS yearly average rate"}

    async with realdb.client(key="a", role="cfo") as c:
        first = await c.put(f"/api/payments/{payment_id}/usd-reported-amount", json=_FIGURE)
        second = await c.put(f"/api/payments/{payment_id}/usd-reported-amount", json=corrected)
    assert first.status_code == 200, first.text
    assert second.status_code == 200, second.text
    assert second.json()["usd_reported_amount"] == 2205.5

    rows = await _usd_figure_audit_rows(realdb, "a", payment_id)
    assert [r.action for r in rows] == [
        "payment.usd_figure_recorded",
        "payment.usd_figure_corrected",
    ]
    previous = rows[1].details["previous"]
    assert previous["usd_amount"] == "2190.00"
    assert previous["rate_source"] == "Bank of Canada daily rate"
    assert previous["rate_as_of"] == "2026-07-01"
    assert previous["recorded_at"]

    async def _add_filing(status: str, key: str) -> None:
        async with realdb.sessionmaker("a")() as s:
            s.add(
                Tax1099Filing(
                    organization_id=org_id,
                    tax_year=2026,
                    provider="mock",
                    idempotency_key=key,
                    status=status,
                )
            )
            await s.commit()

    # A batch rejected whole filed nothing: corrections stay open.
    await _add_filing("rejected", "rejected-batch")
    async with realdb.client(key="a", role="cfo") as c:
        after_rejected = await c.put(
            f"/api/payments/{payment_id}/usd-reported-amount", json=_FIGURE
        )
    assert after_rejected.status_code == 200, after_rejected.text

    await _add_filing("accepted", "accepted-batch")
    async with realdb.client(key="a", role="cfo") as c:
        refused = await c.put(f"/api/payments/{payment_id}/usd-reported-amount", json=corrected)
        same = await c.put(f"/api/payments/{payment_id}/usd-reported-amount", json=_FIGURE)
        report = await c.get("/api/tax/1099-report", params={"year": 2026})
    assert refused.status_code == 409, refused.text
    assert refused.json()["detail"]["code"] == "payment_usd_figure_year_filed"
    assert refused.json()["detail"]["params"] == {"tax_year": 2026}
    assert same.status_code == 200, same.text
    row = next(r for r in report.json()["rows"] if r["vendor_id"] == str(vendor_id))
    assert row["ytd_paid"] == "2190.00"
    assert len(await _usd_figure_audit_rows(realdb, "a", payment_id)) == 3


async def test_a_first_usd_figure_may_be_recorded_after_a_filing_and_says_so(realdb):
    """No filed form counted a payment without a figure, so the first figure is
    not a change to anything filed. The audit row records that a filing existed."""
    from app.models.tax_filing import Tax1099Filing

    vendor_id = await _make_paid_vendor(
        realdb, "a", name="Contractor", amount="3000.00", year=2026, currency="CAD"
    )
    payment_id = await _only_payment_id(realdb, "a", vendor_id, currency="CAD")
    async with realdb.sessionmaker("a")() as s:
        s.add(
            Tax1099Filing(
                organization_id=realdb.info("a").org_id,
                tax_year=2026,
                provider="mock",
                idempotency_key="earlier",
                status="accepted",
            )
        )
        await s.commit()

    async with realdb.client(key="a", role="admin") as c:
        resp = await c.put(f"/api/payments/{payment_id}/usd-reported-amount", json=_FIGURE)
    assert resp.status_code == 200, resp.text
    rows = await _usd_figure_audit_rows(realdb, "a", payment_id)
    assert rows[0].details["tax_year_had_filing"] is True


async def test_a_usd_figure_is_refused_where_one_is_already_established(realdb):
    """A payment in dollars states its own figure, and a payment that has not
    completed has no tax year: both are refused with a code and nothing is
    written or audited. A clerk is refused by the permission."""
    from sqlalchemy import select, update

    vendor_id = await _make_paid_vendor(
        realdb, "a", name="Dollar", amount="900.00", year=2026, currency="USD"
    )
    usd_payment = await _only_payment_id(realdb, "a", vendor_id, currency="USD")

    async with realdb.client(key="a", role="ap_manager") as c:
        established = await c.put(f"/api/payments/{usd_payment}/usd-reported-amount", json=_FIGURE)
        missing = await c.put(f"/api/payments/{uuid.uuid4()}/usd-reported-amount", json=_FIGURE)
    assert established.status_code == 409, established.text
    assert established.json()["detail"]["code"] == "payment_usd_figure_established"
    assert established.json()["detail"]["params"] == {"basis": "invoice_currency"}
    assert missing.status_code == 404

    async with realdb.sessionmaker("a")() as s:
        await s.execute(
            update(Invoice).where(Invoice.vendor_id == vendor_id).values(currency="CAD")
        )
        await s.execute(
            update(Payment)
            .where(Payment.id == usd_payment)
            .values(status="processing", completed_at=None)
        )
        await s.commit()

    async with realdb.client(key="a", role="ap_manager") as c:
        not_completed = await c.put(
            f"/api/payments/{usd_payment}/usd-reported-amount", json=_FIGURE
        )
    assert not_completed.status_code == 409, not_completed.text
    assert not_completed.json()["detail"]["code"] == "payment_usd_figure_not_completed"

    async with realdb.client(key="a", role="ap_clerk") as c:
        clerk = await c.put(f"/api/payments/{usd_payment}/usd-reported-amount", json=_FIGURE)
    assert clerk.status_code == 403

    async with realdb.sessionmaker("a")() as s:
        stored = (
            await s.execute(select(Payment.usd_reported_amount).where(Payment.id == usd_payment))
        ).scalar_one()
    assert stored is None
    assert await _usd_figure_audit_rows(realdb, "a", usd_payment) == []


async def test_a_usd_figure_is_refused_while_a_filing_for_its_year_is_in_flight(realdb):
    """`POST /api/tax/1099/file` holds the (workspace, tax year) lock from
    before it builds its report until its transaction ends, across the partner
    call. Held here on a second session exactly as the route takes it: a
    correction then is refused at once, 409, with nothing written, where it
    used to commit unseen between the report and the filing. Released, the
    same request is accepted."""
    from app.services.payment_usd_figure import tax_year_lock_sql

    org_id = realdb.info("a").org_id
    vendor_id = await _make_paid_vendor(
        realdb, "a", name="Contractor", amount="3000.00", year=2026, currency="CAD"
    )
    payment_id = await _only_payment_id(realdb, "a", vendor_id, currency="CAD")
    corrected = {**_FIGURE, "usd_amount": "2205.50"}
    url = f"/api/payments/{payment_id}/usd-reported-amount"

    async with realdb.client(key="a", role="cfo") as c:
        first = await c.put(url, json=_FIGURE)
        assert first.status_code == 200, first.text

        async with realdb.sessionmaker("a")() as filing:
            await filing.execute(tax_year_lock_sql(org_id, 2026))
            held = await c.put(url, json=corrected)
            # The same figure again changes nothing, so it asks for no lock.
            repeat = await c.put(url, json=_FIGURE)
            await filing.rollback()

        released = await c.put(url, json=corrected)

    assert held.status_code == 409, held.text
    assert held.json()["detail"]["code"] == "payment_usd_figure_filing_in_progress"
    assert held.json()["detail"]["params"] == {"tax_year": 2026}
    assert repeat.status_code == 200, repeat.text
    assert released.status_code == 200, released.text
    rows = await _usd_figure_audit_rows(realdb, "a", payment_id)
    assert [r.action for r in rows] == [
        "payment.usd_figure_recorded",
        "payment.usd_figure_corrected",
    ]


def test_the_filing_door_takes_the_tax_year_lock_before_it_builds_its_report():
    """Source-read: the lock orders nothing unless the filing takes it before
    the report it files from, and the writer before it asks whether the year
    was filed."""
    import inspect

    from app.api import tax
    from app.services import payment_usd_figure

    filing = inspect.getsource(tax.file_1099_batch)
    assert filing.count("tax_year_lock_sql(org_id, body.year)") == 1
    assert filing.index("tax_year_lock_sql(") < filing.index("build_1099_report(")

    writer = inspect.getsource(payment_usd_figure.record_usd_figure)
    # The writer reads the filed years, then judges the write by them, both
    # under the lock (the gate the History verdict shares, decisions §912).
    lock = writer.index("tax_year_lock_sql(")
    filed = writer.index("years_with_filing(")
    assert lock < filed < writer.index("usd_figure_write_refusal(")


@pytest.mark.parametrize(
    ("rate_as_of", "accepted"),
    [
        ("2026-01-01", True),  # a yearly average dated at the start of the tax year
        ("2026-06-01", True),  # the day of payment
        ("2025-12-31", False),  # the year before
        ("2019-06-01", False),
    ],
)
async def test_a_usd_figure_rate_date_must_suit_the_payment(realdb, rate_as_of, accepted):
    """The rate is of the payment's tax year (or the week before the payment):
    a 2019 rate on a 2026 payment is refused, coded, with the window."""
    vendor_id = await _make_paid_vendor(
        realdb, "a", name="Contractor", amount="3000.00", year=2026, currency="CAD"
    )
    payment_id = await _only_payment_id(realdb, "a", vendor_id, currency="CAD")
    async with realdb.client(key="a", role="ap_manager") as c:
        resp = await c.put(
            f"/api/payments/{payment_id}/usd-reported-amount",
            json={**_FIGURE, "rate_as_of": rate_as_of},
        )
    if accepted:
        assert resp.status_code == 200, resp.text
        return
    assert resp.status_code == 422, resp.text
    detail = resp.json()["detail"]
    assert detail["code"] == "payment_usd_figure_as_of_out_of_range"
    assert detail["params"] == {"earliest": "2026-01-01", "latest": "2027-12-31"}
    assert await _usd_figure_audit_rows(realdb, "a", payment_id) == []


async def test_a_recorded_usd_figure_is_not_read_by_the_home_currency_rollups(realdb):
    """The figure is for the 1099 only. The payments summary of a tenant that
    reports in dollars still leaves the CAD payment out of its dollar total."""
    vendor_id = await _make_paid_vendor(
        realdb, "a", name="Contractor", amount="3000.00", year=utc_today().year, currency="CAD"
    )
    payment_id = await _only_payment_id(realdb, "a", vendor_id, currency="CAD")
    # The rate's date has to suit the payment's own year, whenever this runs.
    figure = {**_FIGURE, "rate_as_of": utc_today().isoformat()}
    async with realdb.client(key="a", role="ap_manager") as c:
        before = await c.get("/api/payments/summary")
        recorded = await c.put(f"/api/payments/{payment_id}/usd-reported-amount", json=figure)
        after = await c.get("/api/payments/summary")
    assert recorded.status_code == 200, recorded.text
    assert before.status_code == 200, before.text
    assert after.json() == before.json()


def _report_row(report: dict, vendor_id: uuid.UUID) -> dict:
    return next(r for r in report["rows"] if r["vendor_id"] == str(vendor_id))


async def test_1099_report_marks_what_changed_after_the_year_was_filed(realdb):
    """A payment that lands in a year after its batch went out (decisions
    §905). The report marks the vendor it takes over the threshold as owed a
    form, and the filed vendor whose total moved with the filed and current
    amounts. A repeat of the filing under its key answers the stored result,
    which names neither, and the report goes on saying so."""
    filed_id = await _make_paid_vendor(realdb, "a", name="Filed", amount="3000.00", year=2026)
    late_id = await _make_paid_vendor(realdb, "a", name="Late", amount="1500.00", year=2026)

    async with realdb.client(key="a", role="ap_manager") as c:
        before = (await c.get("/api/tax/1099-report", params={"year": 2026})).json()
        filing = await c.post("/api/tax/1099/file", json={"year": 2026, "idempotency_key": "y26"})
        at_filing = (await c.get("/api/tax/1099-report", params={"year": 2026})).json()

    assert before["filing_in_force"] is False
    assert before["vendor_count_changed_since_filing"] == 0
    assert filing.status_code == 200, filing.text
    assert filing.json()["status"] == "accepted"
    assert [f["vendor_id"] for f in filing.json()["forms"]] == [str(filed_id)]
    # Filed and unchanged: in force, nothing marked. The vendor under the
    # threshold is not owed a form.
    assert at_filing["filing_in_force"] is True
    assert at_filing["vendor_count_changed_since_filing"] == 0
    assert at_filing["vendor_count_form_owed_after_filing"] == 0
    assert at_filing["vendor_count_filed_amount_differs"] == 0
    for vendor_id in (filed_id, late_id):
        row = _report_row(at_filing, vendor_id)
        assert row["changed_since_filing"] is False
        assert row["forms_owed_after_filing"] == []
        assert row["filed_amount_differences"] == []

    # Two payments dated inside the filed year arrive afterwards.
    await _add_paid_invoice(realdb, "a", late_id, amount="800.00", currency="USD", year=2026)
    await _add_paid_invoice(realdb, "a", filed_id, amount="100.00", currency="USD", year=2026)

    async with realdb.client(key="a", role="ap_manager") as c:
        repeat = await c.post("/api/tax/1099/file", json={"year": 2026, "idempotency_key": "y26"})
        after = (await c.get("/api/tax/1099-report", params={"year": 2026})).json()

    assert repeat.status_code == 200, repeat.text
    assert repeat.json()["already_filed"] is True
    assert [f["vendor_id"] for f in repeat.json()["forms"]] == [str(filed_id)]

    assert after["filing_in_force"] is True
    assert after["vendor_count_changed_since_filing"] == 2
    assert after["vendor_count_form_owed_after_filing"] == 1
    assert after["vendor_count_filed_amount_differs"] == 1

    late = _report_row(after, late_id)
    assert late["over_threshold"] is True
    assert late["changed_since_filing"] is True
    assert late["forms_owed_after_filing"] == ["1099-NEC"]
    assert late["filed_amount_differences"] == []

    moved = _report_row(after, filed_id)
    assert moved["changed_since_filing"] is True
    assert moved["forms_owed_after_filing"] == []
    (difference,) = moved["filed_amount_differences"]
    assert difference["form_type"] == "1099-NEC"
    assert Decimal(difference["filed_amount"]) == Decimal("3000.00")
    assert Decimal(difference["current_amount"]) == Decimal("3100.00")
    assert difference["boxes"] == [
        {"box": "NEC-1", "filed_amount": "3000.00", "current_amount": "3100.00"}
    ]
    assert [f["amounts_kept"] for f in after["filings"]] == ["boxes"]

    # The comparison reads the forms as sent. Without them the filing is an
    # older one: read from its stored result, by the form total, and it says so.
    async with realdb.sessionmaker("a")() as s:
        await s.execute(text("DELETE FROM tax_1099_filed_forms"))
        await s.commit()
    async with realdb.client(key="a", role="cfo") as c:
        older = (await c.get("/api/tax/1099-report", params={"year": 2026})).json()
    assert [f["amounts_kept"] for f in older["filings"]] == ["form_totals"]
    assert _report_row(older, late_id)["forms_owed_after_filing"] == ["1099-NEC"]
    (difference,) = _report_row(older, filed_id)["filed_amount_differences"]
    assert (difference["filed_amount"], difference["boxes"]) == ("3000.00", [])


async def test_a_filing_stores_each_form_as_it_was_sent(realdb):
    """Decisions §984: type, total and boxes, equal to the payload the partner
    was handed, already in the filing's transaction when it is called."""
    from unittest.mock import patch

    from app.services.tax_filing_adapters.mock_adapter import MockTaxFilingAdapter

    vendor_ids = {
        await _make_paid_vendor(realdb, "a", name=f"Filed {n}", amount=amount, year=2026)
        for n, amount in enumerate(("3000.00", "2500.55"))
    }
    payloads: list = []

    class _Partner(MockTaxFilingAdapter):
        async def submit_batch(self, *, forms, **kwargs):
            payloads.extend(forms)
            # The claim is not visible outside its transaction, nor are its forms.
            async with realdb.sessionmaker("a")() as other:
                for table in ("tax_1099_filings", "tax_1099_filed_forms"):
                    assert await other.scalar(text(f"SELECT count(*) FROM {table}")) == 0
            return await super().submit_batch(forms=forms, **kwargs)

    with patch("app.api.tax.get_tax_filing_adapter", return_value=_Partner({})):
        async with realdb.client(key="a", role="ap_manager") as c:
            filed = await c.post("/api/tax/1099/file", json={"year": 2026})
    assert filed.status_code == 200, filed.text

    async with realdb.sessionmaker("a")() as s:
        rows = (await s.execute(text("SELECT * FROM tax_1099_filed_forms"))).mappings().all()
    assert {r["vendor_id"] for r in rows} == vendor_ids
    assert {str(r["filing_id"]) for r in rows} == {filed.json()["filing_id"]}
    assert {
        (str(r["vendor_id"]), r["form_type"], r["amount"], tuple(r["box_amounts"].items()))
        for r in rows
    } == {
        (p.vendor_id, "1099-NEC", p.box_amount, (("NEC-1", str(p.box_amount)),)) for p in payloads
    }
    # Exactly these columns: no name and no TIN.
    assert set(rows[0]) == {"id", "filing_id", "vendor_id", "form_type", "amount", "box_amounts"}


async def test_a_rejection_that_names_no_form_is_shown_and_marks_nobody_owed(realdb):
    """The `tax1099` reply mapping stores an entry with no `external_id` as
    vendor "" in a `partial` batch (decisions §984)."""
    from unittest.mock import patch

    from app.services.tax_filing_adapters.tax1099_adapter import Tax1099FilingAdapter

    a_id = await _make_paid_vendor(realdb, "a", name="A", amount="3000.00", year=2026)
    b_id = await _make_paid_vendor(realdb, "a", name="B", amount="2500.00", year=2026)

    class _Partner(Tax1099FilingAdapter):
        async def submit_batch(self, *, tax_year, forms, idempotency_key):
            reply = {
                "confirmation_number": "C-1",
                "results": [
                    {"external_id": str(a_id), "form_type": "1099-NEC", "status": "accepted"},
                    {"status": "rejected", "error_code": "tin_invalid"},
                ],
            }
            return self._result(reply, tax_year=tax_year, sent=len(forms))

    with patch("app.api.tax.get_tax_filing_adapter", return_value=_Partner({"api_key": "k"})):
        async with realdb.client(key="a", role="ap_manager") as c:
            filed = await c.post("/api/tax/1099/file", json={"year": 2026})
            report = (await c.get("/api/tax/1099-report", params={"year": 2026})).json()
    assert filed.json()["status"] == "partial"
    assert [f["unresolved_count"] for f in report["filings"]] == [1]
    assert _report_row(report, b_id)["forms_unresolved"] == ["1099-NEC"]
    assert _report_row(report, b_id)["forms_owed_after_filing"] == []
    assert _report_row(report, a_id)["forms_unresolved"] == []


async def test_a_partner_call_that_fails_leaves_no_filing_and_no_forms(realdb):
    from unittest.mock import patch

    from app.services.tax_filing_adapters.mock_adapter import MockTaxFilingAdapter

    await _make_paid_vendor(realdb, "a", name="Filed", amount="3000.00", year=2026)

    class _Down(MockTaxFilingAdapter):
        async def submit_batch(self, **_kwargs):
            raise RuntimeError("partner down")

    with patch("app.api.tax.get_tax_filing_adapter", return_value=_Down({})):
        async with realdb.client(key="a", role="ap_manager") as c:
            with pytest.raises(RuntimeError, match="partner down"):
                await c.post("/api/tax/1099/file", json={"year": 2026})
    async with realdb.sessionmaker("a")() as s:
        for table in ("tax_1099_filings", "tax_1099_filed_forms"):
            assert await s.scalar(text(f"SELECT count(*) FROM {table}")) == 0


async def _filings_for_key(realdb, key: str, idempotency_key: str) -> list:
    from sqlalchemy import select

    from app.models.tax_filing import Tax1099Filing

    async with realdb.sessionmaker(key)() as s:
        return list(
            (
                await s.execute(
                    select(Tax1099Filing)
                    .where(Tax1099Filing.idempotency_key == idempotency_key)
                    .order_by(Tax1099Filing.submitted_at, Tax1099Filing.created_at)
                )
            )
            .scalars()
            .all()
        )


async def _filed_audit_rows(realdb, key: str) -> list:
    from sqlalchemy import select

    from app.models.workflow import AuditLog

    async with realdb.sessionmaker(key)() as s:
        return list(
            (
                await s.execute(
                    select(AuditLog)
                    .where(AuditLog.action == "tax_1099.filed")
                    .order_by(AuditLog.created_at)
                )
            )
            .scalars()
            .all()
        )


async def test_a_batch_rejected_whole_is_sent_again_by_the_same_request(realdb):
    """Decisions §911. The partner explicitly rejects the batch whole. That
    filing is kept and holds no key, so the SAME request (no key of its own,
    as `/tax` sends it) files again as a new row; the filing then in force
    answers every repeat and is never sent twice."""
    from unittest.mock import patch

    from app.services.tax_filing_adapters.mock_adapter import MockTaxFilingAdapter

    org_id = realdb.info("a").org_id
    default_key = f"{org_id}:2026:1099-NEC"
    request = {"year": 2026}
    vendor_id = await _make_paid_vendor(realdb, "a", name="Filed", amount="3000.00", year=2026)

    refusing = MockTaxFilingAdapter({"simulate": "reject_batch"})
    with patch("app.api.tax.get_tax_filing_adapter", return_value=refusing):
        async with realdb.client(key="a", role="ap_manager") as c:
            rejected = await c.post("/api/tax/1099/file", json=request)
    assert rejected.status_code == 200, rejected.text
    assert rejected.json()["status"] == "rejected"
    assert rejected.json()["confirmation_number"] is None
    assert rejected.json()["already_filed"] is False
    assert rejected.json()["attempt"] == 1
    assert rejected.json()["replaces_filing_id"] is None

    async with realdb.client(key="a", role="ap_manager") as c:
        resent = await c.post("/api/tax/1099/file", json=request)
        repeat = await c.post("/api/tax/1099/file", json=request)
        report = (await c.get("/api/tax/1099-report", params={"year": 2026})).json()

    assert resent.status_code == 200, resent.text
    assert resent.json()["status"] == "accepted"
    assert resent.json()["already_filed"] is False
    assert resent.json()["attempt"] == 2
    assert resent.json()["replaces_filing_id"] == rejected.json()["filing_id"]
    assert resent.json()["filing_id"] != rejected.json()["filing_id"]
    assert [f["vendor_id"] for f in resent.json()["forms"]] == [str(vendor_id)]

    # The accepted filing holds the key: a repeat is answered from the store.
    assert repeat.status_code == 200, repeat.text
    assert repeat.json()["already_filed"] is True
    assert repeat.json()["filing_id"] == resent.json()["filing_id"]
    assert repeat.json()["confirmation_number"] == resent.json()["confirmation_number"]
    assert repeat.json()["attempt"] == 2
    assert repeat.json()["replaces_filing_id"] == rejected.json()["filing_id"]
    assert report["filing_in_force"] is True

    # Both rows are kept, the rejected one untouched.
    rows = await _filings_for_key(realdb, "a", default_key)
    assert [r.status for r in rows] == ["rejected", "accepted"]
    assert str(rows[0].id) == rejected.json()["filing_id"]
    # Each row records why it was refused and the reference it carried.
    assert rows[0].result["reason_code"] == "batch_rejected"
    assert rows[0].result["partner_reference"] == default_key
    assert rows[1].result["reason_code"] is None
    assert rows[1].result["partner_reference"] == f"{default_key}:attempt-2"

    # One audit row per send, none for the repeat; the re-send names what it follows.
    audit = await _filed_audit_rows(realdb, "a")
    assert [(a.details["status"], a.details["attempt"]) for a in audit] == [
        ("rejected", 1),
        ("accepted", 2),
    ]
    assert audit[0].details["replaces_filing_id"] is None
    assert audit[1].details["replaces_filing_id"] == rejected.json()["filing_id"]
    assert [(a.details["reason_code"], a.details["partner_reference"]) for a in audit] == [
        ("batch_rejected", default_key),
        (None, f"{default_key}:attempt-2"),
    ]


async def test_a_resend_after_a_rejection_carries_its_own_partner_reference(realdb):
    """A partner that dedupes on the reference would answer a re-send with the
    rejection it already gave, so each attempt after the first sends its own
    (decisions §911). A second rejection is one more kept row."""
    from unittest.mock import patch

    from app.services.tax_filing_adapters.base import FilingBatchResult

    sent: list[str] = []

    async def _reject_whole(*, tax_year, forms, idempotency_key):
        sent.append(idempotency_key)
        return FilingBatchResult(
            status="rejected",
            provider="mock",
            confirmation_number=None,
            tax_year=tax_year,
            submitted_count=len(forms),
            accepted_count=0,
            rejected_count=len(forms),
            forms=[],
        )

    from types import SimpleNamespace

    adapter = SimpleNamespace(provider_name="mock", submit_batch=_reject_whole)
    await _make_paid_vendor(realdb, "a", name="Filed", amount="3000.00", year=2026)
    request = {"year": 2026, "idempotency_key": "refused-twice"}

    with patch("app.api.tax.get_tax_filing_adapter", return_value=adapter):
        async with realdb.client(key="a", role="ap_manager") as c:
            answers = [await c.post("/api/tax/1099/file", json=request) for _ in range(3)]

    assert [a.status_code for a in answers] == [200, 200, 200]
    assert [a.json()["attempt"] for a in answers] == [1, 2, 3]
    assert all(a.json()["already_filed"] is False for a in answers)
    assert sent == ["refused-twice", "refused-twice:attempt-2", "refused-twice:attempt-3"]
    rows = await _filings_for_key(realdb, "a", "refused-twice")
    assert [r.status for r in rows] == ["rejected", "rejected", "rejected"]


async def test_a_batch_the_partner_took_without_a_verdict_holds_its_key(realdb):
    """Decisions §911. A partner that answers with a confirmation number and
    no per-form results yet has the batch. It is stored `pending` with the
    confirmation number, in force; a second send is answered from the store
    and makes no partner call. Read as `rejected`, the next click would have
    sent the same forms again under a new reference."""
    from unittest.mock import patch

    from app.services.tax_filing_adapters.mock_adapter import MockTaxFilingAdapter

    await _make_paid_vendor(realdb, "a", name="Filed", amount="3000.00", year=2026)
    calls = 0
    acking = MockTaxFilingAdapter({"simulate": "async_ack"})
    real_submit = acking.submit_batch

    async def _counted(**kwargs):
        nonlocal calls
        calls += 1
        return await real_submit(**kwargs)

    acking.submit_batch = _counted
    request = {"year": 2026}
    with patch("app.api.tax.get_tax_filing_adapter", return_value=acking):
        async with realdb.client(key="a", role="ap_manager") as c:
            first = await c.post("/api/tax/1099/file", json=request)
            second = await c.post("/api/tax/1099/file", json=request)
            report = (await c.get("/api/tax/1099-report", params={"year": 2026})).json()

    assert first.status_code == 200, first.text
    assert first.json()["status"] == "pending"
    assert first.json()["confirmation_number"]
    assert first.json()["already_filed"] is False
    assert second.status_code == 200, second.text
    assert second.json()["already_filed"] is True
    assert second.json()["filing_id"] == first.json()["filing_id"]
    assert second.json()["confirmation_number"] == first.json()["confirmation_number"]
    assert second.json()["attempt"] == 1
    assert calls == 1
    assert report["filing_in_force"] is True
    rows = await _filings_for_key(realdb, "a", f"{realdb.info('a').org_id}:2026:1099-NEC")
    assert [r.status for r in rows] == ["pending"]


async def test_a_rejection_that_carries_a_confirmation_number_is_stored_in_force(realdb):
    """The API's own check on an adapter's verdict (`status_to_store`): a
    result called `rejected` that carries a confirmation number is never
    re-sendable, whatever the adapter said."""
    from types import SimpleNamespace
    from unittest.mock import patch

    from app.services.tax_filing_adapters.base import FilingBatchResult

    calls = 0

    async def _contradictory(*, tax_year, forms, idempotency_key):
        nonlocal calls
        calls += 1
        return FilingBatchResult(
            status="rejected",
            provider="mock",
            confirmation_number="PARTNER-123",
            tax_year=tax_year,
            submitted_count=len(forms),
            accepted_count=0,
            rejected_count=0,
            forms=[],
        )

    adapter = SimpleNamespace(provider_name="mock", submit_batch=_contradictory)
    await _make_paid_vendor(realdb, "a", name="Filed", amount="3000.00", year=2026)
    request = {"year": 2026, "idempotency_key": "contradiction"}
    with patch("app.api.tax.get_tax_filing_adapter", return_value=adapter):
        async with realdb.client(key="a", role="ap_manager") as c:
            first = await c.post("/api/tax/1099/file", json=request)
            second = await c.post("/api/tax/1099/file", json=request)

    assert first.json()["status"] == "pending"
    assert first.json()["confirmation_number"] == "PARTNER-123"
    assert second.json()["already_filed"] is True
    assert calls == 1


async def test_a_batch_with_no_form_in_it_is_refused_and_leaves_nothing(realdb):
    """Decisions §911. No vendor reaches a threshold: nothing is sent. 409
    `tax_1099_nothing_to_file`, no filing row, no audit row, no partner call,
    however many times it is asked."""
    from unittest.mock import patch

    from sqlalchemy import select

    from app.models.tax_filing import Tax1099Filing

    await _make_paid_vendor(realdb, "a", name="Small", amount="100.00", year=2026)

    def _no_partner_call(_config):
        return _NeverCalled()

    class _NeverCalled:
        provider_name = "mock"

        async def submit_batch(self, **_kwargs):
            raise AssertionError("an empty batch must not reach the partner")

    with patch("app.api.tax.get_tax_filing_adapter", _no_partner_call):
        async with realdb.client(key="a", role="ap_manager") as c:
            answers = [await c.post("/api/tax/1099/file", json={"year": 2026}) for _ in range(2)]

    for answer in answers:
        assert answer.status_code == 409, answer.text
        assert answer.json()["detail"]["code"] == "tax_1099_nothing_to_file"
        assert answer.json()["detail"]["params"] == {"tax_year": 2026, "form_type": "1099-NEC"}
    async with realdb.sessionmaker("a")() as s:
        assert (await s.execute(select(Tax1099Filing))).scalars().all() == []
    assert await _filed_audit_rows(realdb, "a") == []


async def test_an_idempotency_key_used_for_one_tax_year_cannot_file_another(realdb):
    """Decisions §911. A key is one batch's, and the filing lock is per tax
    year: a caller's key already used for 2025 (in any status, a rejected
    attempt included) is refused for 2026 rather than answered with the 2025
    filing or filed beside it."""
    from app.models.tax_filing import Tax1099Filing

    org_id = realdb.info("a").org_id
    await _make_paid_vendor(realdb, "a", name="Filed", amount="3000.00", year=2026)
    async with realdb.sessionmaker("a")() as s:
        for key, status in (("shared", "accepted"), ("shared-rejected", "rejected")):
            s.add(
                Tax1099Filing(
                    organization_id=org_id,
                    tax_year=2025,
                    provider="mock",
                    idempotency_key=key,
                    status=status,
                )
            )
        await s.commit()

    async with realdb.client(key="a", role="ap_manager") as c:
        for key in ("shared", "shared-rejected"):
            answer = await c.post("/api/tax/1099/file", json={"year": 2026, "idempotency_key": key})
            assert answer.status_code == 409, answer.text
            assert answer.json()["detail"]["code"] == "tax_1099_key_used_for_another_year"
            assert answer.json()["detail"]["params"] == {"tax_year": 2026, "filed_tax_year": 2025}
            assert [r.tax_year for r in await _filings_for_key(realdb, "a", key)] == [2025]
        # The 2025 batch itself still answers under its key.
        same_year = await c.post(
            "/api/tax/1099/file", json={"year": 2025, "idempotency_key": "shared"}
        )
    assert same_year.status_code == 200, same_year.text
    assert same_year.json()["already_filed"] is True


@pytest.mark.parametrize("status", ["pending", "accepted", "partial"])
async def test_a_filing_in_force_holds_its_key_and_a_rejected_one_does_not(realdb, status):
    """`uq_tax_1099_filing_key_in_force`: a second row under a key is refused
    by the database while a pending, accepted or partial filing holds it, and
    allowed beside any number of rejected ones. A stored filing in force is
    answered `already_filed` whatever its status; the partner is not called."""
    from unittest.mock import patch

    from sqlalchemy.exc import IntegrityError

    from app.models.tax_filing import Tax1099Filing

    org_id = realdb.info("a").org_id

    def _row(row_status: str) -> Tax1099Filing:
        return Tax1099Filing(
            organization_id=org_id,
            tax_year=2026,
            provider="mock",
            idempotency_key="held",
            status=row_status,
        )

    async with realdb.sessionmaker("a")() as s:
        s.add_all([_row("rejected"), _row("rejected"), _row(status)])
        await s.commit()
    for second in ("pending", "accepted", "partial"):
        async with realdb.sessionmaker("a")() as s:
            s.add(_row(second))
            with pytest.raises(IntegrityError):
                await s.commit()

    def _no_partner(_config):
        raise AssertionError("a filing in force must not reach the partner")

    await _make_paid_vendor(realdb, "a", name="Filed", amount="3000.00", year=2026)
    with patch("app.api.tax.get_tax_filing_adapter", _no_partner):
        async with realdb.client(key="a", role="ap_manager") as c:
            answer = await c.post(
                "/api/tax/1099/file", json={"year": 2026, "idempotency_key": "held"}
            )
    assert answer.status_code == 200, answer.text
    assert answer.json()["already_filed"] is True
    assert answer.json()["status"] == status
    assert answer.json()["attempt"] == 3
    assert [r.status for r in await _filings_for_key(realdb, "a", "held")].count("rejected") == 2


async def test_1099_report_reads_nothing_from_a_rejected_or_other_year_filing(realdb):
    """Only a filing in force for the year is read: a batch the partner
    rejected whole filed nothing, and another year's filing is another year's."""
    from app.models.tax_filing import Tax1099Filing

    vendor_id = await _make_paid_vendor(realdb, "a", name="Late", amount="3000.00", year=2026)
    other_id = uuid.uuid4()
    forms = [
        {"vendor_id": str(other_id), "form_type": "1099-NEC", "accepted": True, "reason_code": None}
    ]
    async with realdb.sessionmaker("a")() as s:
        for year, status, key in ((2026, "rejected", "rejected-26"), (2025, "accepted", "y25")):
            s.add(
                Tax1099Filing(
                    organization_id=realdb.info("a").org_id,
                    tax_year=year,
                    provider="mock",
                    idempotency_key=key,
                    status=status,
                    result={"forms": forms, "box_breakdown": []},
                )
            )
        await s.commit()

    async with realdb.client(key="a", role="ap_manager") as c:
        report = (await c.get("/api/tax/1099-report", params={"year": 2026})).json()

    assert report["filing_in_force"] is False
    assert report["vendor_count_changed_since_filing"] == 0
    assert _report_row(report, vendor_id)["forms_owed_after_filing"] == []

    # The same stored forms on an accepted 2026 filing: the batch for that
    # form went out without this vendor, so its form is owed.
    async with realdb.sessionmaker("a")() as s:
        s.add(
            Tax1099Filing(
                organization_id=realdb.info("a").org_id,
                tax_year=2026,
                provider="mock",
                idempotency_key="accepted-26",
                status="accepted",
                result={"forms": forms, "box_breakdown": []},
            )
        )
        await s.commit()

    async with realdb.client(key="a", role="ap_manager") as c:
        report = (await c.get("/api/tax/1099-report", params={"year": 2026})).json()

    assert report["filing_in_force"] is True
    assert report["vendor_count_form_owed_after_filing"] == 1
    assert _report_row(report, vendor_id)["forms_owed_after_filing"] == ["1099-NEC"]


# ---------------------------------------------------------------------------
# GET /api/tax/vendors/{id}/usd-figures  (decisions §910)
# ---------------------------------------------------------------------------


async def test_the_usd_figure_list_is_exactly_what_the_1099_row_counts(realdb):
    """The payments listed without a figure are the ones the report counts as
    unconverted, by the same rule: not a dollar payment, not one with a dollar
    leg, not another year's, not one that has not completed. An invoice naming
    no currency is listed with none. Recording a figure keeps the payment on
    the list, with the figure, and takes it off both counts."""
    from sqlalchemy import select, update

    vendor_id = await _make_paid_vendor(
        realdb, "a", name="Contractor", amount="1500.00", year=2026, currency="USD"
    )
    for amount, currency, year in (
        ("3000.00", "CAD", 2026),
        ("400.00", "EUR", 2026),  # given a dollar leg below
        ("500.00", "GBP", 2025),
        ("600.00", "CHF", 2026),  # still processing, below
    ):
        await _add_paid_invoice(realdb, "a", vendor_id, amount=amount, currency=currency, year=year)
    await _add_paid_invoice(realdb, "a", vendor_id, amount="70.00", currency="SEK", year=2026)
    cad = await _only_payment_id(realdb, "a", vendor_id, currency="CAD")
    sek = await _only_payment_id(realdb, "a", vendor_id, currency="SEK")
    eur = await _only_payment_id(realdb, "a", vendor_id, currency="EUR")
    chf = await _only_payment_id(realdb, "a", vendor_id, currency="CHF")
    async with realdb.sessionmaker("a")() as s:
        await s.execute(
            update(Payment)
            .where(Payment.id == eur)
            .values(source_amount=Decimal("430.00"), source_currency="USD")
        )
        await s.execute(
            update(Payment).where(Payment.id == chf).values(status="processing", completed_at=None)
        )
        sek_invoice = (
            await s.execute(select(Payment.invoice_id).where(Payment.id == sek))
        ).scalar_one()
        await s.execute(update(Invoice).where(Invoice.id == sek_invoice).values(currency=None))
        await s.commit()

    async def _read(c):
        listed = await c.get(f"/api/tax/vendors/{vendor_id}/usd-figures", params={"year": 2026})
        report = await c.get("/api/tax/1099-report", params={"year": 2026})
        assert listed.status_code == 200, listed.text
        row = next(r for r in report.json()["rows"] if r["vendor_id"] == str(vendor_id))
        return listed.json(), row["unconverted_payment_count"]

    async with realdb.client(key="a", role="ap_manager") as c:
        before, counted_before = await _read(c)
        recorded = await c.put(f"/api/payments/{cad}/usd-reported-amount", json=_FIGURE)
        after, counted_after = await _read(c)
    assert recorded.status_code == 200, recorded.text

    assert {p["payment_id"] for p in before["payments"]} == {str(cad), str(sek)}
    assert before["missing_count"] == counted_before == 2
    assert before["other_entity_missing_count"] == 0
    by_id = {p["payment_id"]: p for p in before["payments"]}
    assert by_id[str(cad)] == {
        "payment_id": str(cad),
        "invoice_id": by_id[str(cad)]["invoice_id"],
        "invoice_number": "INV-CAD",
        "amount": "3000.00",
        "currency": "CAD",
        "completed_at": by_id[str(cad)]["completed_at"],
        "reference": None,
        "usd_reported_amount": None,
        "usd_reported_rate_source": None,
        "usd_reported_as_of": None,
        "usd_on_1099": None,
        "usd_paid_by_card": None,
    }
    assert by_id[str(cad)]["completed_at"].startswith("2026-07-01")
    assert by_id[str(sek)]["currency"] is None

    assert after["missing_count"] == counted_after == 1
    now = {p["payment_id"]: p for p in after["payments"]}
    assert now.keys() == by_id.keys()
    assert now[str(cad)]["usd_reported_amount"] == "2190.00"
    assert now[str(cad)]["usd_reported_rate_source"] == "Bank of Canada daily rate"
    assert now[str(cad)]["usd_reported_as_of"] == "2026-07-01"


@pytest.mark.parametrize(
    ("method", "breakdown", "on_1099", "by_card"),
    [
        ("wire", None, "2190.00", "0.00"),
        (None, None, "2190.00", "0.00"),
        ("virtual_card", None, "0.00", "2190.00"),
        ("card", None, "0.00", "2190.00"),
        # A third by card: 730.00 of the recorded dollars.
        (
            None,
            [{"method": "check", "amount": "2000.00"}, {"method": "card", "amount": "1000.00"}],
            "1460.00",
            "730.00",
        ),
    ],
)
async def test_a_listed_figure_says_where_it_counts_exactly_as_the_report_does(
    realdb, method, breakdown, on_1099, by_card
):
    """A card payment's figure is on no 1099, and a split one's only in part:
    the list and the report's `ytd_paid` / `card_paid` are one rule."""
    from sqlalchemy import update

    vendor_id = await _make_paid_vendor(
        realdb, "a", name="Contractor", amount="3000.00", year=2026, currency="CAD"
    )
    payment = await _only_payment_id(realdb, "a", vendor_id, currency="CAD")
    async with realdb.sessionmaker("a")() as s:
        await s.execute(
            update(Payment)
            .where(Payment.id == payment)
            .values(method=method, rail_breakdown=breakdown)
        )
        await s.commit()
    async with realdb.client(key="a", role="ap_manager") as c:
        put = await c.put(f"/api/payments/{payment}/usd-reported-amount", json=_FIGURE)
        assert put.status_code == 200, put.text
        listed = await c.get(f"/api/tax/vendors/{vendor_id}/usd-figures", params={"year": 2026})
        report = await c.get("/api/tax/1099-report", params={"year": 2026})
    (entry,) = listed.json()["payments"]
    assert (entry["usd_on_1099"], entry["usd_paid_by_card"]) == (on_1099, by_card)
    row = next(r for r in report.json()["rows"] if r["vendor_id"] == str(vendor_id))
    assert Decimal(row["ytd_paid"]) == Decimal(on_1099)
    assert Decimal(row["card_paid"]) == Decimal(by_card)


@pytest.mark.parametrize("status", ["accepted", "partial", "pending", "rejected"])
async def test_the_report_says_a_year_is_filed_exactly_when_a_correction_is_refused(realdb, status):
    """`/tax` offers a correction on the report's `filing_in_force`; the `PUT`
    decides by its own read of the filings. They must agree."""
    from app.models.tax_filing import Tax1099Filing

    vendor_id = await _make_paid_vendor(
        realdb, "a", name="Contractor", amount="3000.00", year=2026, currency="CAD"
    )
    payment = await _only_payment_id(realdb, "a", vendor_id, currency="CAD")
    url = f"/api/payments/{payment}/usd-reported-amount"
    async with realdb.client(key="a", role="admin") as c:
        assert (await c.put(url, json=_FIGURE)).status_code == 200
        async with realdb.sessionmaker("a")() as s:
            s.add(
                Tax1099Filing(
                    organization_id=realdb.info("a").org_id,
                    tax_year=2026,
                    provider="mock",
                    idempotency_key=f"rule-{status}",
                    status=status,
                )
            )
            await s.commit()
        report = await c.get("/api/tax/1099-report", params={"year": 2026})
        changed = await c.put(url, json={**_FIGURE, "usd_amount": "2191.00"})
    in_force = report.json()["filing_in_force"]
    assert in_force is (status != "rejected")
    if in_force:
        assert changed.status_code == 409, changed.text
        assert changed.json()["detail"]["code"] == "payment_usd_figure_year_filed"
    else:
        assert changed.status_code == 200, changed.text


async def test_the_usd_figure_list_is_for_the_tax_roles_and_this_tenant(realdb):
    vendor_id = await _make_paid_vendor(
        realdb, "a", name="Contractor", amount="3000.00", year=2026, currency="CAD"
    )
    url = f"/api/tax/vendors/{vendor_id}/usd-figures"
    async with realdb.client(key="a", role="cfo") as c:
        assert (await c.get(url, params={"year": 2026})).json()["missing_count"] == 1
        assert (await c.get(url)).status_code == 422
        missing = await c.get(f"/api/tax/vendors/{uuid.uuid4()}/usd-figures", params={"year": 2026})
        assert missing.status_code == 404
    async with realdb.client(key="a", role="ap_clerk") as c:
        assert (await c.get(url, params={"year": 2026})).status_code == 403
    async with realdb.client(key="b", role="admin") as c:
        assert (await c.get(url, params={"year": 2026})).status_code == 404


@pytest.mark.plan("scale")
async def test_the_usd_figure_list_keeps_to_the_selected_entity_and_says_what_it_left_out(realdb):
    """The PUT refuses another entity's payment, so the list does not offer it;
    the 1099 row counts every entity's, so the difference is stated."""
    from sqlalchemy import update

    vendor_id = await _make_paid_vendor(
        realdb, "a", name="Contractor", amount="1500.00", year=2026, currency="USD"
    )
    await _add_paid_invoice(realdb, "a", vendor_id, amount="3000.00", currency="CAD", year=2026)
    await _add_paid_invoice(realdb, "a", vendor_id, amount="400.00", currency="EUR", year=2026)
    cad = await _only_payment_id(realdb, "a", vendor_id, currency="CAD")
    eur = await _only_payment_id(realdb, "a", vendor_id, currency="EUR")
    url = f"/api/tax/vendors/{vendor_id}/usd-figures"
    async with realdb.client(key="a", role="admin") as c:
        made = await c.post("/api/entities", json={"name": "Other", "slug": "other"})
        assert made.status_code == 201, made.text
        other = made.json()["id"]
        entities = (await c.get("/api/entities")).json()
        default = next(e["id"] for e in entities if e["is_default"])
        async with realdb.sessionmaker("a")() as s:
            await s.execute(
                update(Payment).where(Payment.id == cad).values(entity_id=uuid.UUID(default))
            )
            await s.execute(
                update(Payment).where(Payment.id == eur).values(entity_id=uuid.UUID(other))
            )
            await s.commit()
        scoped = await c.get(url, params={"year": 2026}, headers={"X-Entity-ID": other})
        everything = await c.get(url, params={"year": 2026})
        # The default entity's payment gets a figure: still another entity's.
        put = await c.put(f"/api/payments/{cad}/usd-reported-amount", json=_FIGURE)
        assert put.status_code == 200, put.text
        recorded = await c.get(url, params={"year": 2026}, headers={"X-Entity-ID": other})
    assert scoped.json()["other_entity_recorded_count"] == 0
    assert recorded.json()["other_entity_missing_count"] == 0
    assert recorded.json()["other_entity_recorded_count"] == 1
    assert scoped.status_code == 200, scoped.text
    assert [p["payment_id"] for p in scoped.json()["payments"]] == [str(eur)]
    assert scoped.json()["missing_count"] == 1
    assert scoped.json()["other_entity_missing_count"] == 1
    assert everything.json()["missing_count"] == 2
    assert everything.json()["other_entity_missing_count"] == 0


async def test_1099_report_excludes_other_year_payments(realdb):
    await _make_paid_vendor(realdb, "a", name="LastYear", amount="9000.00", year=2025)

    async with realdb.client(key="a", role="ap_manager") as c:
        resp = await c.get("/api/tax/1099-report", params={"year": 2026})

    assert resp.status_code == 200
    body = resp.json()
    row = next(r for r in body["rows"] if r["vendor_name"] == "LastYear")
    # Vendor is still listed (every vendor shows), but with $0 in 2026.
    assert row["ytd_paid"] == "0"
    assert row["over_threshold"] is False
    assert body["total_reportable_usd"] == "0"


async def test_1099_report_cfo_can_read(realdb):
    await _make_paid_vendor(realdb, "a", name="Contractor", amount="700.00", year=2026)
    async with realdb.client(key="a", role="cfo") as c:
        resp = await c.get("/api/tax/1099-report", params={"year": 2026})
    assert resp.status_code == 200


async def test_1099_report_ap_clerk_forbidden(realdb):
    async with realdb.client(key="a", role="ap_clerk") as c:
        resp = await c.get("/api/tax/1099-report", params={"year": 2026})
    assert resp.status_code == 403


async def test_1099_report_requires_auth(realdb):
    async with realdb.client(key="a", role=None) as c:
        resp = await c.get("/api/tax/1099-report", params={"year": 2026})
    assert resp.status_code == 401


async def test_1099_report_year_required(realdb):
    async with realdb.client(key="a", role="ap_manager") as c:
        resp = await c.get("/api/tax/1099-report")
    assert resp.status_code == 422


async def test_1099_report_year_out_of_range(realdb):
    async with realdb.client(key="a", role="ap_manager") as c:
        too_low = await c.get("/api/tax/1099-report", params={"year": 1999})
        too_high = await c.get("/api/tax/1099-report", params={"year": 2101})
    assert too_low.status_code == 422
    assert too_high.status_code == 422


async def test_1099_report_isolated_per_tenant(realdb):
    await _make_paid_vendor(realdb, "a", name="TenantAVendor", amount="5000.00", year=2026)

    async with realdb.client(key="b", role="ap_manager") as c:
        resp = await c.get("/api/tax/1099-report", params={"year": 2026})

    assert resp.status_code == 200
    body = resp.json()
    names = {r["vendor_name"] for r in body["rows"]}
    assert "TenantAVendor" not in names
    assert body["vendor_count_total"] == 0


# ---------------------------------------------------------------------------
# PATCH /api/tax/vendors/{id}/w9
# ---------------------------------------------------------------------------


async def test_patch_w9_fields_updates_vendor(realdb):
    vendor_id = await _make_vendor(realdb, "a")

    async with realdb.client(key="a", role="ap_manager") as c:
        resp = await c.patch(
            f"/api/tax/vendors/{vendor_id}/w9",
            json={
                "tax_classification": "llc_s_corp",
                "is_1099_eligible": True,
                "w9_received_date": "2026-02-01",
                "tax_id": "98-7654321",
            },
        )

    assert resp.status_code == 200
    body = resp.json()
    assert body["vendor_id"] == str(vendor_id)
    assert body["tax_classification"] == "llc_s_corp"
    assert body["is_1099_eligible"] is True
    assert body["w9_received_date"] == "2026-02-01"
    # Masked in the response, stored whole (checked below).
    assert body["tax_id"] == "***4321"
    # No file uploaded → W-9 not on file even though the date was set manually.
    assert body["w9_on_file"] is False

    # Persisted to the DB.
    mk = realdb.sessionmaker("a")
    async with mk() as s:
        v = await s.get(Vendor, vendor_id)
        assert v.tax_classification == "llc_s_corp"
        assert v.is_1099_eligible is True
        assert v.tax_id == "98-7654321"


async def test_patch_w9_response_does_not_report_a_w8_as_w9_on_file(realdb):
    """`w9_file_key` is shared with the portal's W-8 upload (no separate
    vendor column) — only a key whose form-type segment is actually `w9`
    counts as "on file" here."""
    info = realdb.info("a")
    vendor_id = await _make_vendor(realdb, "a")
    mk = realdb.sessionmaker("a")
    async with mk() as s:
        v = await s.get(Vendor, vendor_id)
        v.w9_file_key = f"{info.org_id}/tax-forms/{vendor_id}/w8/form.pdf"
        await s.commit()

    async with realdb.client(key="a", role="ap_manager") as c:
        resp = await c.patch(f"/api/tax/vendors/{vendor_id}/w9", json={"is_1099_eligible": True})
    assert resp.status_code == 200, resp.text
    assert resp.json()["w9_on_file"] is False


async def test_patch_w9_partial_update_leaves_other_fields(realdb):
    vendor_id = await _make_vendor(
        realdb, "a", tax_classification="individual", is_1099_eligible=True
    )

    async with realdb.client(key="a", role="ap_manager") as c:
        resp = await c.patch(
            f"/api/tax/vendors/{vendor_id}/w9",
            json={"tax_id": "11-1111111"},
        )

    assert resp.status_code == 200
    body = resp.json()
    assert body["tax_id"] == "***1111"
    # Untouched fields survive the partial PATCH (exclude_unset).
    assert body["tax_classification"] == "individual"
    assert body["is_1099_eligible"] is True


async def test_tax_responses_never_carry_the_full_tin(realdb):
    """The 1099 report, the dashboard and the W-9 / TIN-verify responses return
    the TIN masked (`***<last4>`), as `VendorResponse` does. They used to return
    it whole — often an SSN — to every reader, the CFO included, and the
    TIN-verify response despite promising the redacted last-4 only. A masked
    value echoed back by the edit form must not overwrite the stored TIN, and
    must not count as a replacement TIN to validate."""
    await _make_paid_vendor(realdb, "a", name="Contractor", amount="2500.00", year=2026)
    mk = realdb.sessionmaker("a")
    async with realdb.client(key="a", role="cfo") as c:
        report = (await c.get("/api/tax/1099-report", params={"year": 2026})).json()
        dash = (await c.get("/api/tax/1099-dashboard", params={"year": 2026})).json()
    for body in (report, dash):
        row = next(r for r in body["rows"] if r["vendor_name"] == "Contractor")
        assert row["tax_id"] == "***6789"
        assert "12-3456789" not in str(body)
    vendor_id = uuid.UUID(row["vendor_id"])

    async with realdb.client(key="a", role="ap_manager") as c:
        patched = await c.patch(
            f"/api/tax/vendors/{vendor_id}/w9",
            json={"tax_id": "***6789", "tax_classification": "llc_c_corp"},
        )
        verified = await c.post(
            f"/api/tax/vendors/{vendor_id}/tin-verify", json={"tax_id": "***6789"}
        )
    assert patched.status_code == 200, patched.text
    assert patched.json()["tax_id"] == "***6789"
    assert verified.status_code == 200, verified.text
    assert verified.json()["tax_id"] == "***6789"
    assert "12-3456789" not in verified.text
    async with mk() as s:
        v = await s.get(Vendor, vendor_id)
        assert v.tax_id == "12-3456789"
        assert v.tax_classification == "llc_c_corp"


async def test_an_edited_mask_is_refused_not_dropped(realdb):
    """A mask edited in place (`***0000` against a TIN ending 6789) names no
    TIN. Dropping it like an exact echo reported the save as done and left the
    old TIN on file; it is a 422, and nothing on the row moves."""
    vendor_id = await _make_vendor(realdb, "a", tax_id="12-3456789")
    async with realdb.client(key="a", role="ap_manager") as c:
        patched = await c.patch(
            f"/api/tax/vendors/{vendor_id}/w9",
            json={"tax_id": "***0000", "tax_classification": "llc_c_corp"},
        )
        verified = await c.post(
            f"/api/tax/vendors/{vendor_id}/tin-verify", json={"tax_id": "***0000"}
        )
    assert patched.status_code == 422, patched.text
    assert verified.status_code == 422, verified.text
    # Coded, so the page states it in the reader's language (decisions §655).
    assert patched.json()["detail"]["code"] == "tax_id_masked"
    assert verified.json()["detail"]["code"] == "tax_id_masked"
    mk = realdb.sessionmaker("a")
    async with mk() as s:
        v = await s.get(Vendor, vendor_id)
        assert v.tax_id == "12-3456789"
        assert v.tax_classification != "llc_c_corp"


async def test_patch_w9_unknown_vendor_404(realdb):
    async with realdb.client(key="a", role="ap_manager") as c:
        resp = await c.patch(
            f"/api/tax/vendors/{uuid.uuid4()}/w9",
            json={"tax_id": "11-1111111"},
        )
    assert resp.status_code == 404


async def test_patch_w9_rejects_overlong_tax_id(realdb):
    vendor_id = await _make_vendor(realdb, "a")
    async with realdb.client(key="a", role="ap_manager") as c:
        resp = await c.patch(
            f"/api/tax/vendors/{vendor_id}/w9",
            json={"tax_id": "x" * 51},
        )
    assert resp.status_code == 422


async def test_patch_w9_ap_clerk_forbidden(realdb):
    vendor_id = await _make_vendor(realdb, "a")
    async with realdb.client(key="a", role="ap_clerk") as c:
        resp = await c.patch(
            f"/api/tax/vendors/{vendor_id}/w9",
            json={"tax_id": "11-1111111"},
        )
    assert resp.status_code == 403


async def test_patch_w9_cfo_forbidden(realdb):
    # CFO may read the report but not mutate W-9 data (upload is a data-ingest
    # action, not a finance review one).
    vendor_id = await _make_vendor(realdb, "a")
    async with realdb.client(key="a", role="cfo") as c:
        resp = await c.patch(
            f"/api/tax/vendors/{vendor_id}/w9",
            json={"tax_id": "11-1111111"},
        )
    assert resp.status_code == 403


async def test_patch_w9_cross_tenant_404(realdb):
    """A vendor created under tenant A must be invisible to tenant B."""
    vendor_id = await _make_vendor(realdb, "a")

    async with realdb.client(key="b", role="ap_manager") as c:
        resp = await c.patch(
            f"/api/tax/vendors/{vendor_id}/w9",
            json={"tax_id": "11-1111111"},
        )
    assert resp.status_code == 404

    # And A's vendor is untouched.
    mk = realdb.sessionmaker("a")
    async with mk() as s:
        v = await s.get(Vendor, vendor_id)
        assert v.tax_id is None


# ---------------------------------------------------------------------------
# POST /api/tax/vendors/{id}/w9  (file upload — S3 client mocked)
# ---------------------------------------------------------------------------


def _mock_s3(monkeypatch):
    from unittest.mock import MagicMock

    from app.services import storage as storage_mod

    captured: dict = {}

    def fake_client_factory():
        client = MagicMock()
        client.put_object = MagicMock(
            side_effect=lambda **kwargs: captured.update(
                Key=kwargs["Key"], Body=kwargs["Body"], ContentType=kwargs["ContentType"]
            )
        )
        return client

    # Patched on `services.storage`, not on `api.tax`: boto3 is now touched in
    # exactly one place (`storage._put_object`, which offloads it with
    # `asyncio.to_thread` so it never blocks the event loop), and the W-9 route
    # reaches it through `storage.upload_vendor_w9`. Patching the route module
    # would silently stop intercepting anything.
    monkeypatch.setattr(storage_mod, "_get_client", fake_client_factory)
    monkeypatch.setattr(storage_mod, "_ensure_bucket", lambda c: None)
    return captured


async def test_upload_w9_happy_path(realdb, monkeypatch):
    captured = _mock_s3(monkeypatch)
    vendor_id = await _make_vendor(realdb, "a")

    files = {"file": ("w9.pdf", b"%PDF-1.4 signed", "application/pdf")}
    data = {"tax_classification": "individual", "is_1099_eligible": "true"}

    async with realdb.client(key="a", role="ap_manager") as c:
        resp = await c.post(f"/api/tax/vendors/{vendor_id}/w9", files=files, data=data)

    assert resp.status_code == 200
    body = resp.json()
    assert body["w9_on_file"] is True
    assert body["is_1099_eligible"] is True
    assert body["tax_classification"] == "individual"
    assert body["w9_received_date"] == utc_today().isoformat()

    # The S3 key is org-prefixed and vendor-scoped.
    org_id = realdb.info("a").org_id
    assert captured["Key"].startswith(f"{org_id}/w9/{vendor_id}/")
    assert captured["ContentType"] == "application/pdf"

    # Persisted.
    mk = realdb.sessionmaker("a")
    async with mk() as s:
        v = await s.get(Vendor, vendor_id)
        assert v.w9_file_key is not None
        assert v.w9_received_date == utc_today()


async def test_upload_w9_rejects_disallowed_content_type(realdb, monkeypatch):
    # S3 must never be touched if the content type is rejected first. Guarded at
    # the storage chokepoint (see `_mock_s3`) so this still fails loudly.
    from app.services import storage as storage_mod

    monkeypatch.setattr(
        storage_mod, "_get_client", lambda: (_ for _ in ()).throw(AssertionError("S3 called"))
    )
    vendor_id = await _make_vendor(realdb, "a")

    files = {"file": ("w9.exe", b"MZ", "application/octet-stream")}
    async with realdb.client(key="a", role="ap_manager") as c:
        resp = await c.post(f"/api/tax/vendors/{vendor_id}/w9", files=files)

    assert resp.status_code == 400
    assert "not allowed" in resp.json()["detail"]


async def test_upload_w9_unknown_vendor_404(realdb, monkeypatch):
    _mock_s3(monkeypatch)
    files = {"file": ("w9.pdf", b"%PDF-1.4", "application/pdf")}
    async with realdb.client(key="a", role="ap_manager") as c:
        resp = await c.post(f"/api/tax/vendors/{uuid.uuid4()}/w9", files=files)
    assert resp.status_code == 404


async def test_upload_w9_ap_clerk_forbidden(realdb):
    vendor_id = await _make_vendor(realdb, "a")
    files = {"file": ("w9.pdf", b"%PDF-1.4", "application/pdf")}
    async with realdb.client(key="a", role="ap_clerk") as c:
        resp = await c.post(f"/api/tax/vendors/{vendor_id}/w9", files=files)
    assert resp.status_code == 403


async def test_upload_w9_cross_tenant_404(realdb, monkeypatch):
    _mock_s3(monkeypatch)
    vendor_id = await _make_vendor(realdb, "a")
    files = {"file": ("w9.pdf", b"%PDF-1.4", "application/pdf")}
    async with realdb.client(key="b", role="ap_manager") as c:
        resp = await c.post(f"/api/tax/vendors/{vendor_id}/w9", files=files)
    assert resp.status_code == 404


async def test_a_1099_with_no_recipient_tin_is_not_filed_or_rendered(realdb):
    """An eligible vendor over the threshold with no TIN on file was e-filed
    with `recipient_tin=""`, a form the IRS cannot match to anyone, and its PDF
    printed an empty TIN box. Both are now the coded 409
    `tax_1099_vendor_missing_tin`, by count, and the batch claims no slot."""
    from sqlalchemy import select

    from app.models.tax_filing import Tax1099Filing

    vendor_id = await _make_paid_vendor(
        realdb, "a", name="NoTin", amount="2500.00", year=2026, currency="USD"
    )
    async with realdb.sessionmaker("a")() as s:
        (await s.get(Vendor, vendor_id)).tax_id = None
        await s.commit()

    async with realdb.client(key="a", role="ap_manager") as c:
        filed = await c.post("/api/tax/1099/file", json={"year": 2026, "idempotency_key": "no-tin"})
        pdf = await c.get(f"/api/tax/vendors/{vendor_id}/1099", params={"year": 2026})

    assert filed.status_code == 409, filed.text
    assert filed.json()["detail"]["code"] == "tax_1099_vendor_missing_tin"
    assert filed.json()["detail"]["params"] == {"vendor_count": 1}
    assert pdf.status_code == 409, pdf.text
    assert pdf.json()["detail"]["code"] == "tax_1099_vendor_missing_tin"
    async with realdb.sessionmaker("a")() as s:
        claimed = (
            await s.execute(select(Tax1099Filing).where(Tax1099Filing.idempotency_key == "no-tin"))
        ).scalar_one_or_none()
    assert claimed is None


async def test_a_1099_whose_stored_tin_is_a_mask_is_not_filed(realdb):
    """A mask stored as the TIN before every writer refused one (CSV import,
    an approved portal change, an extracted supplier PDF) names no TIN: the
    e-file sent `recipient_tin="***6789"`. Refused at filing like a blank TIN."""
    vendor_id = await _make_paid_vendor(
        realdb, "a", name="MaskTin", amount="2500.00", year=2026, currency="USD"
    )
    async with realdb.sessionmaker("a")() as s:
        (await s.get(Vendor, vendor_id)).tax_id = "***6789"
        await s.commit()
    async with realdb.client(key="a", role="ap_manager") as c:
        filed = await c.post("/api/tax/1099/file", json={"year": 2026, "idempotency_key": "mask"})
        pdf = await c.get(f"/api/tax/vendors/{vendor_id}/1099", params={"year": 2026})
    assert filed.status_code == 409, filed.text
    assert filed.json()["detail"]["code"] == "tax_1099_vendor_missing_tin"
    assert pdf.status_code == 409, pdf.text
    assert pdf.json()["detail"]["code"] == "tax_1099_vendor_missing_tin"

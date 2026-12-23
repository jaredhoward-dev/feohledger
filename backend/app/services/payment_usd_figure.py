"""Record the US-dollar figure of a completed payment that carries none.

A 1099 counts only a payment with a dollar figure on record (decisions §655):
the rate-locked dollar leg from international prepare, or the payment's own
amount when its invoice is in dollars. A payment made in another currency with
no dollar leg has neither, is left out of the vendor's box amount, and blocks
the year's e-file. This module is the one writer of the figure a person
records for such a payment (decisions §901): the amount in dollars, where the
rate came from and the date the rate is of. Nothing here fetches or applies a
rate (§35): the person states the figure, and the trail says who and when.

``usd_figure_refusal`` is the gate, pure so it can be read without a database;
``record_usd_figure`` applies a figure to a payment the caller has locked.
"""

import uuid
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.refusals import ActionRefusal
from app.models.invoice import Invoice
from app.models.payment import Payment
from app.models.tax_filing import Tax1099Filing
from app.services.audit_dispatch import dispatch_audit
from app.services.currency_conversion import RECORDED_FIGURE_CURRENCY, _row_currency
from app.utils.currency_code import iso_currency_or_none

USD_FIGURE_NOT_COMPLETED = "payment_usd_figure_not_completed"
USD_FIGURE_ESTABLISHED = "payment_usd_figure_established"
USD_FIGURE_AS_OF_FUTURE = "payment_usd_figure_as_of_future"
USD_FIGURE_AS_OF_OUT_OF_RANGE = "payment_usd_figure_as_of_out_of_range"
USD_FIGURE_YEAR_FILED = "payment_usd_figure_year_filed"
USD_FIGURE_FILING_IN_PROGRESS = "payment_usd_figure_filing_in_progress"

#: How far before the payment's completion a rate may be dated: the last rate
#: published before a weekend or a run of public holidays.
RATE_DATE_GRACE_BEFORE_COMPLETION = timedelta(days=7)

ACTION_RECORDED = "payment.usd_figure_recorded"
ACTION_CORRECTED = "payment.usd_figure_corrected"

#: A filing in any other status stands, or may yet stand, on the figures as
#: they were: ``accepted`` and ``partial`` were taken by the filing partner,
#: and ``pending`` is a submission in flight. Only a batch the partner
#: rejected whole filed nothing.
_FILING_STATUS_THAT_FILED_NOTHING = "rejected"


@dataclass(frozen=True)
class UsdFigure:
    """What a person states: the figure, its rate's source and the rate's date."""

    amount: Decimal
    rate_source: str
    as_of: date


def _refusal(code: str, message: str, status: int = 409, **params: object) -> ActionRefusal:
    return ActionRefusal(
        code=code, message=message, http_status=status, params=params or None, coded=True
    )


def usd_figure_refusal(payment: Payment, invoice: Invoice | None) -> ActionRefusal | None:
    """Why this payment may not carry a recorded dollar figure, or ``None``.

    Only a payment that has completed (its ``completed_at`` is what places it in
    a tax year), and only one the resolver's first two rungs leave without a
    figure: a dollar leg locked at prepare, or an invoice in dollars, already
    states it exactly, and a recorded figure beside either would be a second
    answer the 1099 never reads.
    """
    if payment.status != "completed" or payment.completed_at is None:
        return _refusal(
            USD_FIGURE_NOT_COMPLETED,
            "A US-dollar figure can be recorded only for a completed payment.",
        )
    source_currency = iso_currency_or_none(payment.source_currency)
    if payment.source_amount is not None and source_currency == RECORDED_FIGURE_CURRENCY:
        return _refusal(
            USD_FIGURE_ESTABLISHED,
            "This payment already has a US-dollar figure: the amount debited when it was sent.",
            basis="source_amount",
        )
    if invoice is not None and _row_currency(invoice.currency) == RECORDED_FIGURE_CURRENCY:
        return _refusal(
            USD_FIGURE_ESTABLISHED,
            "This payment was made in US dollars, so its own amount is the figure.",
            basis="invoice_currency",
        )
    return None


def rate_date_window(payment: Payment) -> tuple[date, date]:
    """The dates a recorded figure's rate may be of, both ends included.

    A 1099 figure is worked out at the rate of the day of payment or at a
    yearly average for the payment's tax year, so the rate is of that year or
    of the days around the payment:

    * earliest: 1 January of the payment's tax year, or
      :data:`RATE_DATE_GRACE_BEFORE_COMPLETION` before its completion,
      whichever is earlier (a payment on 2 January at the last rate of
      December);
    * latest: 31 December of the year after the tax year (a yearly average is
      published, and may be dated, after the year ends).

    The caller also refuses a date that has not happened yet."""
    year = tax_year_of(payment)
    completed = payment.completed_at
    if completed.tzinfo is not None:
        completed = completed.astimezone(UTC)
    earliest = min(date(year, 1, 1), completed.date() - RATE_DATE_GRACE_BEFORE_COMPLETION)
    return earliest, date(year + 1, 12, 31)


def tax_year_lock_sql(organization_id: uuid.UUID, year: int, *, shared_try: bool = False):
    """The advisory lock that orders a 1099 filing against a recorded figure.

    One key per (workspace, tax year), transaction-scoped. Two holders:

    * ``POST /api/tax/1099/file`` takes it **exclusively, waiting**, before it
      builds the report it files from, and holds it until its transaction ends
      (so across its call to the filing partner, which that transaction already
      spans). Every figure committed before it is in the report; none can
      commit until the filing row has.
    * :func:`record_usd_figure` takes it **shared, without waiting**
      (``shared_try``): figures for different payments do not block each other,
      and while a filing holds it the writer is refused at once
      (:data:`USD_FIGURE_FILING_IN_PROGRESS`), never left waiting on the
      partner with a payment row locked.

    The writer holds a payment row lock when it asks and the filing locks no
    payment row, so the two cannot deadlock. Without this the writer's plain
    read of ``tax_1099_filings`` cannot see a filing's uncommitted claim, and a
    correction could commit between the report being built and the filing
    committing (decisions §901)."""
    key = func.hashtextextended(f"tax_1099_year:{organization_id}:{year}", 0)
    if shared_try:
        return select(func.pg_try_advisory_xact_lock_shared(key))
    return select(func.pg_advisory_xact_lock(key))


def tax_year_of(payment: Payment) -> int:
    """The tax year the 1099 aggregate puts the payment in: the UTC calendar
    year of ``completed_at`` (``tax_1099``'s own rule)."""
    completed = payment.completed_at
    if completed.tzinfo is not None:
        completed = completed.astimezone(UTC)
    return completed.year


async def _year_has_filing(db: AsyncSession, organization_id: uuid.UUID, year: int) -> bool:
    row = await db.execute(
        select(Tax1099Filing.id)
        .where(
            Tax1099Filing.organization_id == organization_id,
            Tax1099Filing.tax_year == year,
            Tax1099Filing.status != _FILING_STATUS_THAT_FILED_NOTHING,
        )
        .limit(1)
    )
    return row.first() is not None


def _same(payment: Payment, figure: UsdFigure) -> bool:
    return (
        payment.usd_reported_amount is not None
        and Decimal(payment.usd_reported_amount) == figure.amount
        and payment.usd_reported_rate_source == figure.rate_source
        and payment.usd_reported_as_of == figure.as_of
    )


async def record_usd_figure(
    db: AsyncSession,
    *,
    payment: Payment,
    invoice: Invoice | None,
    figure: UsdFigure,
    organization_id: uuid.UUID,
    actor_id: uuid.UUID,
    now: datetime | None = None,
) -> ActionRefusal | None:
    """Record ``figure`` on ``payment`` (locked ``FOR UPDATE`` by the caller),
    staging its audit row in the caller's transaction. Returns the refusal, or
    ``None`` once the row holds the figure.

    * **Repeat.** The same amount, source and date again changes nothing and
      writes no second audit row: the first row is the record.
    * **Correction.** A different figure replaces the recorded one, with the
      figure it replaced on the audit row. Refused once a 1099 filing exists for
      the payment's tax year (any filing the partner did not reject whole): the
      forms went out on the recorded figure, and a changed one belongs on a
      corrected return, which this product does not yet file.
    * **First figure after a filing.** Allowed, and the audit row says a
      filing existed. Usually no filed form counted the payment, since the
      batch is refused while an eligible vendor holds one without a figure. Not
      always: a payment recorded afterwards with a date inside the filed year,
      or a vendor made eligible afterwards, was not there to refuse on, so a
      first figure can carry a vendor over the threshold with no form filed.
      Nothing flags that vendor yet (``docs/followups.md``).
    * **A filing in flight.** Any write is refused while a filing for the
      payment's tax year is being submitted (:func:`tax_year_lock_sql`), so the
      filing check below reads a settled answer.
    """
    refusal = usd_figure_refusal(payment, invoice)
    if refusal is not None:
        return refusal
    now = now or datetime.now(UTC)
    # A rate cannot be of a day that has not happened. One day of grace covers
    # a workspace whose calendar is ahead of UTC.
    if figure.as_of > now.astimezone(UTC).date() + timedelta(days=1):
        return _refusal(
            USD_FIGURE_AS_OF_FUTURE,
            "The rate's date can't be in the future.",
            status=422,
        )
    earliest, latest = rate_date_window(payment)
    if not earliest <= figure.as_of <= latest:
        return _refusal(
            USD_FIGURE_AS_OF_OUT_OF_RANGE,
            f"The rate's date must be between {earliest.isoformat()} and "
            f"{latest.isoformat()} for this payment.",
            status=422,
            earliest=earliest.isoformat(),
            latest=latest.isoformat(),
        )
    if _same(payment, figure):
        return None

    year = tax_year_of(payment)
    # Before the filing check, and after the caller's payment row lock (the
    # order `tax_year_lock_sql` relies on).
    if not (await db.execute(tax_year_lock_sql(organization_id, year, shared_try=True))).scalar():
        return _refusal(
            USD_FIGURE_FILING_IN_PROGRESS,
            f"1099s for {year} are being filed right now. Try again once the filing has finished.",
            tax_year=year,
        )
    year_filed = await _year_has_filing(db, organization_id, year)
    correcting = payment.usd_reported_amount is not None
    if correcting and year_filed:
        return _refusal(
            USD_FIGURE_YEAR_FILED,
            f"1099s for {year} have been filed, so this payment's recorded "
            "US-dollar figure can no longer be changed.",
            tax_year=year,
        )

    details: dict = {
        # Money as exact decimal strings, never float. No vendor or bank data.
        "usd_amount": str(figure.amount),
        "rate_source": figure.rate_source,
        "rate_as_of": figure.as_of.isoformat(),
        "payment_amount": str(payment.amount),
        "payment_currency": _row_currency(invoice.currency) if invoice is not None else None,
        "tax_year": year,
        "tax_year_had_filing": year_filed,
    }
    if correcting:
        details["previous"] = {
            "usd_amount": str(payment.usd_reported_amount),
            "rate_source": payment.usd_reported_rate_source,
            "rate_as_of": payment.usd_reported_as_of.isoformat(),
            "recorded_at": payment.usd_reported_at.isoformat(),
        }
    await dispatch_audit(
        db,
        correlation_id=payment.correlation_id or uuid.uuid4(),
        organization_id=organization_id,
        actor_id=actor_id,
        action=ACTION_CORRECTED if correcting else ACTION_RECORDED,
        entity_type="payment",
        entity_id=payment.id,
        details=details,
    )
    payment.usd_reported_amount = figure.amount
    payment.usd_reported_rate_source = figure.rate_source
    payment.usd_reported_as_of = figure.as_of
    payment.usd_reported_at = now
    return None

"""Record the US-dollar figure of a completed payment that carries none.

A 1099 counts only a payment with a dollar figure on record (decisions §655):
the rate-locked dollar leg from international prepare, or the payment's own
amount when its invoice is in dollars. A payment made in another currency with
no dollar leg has neither, is left out of the vendor's box amount, and blocks
the year's e-file. This module is the one writer of the figure a person
records for such a payment (decisions §901): the amount in dollars, where the
rate came from and the date the rate is of. The person states the figure, and
the row and the trail say who and when.

The stated figure is compared with what the workspace's FX provider says the
payment came to on the rate's date (decisions §908). The comparison is advice:
a figure far from it is refused until the person says it is right, and what the
provider's rate gives is never recorded as the payment's figure (§35).

``usd_figure_refusal`` is the gate, pure so it can be read without a database;
``usd_figure_write_refusal`` adds the filed-year rule and is what a History
row's verdict and the writer both ask (decisions §912);
``dated_usd_rate`` asks the provider, and is called with no lock held and no
transaction open; ``record_usd_figure`` applies a figure to a payment the
caller has locked, judging it again on the locked row.
"""

import logging
import uuid
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.refusals import ActionRefusal
from app.models.invoice import Invoice
from app.models.organization import Organization
from app.models.payment import Payment
from app.models.tax_filing import Tax1099Filing
from app.services.audit_dispatch import dispatch_audit
from app.services.currency_conversion import RECORDED_FIGURE_CURRENCY, _row_currency
from app.services.fx_adapters import FXRate, get_fx_adapter
from app.services.provider_credentials import org_adapter_config
from app.utils.currency_code import iso_currency_or_none
from app.utils.minor_units import quantize_money

logger = logging.getLogger(__name__)

USD_FIGURE_NOT_COMPLETED = "payment_usd_figure_not_completed"
USD_FIGURE_ESTABLISHED = "payment_usd_figure_established"
USD_FIGURE_AS_OF_FUTURE = "payment_usd_figure_as_of_future"
USD_FIGURE_AS_OF_OUT_OF_RANGE = "payment_usd_figure_as_of_out_of_range"
USD_FIGURE_YEAR_FILED = "payment_usd_figure_year_filed"
USD_FIGURE_FILING_IN_PROGRESS = "payment_usd_figure_filing_in_progress"
USD_FIGURE_IMPLAUSIBLE = "payment_usd_figure_implausible"

#: How far from the provider's figure, as a share of it, a stated one may be
#: before the person is asked to confirm it, both ends included. A rate from
#: another source, or a yearly average, moves a figure by a few percent; a
#: slipped decimal, an amount left in its own currency or a rate applied upside
#: down moves it by more, unless the currency is worth nearly a dollar.
#: Reasoning and what it misses: decisions §908.
PLAUSIBLE_SHARE = Decimal("0.10")
#: A cent either way is always plausible: on a payment of a few cents, rounding
#: alone passes :data:`PLAUSIBLE_SHARE`.
_ONE_CENT = Decimal("0.01")

#: How far the provider's own date for a rate may be from the date asked for.
_RATE_DATE_SLACK = timedelta(days=1)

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


@dataclass(frozen=True)
class UsdComparison:
    """A stated figure beside what the provider's rate gives. Advice only."""

    expected: Decimal
    rate: FXRate
    plausible: bool


async def dated_usd_rate(org: Organization, currency: str | None, as_of: date) -> FXRate | None:
    """The workspace's FX provider's rate from ``currency`` to dollars on
    ``as_of``, or ``None`` when it states none for that day.

    Never raises: the check is advice, and a provider that is down, has no such
    currency or (the static ``mock``) speaks for no date must not stop a figure
    being recorded. Goes to the network, so the caller holds no lock and no
    open transaction across it."""
    if currency is None:
        return None
    try:
        adapter = get_fx_adapter(await org_adapter_config(org, "fx"))
        rate = await adapter.get_rate_on(currency, RECORDED_FIGURE_CURRENCY, as_of)
        offset = abs(rate.as_of.astimezone(UTC).date() - as_of)
    except Exception as exc:  # noqa: BLE001 — advice only; the audit row says it was not made
        # The type only: an HTTP error's text carries the request URL, and the
        # provider's key is in it.
        logger.warning("no dated FX rate to check a US-dollar figure: %s", type(exc).__name__)
        return None
    # A rate of another day, or one that rounds to nothing, says nothing here.
    if offset > _RATE_DATE_SLACK or not rate.rate.is_finite() or rate.rate <= 0:
        return None
    return rate


def compare_usd_figure(
    payment: Payment, invoice: Invoice | None, figure: UsdFigure, rate: FXRate | None
) -> UsdComparison | None:
    """``figure`` beside the payment's own amount at ``rate``, or ``None`` when
    there is no rate for the payment's currency."""
    currency = _row_currency(invoice.currency) if invoice is not None else None
    if rate is None or currency is None or rate.source != currency:
        return None
    expected = quantize_money(Decimal(payment.amount) * rate.rate, RECORDED_FIGURE_CURRENCY)
    allowed = max(expected * PLAUSIBLE_SHARE, _ONE_CENT)
    return UsdComparison(
        expected=expected, rate=rate, plausible=abs(figure.amount - expected) <= allowed
    )


def _comparison_details(comparison: UsdComparison | None) -> dict:
    """What the audit row says of the check: the provider's figure, or that no
    comparison was made. ``acknowledged_implausible`` is true only for a figure
    that was outside the band and recorded on the person's word."""
    if comparison is None:
        return {"compared": False, "acknowledged_implausible": False}
    return {
        "compared": True,
        "expected_amount": str(comparison.expected),
        "rate": format(comparison.rate.rate, "f"),
        "rate_as_of": _rate_day(comparison.rate),
        "rate_provider": comparison.rate.provider,
        "acknowledged_implausible": not comparison.plausible,
    }


def _rate_day(rate: FXRate) -> str:
    return rate.as_of.astimezone(UTC).date().isoformat()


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


async def years_with_filing(
    db: AsyncSession, organization_id: uuid.UUID, years: set[int]
) -> set[int]:
    """Which of ``years`` have a 1099 filing in force for the workspace (any
    the partner did not reject whole). One query for any number of years: the
    writer asks for one, the History list for every year on its page
    (decisions §912)."""
    if not years:
        return set()
    rows = await db.execute(
        select(Tax1099Filing.tax_year)
        .where(
            Tax1099Filing.organization_id == organization_id,
            Tax1099Filing.tax_year.in_(years),
            Tax1099Filing.status != _FILING_STATUS_THAT_FILED_NOTHING,
        )
        .distinct()
    )
    return {int(year) for (year,) in rows}


def usd_figure_write_refusal(
    payment: Payment, invoice: Invoice | None, *, filed_years: set[int]
) -> ActionRefusal | None:
    """Why no figure at all may be written on ``payment`` now, whatever it
    states, or ``None``: :func:`usd_figure_refusal`, then a correction in a
    tax year whose 1099s are filed (``filed_years``, from
    :func:`years_with_filing`).

    The one rule behind both the writer (:func:`record_usd_figure`, on the
    locked row) and the History row's verdict (``usd_figure_refusal`` on
    ``GET /api/payments``), so the page and the route cannot disagree
    (decisions §912). It reads no lock: a filing being submitted this moment
    (:data:`USD_FIGURE_FILING_IN_PROGRESS`) and everything about the figure
    itself (its rate's date, its plausibility) are the writer's alone to
    answer. One difference follows from the writer's order: the SAME figure
    sent again to a filed year is a no-op there, never this refusal.
    """
    refusal = usd_figure_refusal(payment, invoice)
    if refusal is not None:
        return refusal
    if payment.usd_reported_amount is not None:
        year = tax_year_of(payment)
        if year in filed_years:
            return _refusal(
                USD_FIGURE_YEAR_FILED,
                f"1099s for {year} have been filed, so this payment's recorded "
                "US-dollar figure can no longer be changed.",
                tax_year=year,
            )
    return None


def _same(payment: Payment, figure: UsdFigure) -> bool:
    return (
        payment.usd_reported_amount is not None
        and Decimal(payment.usd_reported_amount) == figure.amount
        and payment.usd_reported_rate_source == figure.rate_source
        and payment.usd_reported_as_of == figure.as_of
    )


def usd_figure_input_refusal(
    payment: Payment, invoice: Invoice | None, figure: UsdFigure, *, now: datetime
) -> ActionRefusal | None:
    """Why ``figure`` may not go on ``payment``, as far as the two say without
    the database: :func:`usd_figure_refusal`, then the rate's date. The route
    asks before it calls the FX provider, and :func:`record_usd_figure` again
    on the locked row."""
    refusal = usd_figure_refusal(payment, invoice)
    if refusal is not None:
        return refusal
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
    return None


async def record_usd_figure(
    db: AsyncSession,
    *,
    payment: Payment,
    invoice: Invoice | None,
    figure: UsdFigure,
    organization_id: uuid.UUID,
    actor_id: uuid.UUID,
    rate: FXRate | None,
    acknowledge_implausible: bool = False,
    now: datetime | None = None,
) -> ActionRefusal | None:
    """Record ``figure`` on ``payment`` (locked ``FOR UPDATE`` by the caller),
    staging its audit row in the caller's transaction. Returns the refusal, or
    ``None`` once the row holds the figure.

    ``rate`` is :func:`dated_usd_rate`'s answer, fetched before the lock was
    taken; what the payment comes to at it is worked out here, on the locked row.

    * **Repeat.** The same amount, source and date again changes nothing and
      writes no second audit row: the first row is the record.
    * **Implausible.** A figure outside :data:`PLAUSIBLE_SHARE` of what ``rate``
      gives is refused unless ``acknowledge_implausible``; the audit row then
      says so, with the provider's figure. With no rate it is recorded, and the
      audit row says no comparison was made (decisions §908).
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
      The 1099 report marks that vendor (``tax_1099_filed_state``, decisions §905).
    * **A filing in flight.** Any write is refused while a filing for the
      payment's tax year is being submitted (:func:`tax_year_lock_sql`), so the
      filing check below reads a settled answer.
    """
    now = now or datetime.now(UTC)
    refusal = usd_figure_input_refusal(payment, invoice, figure, now=now)
    if refusal is not None:
        return refusal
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
    year_filed = year in await years_with_filing(db, organization_id, {year})
    correcting = payment.usd_reported_amount is not None
    # The rule the History row's verdict reads, here on the locked row.
    refusal = usd_figure_write_refusal(
        payment, invoice, filed_years={year} if year_filed else set()
    )
    if refusal is not None:
        return refusal

    # Last: nothing is gained by confirming a figure another rule refuses.
    comparison = compare_usd_figure(payment, invoice, figure, rate)
    if comparison is not None and not comparison.plausible and not acknowledge_implausible:
        return _refusal(
            USD_FIGURE_IMPLAUSIBLE,
            f"At the exchange rate for {_rate_day(comparison.rate)} this payment comes to "
            f"about ${comparison.expected}. Check the figure, or confirm that it is right.",
            expected_amount=str(comparison.expected),
            rate=format(comparison.rate.rate, "f"),
            rate_as_of=_rate_day(comparison.rate),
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
        "plausibility": _comparison_details(comparison),
    }
    if correcting:
        details["previous"] = {
            "usd_amount": str(payment.usd_reported_amount),
            "rate_source": payment.usd_reported_rate_source,
            "rate_as_of": payment.usd_reported_as_of.isoformat(),
            "recorded_at": payment.usd_reported_at.isoformat(),
            "recorded_by_user_id": (
                str(payment.usd_reported_by_user_id) if payment.usd_reported_by_user_id else None
            ),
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
    payment.usd_reported_by_user_id = actor_id
    return None

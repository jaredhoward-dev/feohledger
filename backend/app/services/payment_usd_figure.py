"""Record the US-dollar figure of a completed payment that carries none.

A 1099 counts only a payment with a dollar figure on record (decisions §655):
the rate-locked dollar leg from international prepare, or the payment's own
amount when its invoice is in dollars. A payment made in another currency with
no dollar leg has neither, is left out of the vendor's box amount, and blocks
the year's e-file. This module is the one writer of the figure a person
records for such a payment (decisions §900): the amount in dollars, where the
rate came from and the date the rate is of. Nothing here fetches or applies a
rate (§35): the person states the figure, and the trail says who and when.

``usd_figure_refusal`` is the gate, pure so it can be read without a database;
``record_usd_figure`` applies a figure to a payment the caller has locked.
"""

import uuid
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.refusals import ActionRefusal
from app.models.invoice import Invoice
from app.models.payment import Payment
from app.models.tax_filing import Tax1099Filing
from app.services.audit_dispatch import dispatch_audit
from app.services.currency_conversion import RECORDED_FIGURE_CURRENCY, _row_currency

USD_FIGURE_NOT_COMPLETED = "payment_usd_figure_not_completed"
USD_FIGURE_ESTABLISHED = "payment_usd_figure_established"
USD_FIGURE_AS_OF_FUTURE = "payment_usd_figure_as_of_future"
USD_FIGURE_YEAR_FILED = "payment_usd_figure_year_filed"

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
    source_currency = (payment.source_currency or "").strip().upper()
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
    * **First figure after a filing.** Allowed. No filed form counted the
      payment (the batch is refused while an eligible vendor holds one without
      a figure), so nothing filed is contradicted; the audit row says a filing
      existed.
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
    if _same(payment, figure):
        return None

    year = tax_year_of(payment)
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

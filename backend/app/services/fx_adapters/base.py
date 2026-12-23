"""FX adapter interface."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime
from decimal import ROUND_HALF_UP, Decimal
from typing import Protocol

#: Decimal places every FX-rate column holds (`Numeric(18, 8)`: `Payment.fx_rate`,
#: `Invoice.reporting_fx_rate`, the expense rate columns).
RATE_SCALE = 8
_RATE_STEP = Decimal(1).scaleb(-RATE_SCALE)


def quantize_rate(value: Decimal) -> Decimal:
    """Round a produced rate half-up to the columns' 8 dp. Pure.

    Every adapter rounds the rate it returns through this, and so does every
    site that stores one, so the precision is the column's and is stated once.
    Rounding a cross rate to 6 dp lost a weak currency's rate outright: IDR→USD
    at 16,000 IDR per USD is 0.0000625, which 6 dp turned into 0.000062 (a 0.8%
    error on every converted amount) while the column could hold it exactly.
    """
    return Decimal(value).quantize(_RATE_STEP, rounding=ROUND_HALF_UP)


@dataclass(frozen=True)
class FXRate:
    """A mid-market FX rate at a point in time.

    `rate` is the multiplier you apply to one unit of `source` to get
    units of `target`. e.g. EUR → USD rate 1.08 means 1 EUR = 1.08 USD.

    `as_of` is the timestamp the rate was observed (provider-supplied
    when available; UTC now() otherwise). We persist this on the
    Payment row so an audit can replay the price the customer saw.
    """

    source: str
    target: str
    rate: Decimal
    as_of: datetime
    provider: str


class FXRateDateUnavailable(LookupError):
    """The provider has no rate it can state for the date asked for."""


class FXAdapter(Protocol):
    """The minimum contract every FX provider must satisfy."""

    provider_name: str

    async def get_rate(self, source: str, target: str) -> FXRate:
        """Look up the mid-market rate `source` → `target`.

        Caller passes uppercase ISO 4217 codes (e.g. "USD", "EUR").
        Implementations must raise on unknown currencies — silently
        returning a stale or zero rate would mis-price every payment
        in that corridor.
        """
        ...

    async def get_rate_on(self, source: str, target: str, on: date) -> FXRate:
        """The mid-market rate `source` → `target` of the calendar day `on` (UTC).

        For checking a figure stated for a past day, never for pricing a
        payment. `as_of` is the moment the provider says the rate is of.
        Raise `FXRateDateUnavailable` when the provider cannot speak for that
        day: a current or static rate passed off as the day's would be a
        fabricated comparison (decisions §908).
        """
        ...

    async def test_connection(self) -> bool:
        """Probe the provider with the cheapest available call (auth
        check, single rate fetch, etc.). Returns True on success."""
        ...

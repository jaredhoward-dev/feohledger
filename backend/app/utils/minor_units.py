"""Currency minor units: the one exponent table and the one money quantizer.

A currency's minor unit is not always a cent. The yen and the won have none
(exponent 0); the Kuwaiti, Bahraini and Omani currencies have thousandths
(exponent 3). The payment adapters already scale amounts onto the processor wire
with this table (`payment_adapters.base.to_minor_units`), so any amount this app
*computes* — an early-pay discount, an FX conversion — has to be rounded to the
same unit, or the processor sends a figure the ledger never recorded: 2% off
¥123,457 booked as ¥120,987.86 went out as ¥120,988 and every discounted JPY
settlement read as an amount mismatch.

:func:`quantize_money` is that rounding. It rounds half-up (what auditors expect)
to the currency's exponent, capped at :data:`MONEY_COLUMN_SCALE`, the scale every
tenant money column holds (`Numeric(18, 3)` since migration 0183): a dinar
amount keeps its three decimals, a dollar amount still rounds to cents, and the
value computed is the value stored (decisions §823).
"""

from __future__ import annotations

from decimal import ROUND_HALF_UP, Decimal

from app.utils.currency_code import iso_currency_or_none

#: Decimal places every tenant money column holds (`Numeric(18, 3)`, migration
#: 0183): the finest minor unit in the table below, so every currency it lists
#: is stored exactly.
MONEY_COLUMN_SCALE = 3

#: ISO-4217 currencies whose minor unit is NOT 1/100. Everything absent here
#: uses the near-universal exponent of 2, so this table only carries the
#: exceptions — a full currency list would be dead weight that drifts.
#:
#: Exponent 0: the major unit IS the minor unit. ¥100 is sent as `100`, not
#: `10000`. Exponent 3: a thousandth (Kuwaiti fils, Bahraini fils, Omani
#: baisa) — 1 KWD is sent as `1000`.
_MINOR_UNIT_EXPONENTS: dict[str, int] = {
    # exponent 0
    "BIF": 0,
    "CLP": 0,
    "DJF": 0,
    "GNF": 0,
    "ISK": 0,
    "JPY": 0,
    "KMF": 0,
    "KRW": 0,
    "PYG": 0,
    "RWF": 0,
    "UGX": 0,
    "UYI": 0,
    "VND": 0,
    "VUV": 0,
    "XAF": 0,
    "XOF": 0,
    "XPF": 0,
    # exponent 3
    "BHD": 3,
    "IQD": 3,
    "JOD": 3,
    "KWD": 3,
    "LYD": 3,
    "OMR": 3,
    "TND": 3,
}

DEFAULT_MINOR_UNIT_EXPONENT = 2


def exponent_for(currency: str | None) -> int:
    """How many minor units make one major unit of `currency`, as a power of 10.

    Unknown or absent currency falls back to 2 — the overwhelmingly common
    case, and the behaviour every caller had before this table existed.
    """
    if not currency:
        return DEFAULT_MINOR_UNIT_EXPONENT
    return _MINOR_UNIT_EXPONENTS.get(
        iso_currency_or_none(currency) or "", DEFAULT_MINOR_UNIT_EXPONENT
    )


def money_scale(currency: str | None) -> int:
    """Decimal places an amount in ``currency`` is rounded to: the currency's
    minor-unit exponent, capped at :data:`MONEY_COLUMN_SCALE`."""
    return min(exponent_for(currency), MONEY_COLUMN_SCALE)


def quantize_money(value: Decimal, currency: str | None) -> Decimal:
    """``value`` rounded half-up to ``currency``'s minor unit (see
    :func:`money_scale`). Unknown or absent currency rounds to cents, the
    behaviour every caller had before this helper existed."""
    step = Decimal(1).scaleb(-money_scale(currency))
    return Decimal(value).quantize(step, rounding=ROUND_HALF_UP)


def input_places(currency: str | None) -> int:
    """Most decimal places an amount entered in ``currency`` may carry.

    Three for a three-decimal currency; two for every other, including an
    unknown or absent code and the zero-decimal ones. Two is what every money
    input accepted before the columns widened, so no currency is refused
    anything it was accepted before, and nothing but a three-decimal currency
    gains a third place (decisions §823)."""
    return max(DEFAULT_MINOR_UNIT_EXPONENT, min(exponent_for(currency), MONEY_COLUMN_SCALE))


def excess_places(value: Decimal | None, currency: str | None) -> bool:
    """True when ``value`` carries more decimal places than ``currency`` allows
    on input (:func:`input_places`). Trailing zeros do not count: ``1.230`` is
    two places."""
    if value is None:
        return False
    exp = Decimal(value).normalize().as_tuple().exponent
    if not isinstance(exp, int):
        return False
    return -exp > input_places(currency)


#: The currencies whose amounts keep a third decimal on input and in the
#: reconcilers (:func:`input_places` is 3). SQL mirrors of a Python reconciler
#: branch on membership in this set.
THREE_DECIMAL_CURRENCIES: frozenset[str] = frozenset(
    code for code, exp in _MINOR_UNIT_EXPONENTS.items() if exp >= 3
)

#: The currencies with no minor unit (:func:`money_scale` is 0). With
#: :data:`THREE_DECIMAL_CURRENCIES`, what an SQL mirror of
#: :func:`money_scale` branches on.
ZERO_DECIMAL_CURRENCIES: frozenset[str] = frozenset(
    code for code, exp in _MINOR_UNIT_EXPONENTS.items() if exp == 0
)


def input_step(currency: str | None) -> Decimal:
    """One unit of the last place :func:`input_places` allows: ``0.001`` for a
    three-decimal currency, ``0.01`` for every other. The grid a reconciler
    rounds both sides to, and its one-unit tolerance (decisions §823)."""
    return Decimal(1).scaleb(-input_places(currency))

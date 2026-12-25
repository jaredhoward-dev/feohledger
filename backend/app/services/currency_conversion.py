"""Reporting-currency conversion for multi-currency rollups.

The international-PAYMENT path (`services/international_payments.py`) already
locks an FX rate on each Payment row at submission and computes the *realized*
gain/loss when a foreign-currency invoice settles. This module is the reporting
counterpart: it converts arbitrary invoice / payment amounts into the org's one
**reporting (base) currency** so analytics and the dashboard roll multi-currency
volume up into a single comparable number, and it computes the *unrealized*
FX gain/loss on open (approved-but-unpaid) foreign-currency invoices.

Design choices that keep the numbers honest:

  - **Money is exact.** Everything is `Decimal`; a converted amount quantizes
    `ROUND_HALF_UP` to the reporting currency's minor unit (cents, or whole
    yen for JPY; `app.utils.minor_units`). A figure that is only restated or
    summed (a row at face value, a bucket, a rollup total) rounds onto the
    grid its currency's money is stored on (`minor_units.input_step`: fils for
    a three-decimal currency, cents otherwise). Never `float`.
  - **Rates are locked, not recomputed.** When an invoice's reporting amount is
    *materialized* onto the row (`materialize_reporting_amount`), the rate used
    is persisted (`Invoice.reporting_fx_rate` + `reporting_source_currency` +
    `reporting_fx_locked_at`). A
    later rollup reads the persisted `reporting_amount` and does NOT re-fetch a
    rate — so a market move doesn't retroactively rewrite last quarter's spend.
  - **Same-currency is a no-op fetch.** rate = 1, no adapter call.
  - **Resolution order for the org reporting currency:**
      1. `Organization.settings.reporting_currency`
      2. `Organization.settings.payments.home_currency` (legacy — the field the
         payment path already reads)
      3. `Organization.settings.invoice_defaults.currency`
      4. `settings.reporting_currency_default` (FEOH_REPORTING_CURRENCY_DEFAULT)

The functions here are pure-ish: the FX adapter is handed in, mirroring
`international_payments`, so the rollup logic is unit-testable against the mock
adapter without HTTP. That includes the SQL side — `invoice_reporting_amount_sql`
and the two `*_select` builders return SQLAlchemy expressions and never touch a
session, so a caller runs them on its own tenant connection and the conversion
rule still has exactly one owner.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import date, datetime
from decimal import ROUND_HALF_UP, Decimal

from sqlalchemy import ColumnElement, and_, case, false, func, not_, or_, select

from app.config import settings
from app.models.virtual_card import VirtualCard
from app.services.fx_adapters import FXAdapter, FXRate
from app.services.fx_adapters.base import quantize_rate
from app.services.international_payments import (
    configured_home_currency,
    home_currency_is_malformed,
)
from app.utils.currency_code import iso_currency_or_none
from app.utils.minor_units import input_step, quantize_money


def _quantize_money(value: Decimal, currency: str) -> Decimal:
    """Round half-up to ``currency``'s minor unit (whole yen for a JPY
    reporting currency), via the shared
    :func:`app.utils.minor_units.quantize_money`. For a figure this module
    COMPUTES with a rate; a figure it only restates or sums uses
    :func:`_on_grid`."""
    return quantize_money(value, currency)


def _on_grid(value: Decimal, currency: str | None) -> Decimal:
    """``value`` rounded half-up onto the grid ``currency``'s stored money is
    kept on (`minor_units.input_step`, the flush hook's grid): the fils for a
    three-decimal currency, the cent for every other, a zero-decimal, unknown
    or absent code included (decisions §825, §840).

    For a figure that is restated or summed, not computed: a stored amount, a
    locked reporting amount, a bucket, a total. The currency's own exponent
    (`_quantize_money`) is right for a figure converted at a rate and wrong
    here: it would round a yen total of rows stored at cents to the whole yen,
    and every zero-decimal figure would change."""
    return Decimal(value).quantize(input_step(currency), rounding=ROUND_HALF_UP)


def _row_currency(value: object) -> str | None:
    """The row's own currency code, or ``None`` when it records none.

    NULL, blank, whitespace-only and malformed codes are all unknown, judged by
    ``payment_runs.payable_currency_code`` (the predicate the run builder and the
    payment queue use). An unknown currency is never read as the reporting
    currency: that would count a code-less amount as converted at 1:1, the
    substitution decisions §160/§196/§473 forbid. Every rollup puts such a row
    in its own ``None`` group and counts it in ``unconverted``.
    """
    from app.services.payment_runs import payable_currency_code

    return payable_currency_code(value) if isinstance(value, str) else None


#: A rung that is set but malformed (see `resolve_reporting_currency`).
_MALFORMED = object()


def resolve_reporting_currency(org_settings: dict | None) -> str:
    """Resolve the org's reporting (base) currency from its settings.

    See the module docstring for the resolution order. Never raises (a
    misconfigured org must not 500 a dashboard). Each rung follows the one
    rule the payment path uses (decisions §473, amended): an UNSET rung
    (absent, ``None``, blank) falls through to the next; a SET rung returns its
    code normalised; a set rung that is not a three-letter code returns ``""``
    — a currency nothing is denominated in, so every amount reads as
    unconverted and every threshold as inexpressible (fail closed), never a
    garbled code passed on, and never a fall-through to a currency the org did
    not choose.
    """
    s = org_settings if isinstance(org_settings, dict) else {}
    invoice_defaults = s.get("invoice_defaults")
    # Rung 2 goes through `international_payments`, the one owner of this
    # setting (the four readers normalising it four ways is what let a
    # trailing space route every domestic payment internationally).
    # `configured_home_currency`, not `resolve_home_currency`: the latter
    # substitutes the platform default for an unset value and would
    # short-circuit rungs 3 and 4, which an absent setting must fall through
    # to. See `tests/test_payment_home_currency.py`.
    if home_currency_is_malformed(s):
        home_rung: object = _MALFORMED
    else:
        home_rung = configured_home_currency(s)
    rungs: list[object] = [
        s.get("reporting_currency"),
        home_rung,
        invoice_defaults.get("currency") if isinstance(invoice_defaults, dict) else None,
        settings.reporting_currency_default,
    ]
    for raw in rungs:
        if raw is _MALFORMED:
            return ""
        if raw is None or (isinstance(raw, str) and not raw.strip()):
            continue
        return iso_currency_or_none(raw) or ""
    return "USD"


@dataclass(frozen=True)
class ConvertedAmount:
    """An amount expressed in the reporting currency plus the FX evidence."""

    amount: Decimal  # in reporting currency
    source_currency: str
    reporting_currency: str
    fx_rate: Decimal  # source -> reporting multiplier
    as_of: datetime


async def convert_amount(
    *,
    amount: Decimal,
    source_currency: str,
    reporting_currency: str,
    fx_adapter: FXAdapter | ReportingRate | None,
) -> ConvertedAmount:
    """Convert `amount` from `source_currency` into `reporting_currency`.

    `rate` is the multiplier such that `reporting = source_amount * rate`
    (the FXRate contract: rate is units of target per unit of source). For
    same-currency the rate is 1 and no adapter call is made.

    `fx_adapter` may be `None` when the caller has no usable FX provider: a
    same-currency conversion never needs one, and callers rely on that (see
    `expense_currency.lock_expense_conversion`, which must still lock a
    same-currency line at rate 1 for a tenant whose configured provider names no
    registered adapter). A cross-currency conversion with no adapter raises
    rather than returning an unconverted figure that would read as converted.

    Raises `ValueError` if the adapter returns a non-positive rate — a zero /
    negative rate would zero out or invert the converted figure.
    """
    src = (source_currency or reporting_currency).upper()
    tgt = reporting_currency.upper()
    if src == tgt:
        return ConvertedAmount(
            amount=_on_grid(amount, tgt),
            source_currency=src,
            reporting_currency=tgt,
            fx_rate=Decimal("1"),
            as_of=datetime.now().astimezone(),
        )
    if fx_adapter is None:
        raise ValueError(f"no FX rate source available to convert {src}->{tgt}")
    fx: FXRate = await fx_adapter.get_rate(src, tgt)
    if fx.rate <= 0:
        raise ValueError(f"FX provider returned non-positive rate for {src}->{tgt}: {fx.rate}")
    return ConvertedAmount(
        amount=_quantize_money(amount * fx.rate, tgt),
        source_currency=src,
        reporting_currency=tgt,
        fx_rate=fx.rate,
        as_of=fx.as_of,
    )


def _lock_pair_matches(invoice, *, src: str, target_currency: str, rate: Decimal) -> bool:
    """Does the persisted rate still describe THIS row's currency pair?

    Two rungs, and the first is exact:

    1. ``reporting_source_currency`` (migration 0086) records **which** currency
       the rate was fetched for. Comparing it to the invoice's current currency
       catches every currency edit, including the one the shape heuristic below
       cannot see: ``EUR -> GBP`` on a USD-reporting org, where the amount is
       unchanged and the rate is still a plausible cross-currency number.
    2. Only when that column is NULL — a row locked before 0086 — fall back to
       the shape heuristic: a same-currency lock is exactly ``1`` and a
       cross-currency lock is not, so a currency edit that CROSSES the reporting
       currency in either direction contradicts the persisted rate. It still
       cannot see a foreign-to-foreign edit; that is the residual blind spot on
       legacy rows only, and it closes the first time such a row re-materializes.
    """
    persisted_src = getattr(invoice, "reporting_source_currency", None)
    if persisted_src:
        return str(persisted_src).upper() == src
    return (src == target_currency) == (Decimal(str(rate)) == Decimal("1"))


def _lock_is_self_consistent(invoice, *, target_currency: str) -> bool:
    """Does the persisted reporting lock still describe THIS row?

    The lock is four persisted values — ``reporting_amount``,
    ``reporting_fx_rate``, ``reporting_currency`` and
    ``reporting_source_currency`` — derived from two mutable ones, ``amount``
    and ``currency``. An AP user correcting a mis-extracted figure (both are
    editable on ``PATCH /api/invoices/{id}`` right up to approval) moves the
    inputs without touching the outputs, and the rollup then reports the stale
    product as a *converted, trustworthy* number.

    Two conditions have to hold, and both are checkable from the row alone —
    no FX call:

    1. **The rate still describes this row's currency pair** — see
       :func:`_lock_pair_matches`.
    2. **The figure reconciles.** ``quantize(amount * rate)`` must equal the
       persisted ``reporting_amount``; if the amount moved, it won't.
    """
    rate = invoice.reporting_fx_rate
    if rate is None or rate <= 0:
        return False
    src = _row_currency(invoice.currency)
    if src is None:
        return False
    if not _lock_pair_matches(
        invoice, src=src, target_currency=target_currency, rate=Decimal(str(rate))
    ):
        return False
    expected = _quantize_money(Decimal(str(invoice.amount)) * Decimal(str(rate)), target_currency)
    return expected == _quantize_money(Decimal(str(invoice.reporting_amount)), target_currency)


def _locked_rate_in_force(invoice, *, src: str, tgt: str) -> Decimal | None:
    """The rate the row is locked at, when that lock is into ``tgt`` and still
    describes the row's currency pair; ``None`` when a rate must be fetched."""
    if (
        getattr(invoice, "reporting_amount", None) is None
        or getattr(invoice, "reporting_currency", None) is None
        or invoice.reporting_currency.upper() != tgt
    ):
        return None
    rate = invoice.reporting_fx_rate
    if rate is None or rate <= 0:
        return None
    rate = Decimal(str(rate))
    return rate if _lock_pair_matches(invoice, src=src, target_currency=tgt, rate=rate) else None


#: ``(source, target)``, upper-case ISO codes.
type RatePair = tuple[str, str]


def reporting_rate_pair(invoice, *, reporting_currency: str) -> RatePair | None:
    """The pair :func:`materialize_reporting_amount` would ask a provider about
    for ``invoice`` as it stands, or ``None`` when it needs no rate: no amount,
    no known currency, the reporting currency itself, or a lock still in force.
    The amount is not part of it: a rate is applied to whatever amount the row
    holds when it is locked."""
    if invoice.amount is None:
        return None
    src, tgt = _row_currency(invoice.currency), reporting_currency.upper()
    if src is None or src == tgt or _locked_rate_in_force(invoice, src=src, tgt=tgt) is not None:
        return None
    return src, tgt


@dataclass(frozen=True)
class ReportingRate:
    """The provider's answer for ``pair``, fetched before the invoice was
    locked. ``fx`` is ``None`` when it could not be read."""

    pair: RatePair
    fx: FXRate | None

    async def get_rate(self, source: str, target: str) -> FXRate:
        """Stands in for the adapter in :func:`convert_amount`. Calls nothing."""
        if self.fx is None or (source, target) != self.pair:
            raise ValueError(f"no FX rate in hand to convert {source}->{target}")
        return self.fx


_LOCK_FIELDS = (
    "reporting_currency",
    "reporting_amount",
    "reporting_fx_rate",
    "reporting_source_currency",
    "reporting_fx_locked_at",
)


def _clear_lock(invoice) -> bool:
    if all(getattr(invoice, f, None) is None for f in _LOCK_FIELDS):
        return False
    for f in _LOCK_FIELDS:
        setattr(invoice, f, None)
    return True


def clear_lock_for_another_currency(invoice, *, reporting_currency: str) -> bool:
    """Drop a lock into ``reporting_currency`` that was made for a currency the
    row no longer has, for when no rate can be read to replace it. Left in
    place, the rollups would count the old currency's figure as converted; with
    none they count the row as ``unconverted`` (decisions §934). A lock into
    another reporting currency is already ignored by the rollups and is kept."""
    if (getattr(invoice, "reporting_currency", None) or "").upper() != reporting_currency.upper():
        return False
    if reporting_rate_pair(invoice, reporting_currency=reporting_currency) is None:
        return False
    return _clear_lock(invoice)


async def materialize_reporting_amount(
    invoice,
    *,
    reporting_currency: str,
    fx_adapter: FXAdapter | ReportingRate | None,
    force: bool = False,
) -> bool:
    """Lock the reporting-currency conversion onto an Invoice row.

    Writes `reporting_currency`, `reporting_amount`, `reporting_fx_rate`,
    `reporting_fx_locked_at` in place (caller flushes/commits). The locked rate
    is what every later rollup reads — we never re-fetch a rate for a row whose
    lock still describes it, so historical conversions are stable.

    Re-materializes (re-fetches a fresh rate) when:
      - `force` is True, OR
      - the row has never been materialized (`reporting_amount` is None), OR
      - the org's reporting currency changed since the last lock, OR
      - the invoice's own **currency** changed at all — including between two
        FOREIGN currencies — which makes the persisted rate describe a pair the
        row no longer has (see `_lock_is_self_consistent`).

    **Re-scales at the ALREADY-LOCKED rate — no FX call — when only the
    invoice's `amount` changed.** That is the honest correction: the liability
    was accrued at the rate in force when the invoice was booked, and a later
    correction of the figure does not retroactively re-price it. It also means
    an amount correction always fixes the reporting number even while the FX
    provider is unreachable.

    **An invoice with no known currency is never locked.** There is no pair
    to fetch a rate for, and a 1:1 lock would let every later rollup read the
    code-less amount as already converted. Any lock the row carries (one
    written before decisions §473, when the blank read as the reporting
    currency) is cleared instead, so the rollups count the row as
    ``unconverted``.

    Returns True if it (re)materialized, re-scaled or cleared a lock, False if
    it left the row untouched (idempotent no-op).
    """
    tgt = reporting_currency.upper()
    src = _row_currency(invoice.currency)
    if src is None:
        return _clear_lock(invoice)

    rate = None if force else _locked_rate_in_force(invoice, src=src, tgt=tgt)
    if rate is not None:
        if _lock_is_self_consistent(invoice, target_currency=tgt):
            return False
        # The persisted rate still describes this row's currency pair, so only
        # the amount moved: re-scale in place.
        invoice.reporting_amount = _quantize_money(Decimal(str(invoice.amount)) * rate, tgt)
        return True

    converted = await convert_amount(
        amount=invoice.amount,
        source_currency=src,
        reporting_currency=tgt,
        fx_adapter=fx_adapter,
    )
    stored_rate = quantize_rate(converted.fx_rate)
    invoice.reporting_currency = converted.reporting_currency
    # Derive the stored figure from the STORED (8dp) rate, not the provider's
    # full-precision one, so the persisted triple satisfies
    # `amount * rate == reporting_amount` exactly. An auditor can re-derive it,
    # and `_lock_is_self_consistent` above can use that identity to tell a
    # stale lock from a current one. (Every shipped adapter quantizes to the
    # column's 8dp, `fx_adapters.base.quantize_rate`, so this is identical to
    # `converted.amount` today.)
    invoice.reporting_amount = _quantize_money(Decimal(str(invoice.amount)) * stored_rate, tgt)
    invoice.reporting_fx_rate = stored_rate
    # Record WHICH currency the rate was fetched for. Without it the row states
    # a rate but not its pair, and a later `EUR -> GBP` correction on a
    # USD-reporting org leaves a stale figure the rollup still calls converted.
    invoice.reporting_source_currency = converted.source_currency
    invoice.reporting_fx_locked_at = converted.as_of
    return True


def reporting_amount_for_row(
    *,
    amount: Decimal,
    currency: str | None,
    reporting_currency: str,
    persisted_reporting_currency: str | None,
    persisted_reporting_amount: Decimal | None,
) -> tuple[Decimal, bool]:
    """Best-effort reporting amount for a single row WITHOUT an FX call.

    Used by aggregate rollups that must stay synchronous over many rows. Prefers
    the persisted (rate-locked) `reporting_amount` when it matches the org's
    current reporting currency; otherwise:
      - same-currency rows convert at 1:1, exact.
      - foreign rows with no usable lock fall back to the raw `amount` and are
        flagged `unconverted=True` so the caller can surface "N rows pending
        conversion" rather than silently mixing currencies.

    A row with no known currency (`_row_currency` is ``None``) is always
    ``unconverted`` at face value, whatever lock it carries: a lock on such a
    row was made up (decisions §473).

    The figure is on the grid of the currency it is denominated in
    (`_on_grid`): the reporting currency's for a locked or same-currency row,
    the row's own for a face-value fallback, so a dinar amount keeps its fils
    either way and a cent currency reads exactly as before (decisions §840).

    Returns `(reporting_amount, unconverted)`.
    """
    figure, grid_currency, unconverted = _resolve_row(
        amount=amount,
        currency=currency,
        reporting_currency=reporting_currency,
        persisted_reporting_currency=persisted_reporting_currency,
        persisted_reporting_amount=persisted_reporting_amount,
    )
    return _on_grid(figure, grid_currency), unconverted


def _resolve_row(
    *,
    amount: Decimal,
    currency: str | None,
    reporting_currency: str,
    persisted_reporting_currency: str | None,
    persisted_reporting_amount: Decimal | None,
) -> tuple[Decimal, str | None, bool]:
    """The rule behind `reporting_amount_for_row`, before any rounding:
    `(figure, the currency it is denominated in, unconverted)`.

    Unrounded because `rollup_to_reporting_currency` must add the same exact
    values `invoice_reporting_amount_sql` has Postgres add, and round once per
    bucket as `rollup_from_grouped_rows` does. Rounding each row first is only
    the same sum while every row is already on the rounding grid, which a
    three-decimal row beside a cent reporting currency is not.
    """
    tgt = reporting_currency.upper()
    cur = _row_currency(currency)
    if cur is None:
        return Decimal(str(amount)), None, True

    if (
        persisted_reporting_amount is not None
        and persisted_reporting_currency is not None
        and persisted_reporting_currency.upper() == tgt
    ):
        return Decimal(str(persisted_reporting_amount)), tgt, False

    if cur == tgt:
        return Decimal(str(amount)), tgt, False

    # Foreign row with no usable lock — can't fabricate a rate here.
    return Decimal(str(amount)), cur, True


def reporting_amount_at_locked_rate(
    *,
    amount: Decimal,
    currency: str | None,
    reporting_currency: str,
    persisted_reporting_currency: str | None,
    persisted_reporting_source_currency: str | None,
    persisted_fx_rate: Decimal | None,
) -> tuple[Decimal, bool]:
    """Express an ARBITRARY amount in the reporting currency at the row's LOCKED rate.

    The sibling of `reporting_amount_for_row`, for the case where the figure
    being converted is **not** the row's whole `amount` — a payable netted
    against applied credit memos, for instance. The persisted
    `reporting_amount` prices `amount`, so it can't just be read back; the
    persisted *rate* is what generalises. Still no FX call and no read-time
    rate: a market move must not retroactively change what a control decided.

    Deliberately **stricter about the lock** than `reporting_amount_for_row`.
    That helper feeds display rollups, which prefer a slightly stale figure to
    a missing one; this one feeds a money CONTROL (the payment CFO-approval
    threshold), so the rate is trusted only when `reporting_source_currency`
    (migration 0086) proves it was fetched for the row's *current* currency. A
    row locked before that column existed, or one whose currency has since been
    corrected, reports `unconverted=True` — which the gate reads as fail-closed,
    never as a licence to compare bare numbers across currencies.

    An invoice with no usable currency of its own — NULL, blank, whitespace-only
    or malformed, judged by `payment_runs.payable_currency_code` — is
    `unconverted` too. Reading it as the reporting currency compared a code-less
    figure against a reporting-currency limit at face value, the §196
    substitution inside an approval gate (decisions §466).

    A figure this restates (no rate applied) is on the grid of the currency
    it is in, as in `reporting_amount_for_row`: a same-currency dinar amount
    reaches the threshold with its fils (decisions §840).

    Returns `(reporting_amount, unconverted)`.
    """
    from app.services.payment_runs import payable_currency_code

    tgt = (reporting_currency or "USD").strip().upper()
    cur = payable_currency_code(currency)
    if cur is None:
        return _on_grid(Decimal(str(amount)), None), True

    if cur == tgt:
        return _on_grid(Decimal(str(amount)), tgt), False

    rate = None if persisted_fx_rate is None else Decimal(str(persisted_fx_rate))
    if (
        rate is not None
        and rate > 0
        and isinstance(persisted_reporting_currency, str)
        and persisted_reporting_currency.strip().upper() == tgt
        and isinstance(persisted_reporting_source_currency, str)
        and persisted_reporting_source_currency.strip().upper() == cur
    ):
        return _quantize_money(Decimal(str(amount)) * rate, tgt), False

    # No lock we can prove describes this currency pair.
    return _on_grid(Decimal(str(amount)), cur), True


@dataclass(frozen=True)
class PaymentReportingAmountSql:
    """SQL expressions for "what did this payment move, in the reporting
    currency?" — plus the predicate that says whether that is knowable at all.

    ``amount`` evaluates to the reporting-currency figure, or SQL ``NULL``
    when none can be established. ``is_expressible`` is the two-valued
    predicate for the same condition, so a caller can bucket the rows it must
    leave OUT of a total instead of quietly adding them at face value.
    """

    amount: ColumnElement
    is_expressible: ColumnElement[bool]
    #: The reporting figure IS ``payment_amount``, in the invoice's own currency
    #: (rung 2, or rung 1 restating it exactly). A caller splitting a payment by
    #: parts stated in the payment's own currency (the 1099's rail breakdown,
    #: decisions §396) may apply them only then; any other figure would need a
    #: rate, and none is fetched on a read.
    is_payment_amount: ColumnElement[bool]
    #: The figure is the US-dollar figure a person recorded for the payment
    #: (rung 3, decisions §901): stated in dollars while the payment's own
    #: amount, and any rail parts, are in the invoice's currency. Always false
    #: when the caller passed no recorded figure or reports in another currency.
    is_recorded_usd: ColumnElement[bool]


def card_currency_sql(reporting_currency: str) -> ColumnElement[str]:
    """The currency a ``virtual_cards`` row is denominated in, as SQL.

    It denominates two different things. Card figures (``amount_limit`` /
    ``amount_charged``) read it directly; **rebate** figures reach it through
    the join, because ``card_rebates`` carries no currency column of its own —
    a rebate's denomination is only knowable through the card it accrued on.

    It exists because six rollups need it and were spelling it themselves — the
    dashboard KPI, ``GET /api/payments/summary``, ``GET /api/cards/dashboard``,
    ``GET /api/cards/rebates``, the analytics rebate-yield numerator, and the
    billing usage meter. Five of those were bare cross-currency ``SUM``s: a
    quantity in no currency at all, several shipped under a response that
    declared one.

    ``UPPER`` is load-bearing: the column is a free-form ``varchar(3)`` while
    ``resolve_reporting_currency`` always returns uppercase, so an
    un-normalised comparison would exclude every row rather than fail loudly.
    The ``COALESCE`` is **not** — ``virtual_cards.currency`` is ``NOT NULL``
    with a Python-side ``default="USD"``, so there is no unstamped row for it to
    catch. It is kept as defensive symmetry with the money columns beside it
    (and would be the right behaviour if the column were ever made nullable),
    but nothing asserts it, because a test of an unreachable branch passes with
    the branch deleted.

    Callers filter with ``== reporting_currency`` and, where the response can
    carry it, count the ``!=`` rows so a single-currency figure says what it
    left out instead of looking complete.
    """
    return func.upper(func.coalesce(VirtualCard.currency, reporting_currency))


#: The one currency a recorded reporting figure is ever stated in: the
#: ``payments.usd_reported_*`` columns hold US dollars by name (decisions §901).
RECORDED_FIGURE_CURRENCY = "USD"


def payment_reporting_amount_sql(
    *,
    reporting_currency: str,
    payment_amount: ColumnElement,
    payment_source_amount: ColumnElement,
    payment_source_currency: ColumnElement,
    invoice_currency: ColumnElement,
    payment_usd_reported_amount: ColumnElement | None = None,
) -> PaymentReportingAmountSql:
    """Resolve a ``Payment`` row's outflow into the org's reporting currency.

    **``Payment.amount`` is denominated in the INVOICE's currency, not the
    org's home currency** — ``international_payments.prepare_international_payment``
    sets ``amount=invoice.amount`` ("paid in invoice currency") and puts the
    home-currency debit on ``source_amount``/``source_currency``. Any
    aggregate that sums raw ``Payment.amount`` across a book containing one
    foreign invoice is therefore a silent two-currency mixture.

    Two rungs, most authoritative first:

    1. ``source_amount`` when ``source_currency`` IS the reporting currency —
       the exact home-currency cash outflow, at the rate locked onto the row
       when the payment was submitted. This is the figure that actually left
       the bank.
    2. ``amount`` when the invoice's own currency IS the reporting currency —
       the ordinary domestic case, and the only rung a single-currency tenant
       ever reaches, so its numbers are unchanged.

    A third rung exists for one consumer only, and only in US dollars:

    3. ``payment_usd_reported_amount`` when the caller passes it AND the
       reporting currency is USD: the dollar figure a person recorded for a
       completed payment neither rung above can state (decisions §901), with
       its rate source and date on the row and its author on the audit trail.
       It is last, so a payment the first two rungs resolve reads exactly as
       before whatever is recorded on it (the writer refuses to record one
       there anyway). The 1099 aggregate (``tax_1099``) is the only caller
       that passes it. The home-currency rollups (dashboard, CFO analytics,
       cash flow, payments summary, compliance, vendor risk) deliberately do
       not, even for a tenant that reports in dollars: they state cash that
       left the bank at a rate locked when it left, and this is a figure a
       person worked out afterwards for a tax form. A caller reporting in any
       other currency gets no third rung even if it passes the column, since
       the figure is in dollars.

    Otherwise the figure is **not establishable** and both outputs say so.
    Deliberately no third rung that falls back to face value: unlike a spend
    dashboard (``reporting_amount_for_row``, which does fall back and flags
    ``unconverted``), the consumers of this helper file regulated totals, where
    adding 1 000 EUR to a USD figure as though it were 1 000 USD is a wrong
    number on a filed form. Fetching a rate here is not an option either — a
    rate looked up at read time makes a historical total move under the reader
    (``docs/decisions.md`` §18 on locked-not-recomputed rates).

    Pure: builds SQLAlchemy expressions, touches no session and no clock.
    """
    tgt = (reporting_currency or "USD").strip().upper()
    home_leg = and_(
        payment_source_amount.isnot(None),
        func.upper(func.btrim(func.coalesce(payment_source_currency, ""))) == tgt,
    )
    # An invoice with no known currency is NOT the reporting currency
    # (decisions §473): its payment amount is in a currency nobody recorded.
    invoice_leg = func.coalesce(invoice_currency_key_sql(invoice_currency) == tgt, False)
    rungs = [(home_leg, payment_source_amount), (invoice_leg, payment_amount)]
    if payment_usd_reported_amount is None or tgt != RECORDED_FIGURE_CURRENCY:
        # No third rung at all: the column is not even named in the SQL.
        recorded_leg = false()
    else:
        recorded_leg = and_(~home_leg, ~invoice_leg, payment_usd_reported_amount.isnot(None))
        rungs.append((recorded_leg, payment_usd_reported_amount))
    return PaymentReportingAmountSql(
        amount=case(*rungs, else_=None),
        is_expressible=or_(home_leg, invoice_leg, recorded_leg),
        is_payment_amount=and_(
            invoice_leg,
            or_(~home_leg, payment_source_amount == payment_amount),
        ),
        is_recorded_usd=recorded_leg,
    )


def invoice_currency_key_sql(currency: ColumnElement) -> ColumnElement:
    """SQL twin of `_row_currency`: the trimmed, upper-cased code, or ``NULL``
    when the row records none (NULL, blank, whitespace-only or malformed).

    Same trim set and pattern as ``payment_runs.payable_currency_code`` and
    ``api/payments._queue_currency_unknown``, so a rollup and the run builder
    agree on which rows have a currency.
    """
    from app.services.payment_runs import CURRENCY_CODE_PATTERN, CURRENCY_TRIM_CHARS

    trimmed = func.btrim(currency, CURRENCY_TRIM_CHARS)
    return case((trimmed.op("~")(CURRENCY_CODE_PATTERN), func.upper(trimmed)), else_=None)


@dataclass(frozen=True)
class InvoiceReportingAmountSql:
    """The three expressions an aggregate needs to roll invoices into one currency.

    ``currency_key`` groups, ``amount`` sums, ``unconverted`` counts what the
    sum could not honestly convert.
    """

    currency_key: ColumnElement
    amount: ColumnElement
    unconverted: ColumnElement


def invoice_reporting_amount_sql(
    *,
    reporting_currency: str,
    amount: ColumnElement,
    currency: ColumnElement,
    persisted_reporting_amount: ColumnElement,
    persisted_reporting_currency: ColumnElement,
) -> InvoiceReportingAmountSql:
    """SQL counterpart of `reporting_amount_for_row` — the SAME rule, expressed
    so Postgres can apply it inside a ``GROUP BY`` instead of the caller
    streaming every invoice into Python to apply it a row at a time.

    The rungs mirror that helper exactly:

    1. the persisted, rate-locked ``reporting_amount`` when it is set AND its
       ``reporting_currency`` is the org's target — a figure fixed at lock
       time, so a market move can't rewrite last quarter's spend;
    2. otherwise the face ``amount`` — exact for a row already in the target
       currency, and a **flagged fallback** for a foreign row with no usable
       lock, which ``unconverted`` counts.

    Unlike `payment_reporting_amount_sql` (which refuses to fall back, because
    its consumers file regulated totals) this one does fall back, because its
    consumers are spend displays where a slightly-mixed total that says so
    beats a hole. Every caller must therefore surface ``unconverted`` — a
    fallback nobody reports is just a wrong number (`docs/decisions.md` §35).

    ``persisted_reporting_currency IS NOT NULL`` is stated explicitly rather
    than left to ``UPPER(NULL) = tgt``: SQL three-valued logic would make the
    lock test NULL for a row carrying an amount but no currency code, and
    ``NOT NULL`` is NULL, so such a row would fall through the ``unconverted``
    CASE and be counted as converted. `reporting_amount_for_row` requires both
    columns, and this must not diverge from it.

    A row with no known currency (`invoice_currency_key_sql` is ``NULL``) groups
    under a ``NULL`` key, adds its face value and is always ``unconverted``,
    whatever lock it carries — never counted as the reporting currency
    (decisions §473).

    Pure: builds SQLAlchemy expressions, touches no session and no clock.
    """
    tgt = (reporting_currency or "USD").strip().upper()
    currency_key = invoice_currency_key_sql(currency)
    has_lock = and_(
        currency_key.isnot(None),
        persisted_reporting_amount.isnot(None),
        persisted_reporting_currency.isnot(None),
        func.upper(persisted_reporting_currency) == tgt,
    )
    return InvoiceReportingAmountSql(
        currency_key=currency_key,
        amount=case((has_lock, persisted_reporting_amount), else_=amount),
        unconverted=case(
            (currency_key.is_(None), 1),
            (and_(not_(has_lock), currency_key != tgt), 1),
            else_=0,
        ),
    )


@dataclass(frozen=True)
class CurrencyBreakdownEntry:
    #: ``None`` is the group of rows that record no currency (decisions §473).
    currency: str | None
    original_amount: Decimal
    reporting_amount: Decimal
    count: int
    unconverted_count: int


@dataclass(frozen=True)
class ReportingRollup:
    reporting_currency: str
    total_reporting_amount: Decimal
    total_count: int
    unconverted_count: int  # rows that fell back to raw amount (no rate lock)
    by_currency: list[CurrencyBreakdownEntry]


def rollup_to_reporting_currency(
    rows: list[dict],
    *,
    reporting_currency: str,
) -> ReportingRollup:
    """Roll a list of currency-tagged amount rows into one reporting total.

    Each row dict carries:
        {"amount": Decimal, "currency": str | None,
         "reporting_amount": Decimal | None, "reporting_currency": str | None}

    Uses the persisted rate-locked `reporting_amount` where available (so the
    total is stable against market moves); same-currency rows convert 1:1;
    foreign rows without a lock fall through at face value and bump
    `unconverted_count`. The per-currency breakdown lets the UI show the
    original-currency split alongside the unified total.

    Rounding is `rollup_from_grouped_rows`' exactly, so the two stay equal for
    every input: rows are added unrounded, each bucket's `reporting_amount` and
    the total land on the reporting currency's grid, each bucket's
    `original_amount` on its own currency's (decisions §840).
    """
    tgt = reporting_currency.upper()
    unconverted = 0
    buckets: dict[str | None, dict] = {}

    for r in rows:
        amount = Decimal(str(r.get("amount") or 0))
        currency = _row_currency(r.get("currency"))
        rep_amt, _grid, is_unconverted = _resolve_row(
            amount=amount,
            currency=currency,
            reporting_currency=tgt,
            persisted_reporting_currency=r.get("reporting_currency"),
            persisted_reporting_amount=r.get("reporting_amount"),
        )
        if is_unconverted:
            unconverted += 1
        b = buckets.setdefault(
            currency,
            {
                "original_amount": Decimal("0"),
                "reporting_amount": Decimal("0"),
                "count": 0,
                "unconverted_count": 0,
            },
        )
        b["original_amount"] += amount
        b["reporting_amount"] += rep_amt
        b["count"] += 1
        if is_unconverted:
            b["unconverted_count"] += 1

    by_currency = [
        CurrencyBreakdownEntry(
            currency=cur,
            original_amount=_on_grid(b["original_amount"], cur),
            reporting_amount=_on_grid(b["reporting_amount"], tgt),
            count=b["count"],
            unconverted_count=b["unconverted_count"],
        )
        for cur, b in buckets.items()
    ]
    # Ties break on the code, so the fold and the grouped reducer agree on
    # order as well as on figures once two buckets round to the same value.
    by_currency.sort(key=lambda e: e.currency or "")
    by_currency.sort(key=lambda e: e.reporting_amount, reverse=True)

    return ReportingRollup(
        reporting_currency=tgt,
        total_reporting_amount=_on_grid(
            sum((e.reporting_amount for e in by_currency), Decimal("0")), tgt
        ),
        total_count=sum(b.count for b in by_currency),
        unconverted_count=unconverted,
        by_currency=by_currency,
    )


@dataclass(frozen=True)
class VendorSpendEntry:
    """One vendor's total spend, converted into the reporting currency."""

    vendor: str
    amount: Decimal  # in reporting currency
    invoice_count: int
    currencies: list[str]  # every distinct original currency this vendor billed in
    # The `vendors` row this spend is attributed to, when the caller grouped by
    # it. Two DISTINCT vendor records can carry the same `vendor_name` (an
    # unmatched extraction beside a verified master record), so a surface that
    # links its rows must key on the id or it merges two suppliers into one.
    # `None` for the surfaces that group by name alone.
    vendor_id: str | None = None
    # How many of this vendor's invoices went into `amount` at FACE value
    # because no rate lock bridged them (`reporting_amount_for_row`'s flagged
    # fallback). Non-zero means the total is part-converted; a consumer that
    # renders `amount` without saying so is publishing a mixed-currency figure
    # labelled with a single currency code. Defaults to 0 so the many
    # single-currency callers and test doubles constructing this by keyword
    # are unaffected.
    unconverted_count: int = 0


def vendor_rollup_to_reporting_currency(
    rows: list[dict],
    *,
    reporting_currency: str,
) -> list[VendorSpendEntry]:
    """Per-vendor spend, each vendor's amounts converted into one reporting
    currency before being added together — the per-vendor counterpart to
    `rollup_to_reporting_currency`.

    Groups the SAME per-invoice rows `rollup_to_reporting_currency` takes
    (``{"amount", "currency", "reporting_amount", "reporting_currency"}``, plus
    a ``"vendor"`` key) by vendor and rolls each vendor's rows into the
    reporting currency, so a multi-currency vendor's total is a real converted
    figure rather than the naive `SUM(Invoice.amount)` that added USD + EUR +
    GBP as if they were one currency.

    **No production caller streams rows through this any more.** The four
    per-vendor surfaces (CFO concentration tile, its drill-through, the
    `vendor_spend` CSV export, the emailed scheduled report) go through
    `vendor_spend_grouped_select` + `vendor_rollup_from_grouped_rows`, which
    apply the identical rule inside a `GROUP BY`. This row-at-a-time version is
    kept as the readable statement of that rule and as the reference the
    grouped path is equivalence-tested against. `tests/test_analytics_rollup_sql.py`
    holds both that equivalence and an AST scan that fails if a new call site
    under `app/` reintroduces the fold.

    Returns entries sorted by (converted amount DESC, vendor name ASC) — ready
    to feed straight into `analytics.compute_supplier_concentration` or a CSV
    writer.
    """
    by_vendor: dict[tuple[str, str | None], list[dict]] = {}
    for r in rows:
        by_vendor.setdefault((r["vendor"], r.get("vendor_id")), []).append(r)

    entries = []
    for (vendor, vendor_id), vendor_rows in by_vendor.items():
        rollup = rollup_to_reporting_currency(vendor_rows, reporting_currency=reporting_currency)
        entries.append(
            VendorSpendEntry(
                vendor=vendor,
                amount=rollup.total_reporting_amount,
                invoice_count=rollup.total_count,
                # The unknown-currency group has no code to list; it is
                # counted in `unconverted_count` instead.
                currencies=sorted({e.currency for e in rollup.by_currency if e.currency}),
                unconverted_count=rollup.unconverted_count,
                vendor_id=vendor_id,
            )
        )
    entries.sort(key=_vendor_sort_key)
    return entries


def _vendor_sort_key(entry: VendorSpendEntry) -> tuple[Decimal, str]:
    """Order vendor entries by (converted total DESC, vendor name ASC).

    The name tiebreak is not cosmetic. Sorting on the total alone leaves equal-
    spend vendors in whatever order they were accumulated, so which of two took
    the last slot of a `[:10]` / `[:limit]` cut could differ between two
    identical requests. Same rule the dashboard's top-vendor tile adopted in
    `docs/decisions.md` §103, so the two surfaces break ties alike.

    ``or ""`` because this is a public helper over caller-supplied dicts: every
    real caller filters `vendor_name IS NOT NULL` first, but a `None` slipping
    through would make the tuple uncomparable and raise `TypeError` out of a
    sort the caller never sees.
    """
    return (-entry.amount, entry.vendor or "")


def vendor_rollup_from_grouped_rows(
    groups: list[dict],
    *,
    reporting_currency: str,
) -> list[VendorSpendEntry]:
    """Same result as `vendor_rollup_to_reporting_currency`, but from rows the
    DB has already aggregated per ``(vendor, currency)`` — the per-vendor
    counterpart to `rollup_from_grouped_rows`, and the reason no caller has to
    stream a period's invoices into Python to group them.

    Each group dict carries what `vendor_spend_grouped_select` selects:
        {"vendor": str, "currency": str, "original_amount": Decimal,
         "reporting_amount": Decimal, "count": int, "unconverted_count": int}

    The reduction here is over ``vendors x currencies`` rows, not invoices, so
    it stays flat as the invoice table grows. Equivalence with the row-at-a-time
    path is pinned by `tests/test_analytics_rollup_sql.py`.
    """
    by_vendor: dict[tuple[str, str | None], list[dict]] = {}
    for g in groups:
        vendor_id = g.get("vendor_id")
        key = (g["vendor"] or "", str(vendor_id) if vendor_id is not None else None)
        by_vendor.setdefault(key, []).append(g)

    entries = []
    for (vendor, vendor_id), vendor_groups in by_vendor.items():
        rollup = rollup_from_grouped_rows(vendor_groups, reporting_currency=reporting_currency)
        entries.append(
            VendorSpendEntry(
                vendor=vendor,
                amount=rollup.total_reporting_amount,
                invoice_count=rollup.total_count,
                # The unknown-currency group has no code to list; it is
                # counted in `unconverted_count` instead.
                currencies=sorted({e.currency for e in rollup.by_currency if e.currency}),
                unconverted_count=rollup.unconverted_count,
                vendor_id=vendor_id,
            )
        )
    entries.sort(key=_vendor_sort_key)
    return entries


def invoice_currency_rollup_select(*, reporting_currency: str):
    """The per-currency `GROUP BY` behind every whole-population invoice rollup.

    Selects exactly the five columns `rollup_from_grouped_rows` consumes, over
    the shared `invoice_reporting_amount_sql` rule. Callers add their own
    population with `.where(...)` and their own entity scope — the grouping and
    the conversion are what must not be respelled per surface.

    Use it instead of selecting four columns of every invoice and folding them
    through `rollup_to_reporting_currency`: that fold is a synchronous per-row
    loop inside an `async def` whose cost grows with the invoice table, and on
    the `/analytics/by-entity` path it ran once per entity.
    """
    from app.models.invoice import Invoice

    rep = invoice_reporting_amount_sql(
        reporting_currency=reporting_currency,
        amount=Invoice.amount,
        currency=Invoice.currency,
        persisted_reporting_amount=Invoice.reporting_amount,
        persisted_reporting_currency=Invoice.reporting_currency,
    )
    return select(
        rep.currency_key.label("currency"),
        func.coalesce(func.sum(Invoice.amount), 0).label("original_amount"),
        func.coalesce(func.sum(rep.amount), 0).label("reporting_amount"),
        func.count().label("count"),
        func.coalesce(func.sum(rep.unconverted), 0).label("unconverted_count"),
    ).group_by(rep.currency_key)


def vendor_currency_rollup_select(*, reporting_currency: str, include_vendor_id: bool = False):
    """The per-``(vendor, currency)`` `GROUP BY` behind every per-vendor rollup.

    The sibling of `invoice_currency_rollup_select`, one grouping level finer.
    It states no population — the caller adds its own `.where(...)` and entity
    scope — because the four AP spend surfaces and the assistant's
    `get_vendor_spend` tool answer deliberately different questions ("spend,
    excluding rejected" vs "committed spend"). What must NOT be respelled per
    surface is the grouping and the conversion, and that is what lives here.

    ``include_vendor_id`` adds `vendors.id` to the key. Two distinct vendor
    records can share a `vendor_name` — an unmatched extraction beside a
    verified master record — so a surface that links its rows must group by the
    id or it silently merges two suppliers; a surface that only labels them
    groups by name, which is what makes its top-N read as one row per supplier
    name. `vendor_rollup_from_grouped_rows` reduces either shape.

    Selects exactly the columns that reducer consumes, plus the key.
    """
    from app.models.invoice import Invoice

    rep = invoice_reporting_amount_sql(
        reporting_currency=reporting_currency,
        amount=Invoice.amount,
        currency=Invoice.currency,
        persisted_reporting_amount=Invoice.reporting_amount,
        persisted_reporting_currency=Invoice.reporting_currency,
    )
    key_columns = [Invoice.vendor_name.label("vendor")]
    if include_vendor_id:
        key_columns.append(Invoice.vendor_id.label("vendor_id"))
    return select(
        *key_columns,
        rep.currency_key.label("currency"),
        func.coalesce(func.sum(Invoice.amount), 0).label("original_amount"),
        func.coalesce(func.sum(rep.amount), 0).label("reporting_amount"),
        func.count().label("count"),
        func.coalesce(func.sum(rep.unconverted), 0).label("unconverted_count"),
    ).group_by(
        *(c.element if hasattr(c, "element") else c for c in key_columns),
        rep.currency_key,
    )


def vendor_spend_grouped_select(
    *,
    reporting_currency: str,
    period_start: date,
    entity_id: uuid.UUID | None = None,
):
    """The ONE query every per-vendor AP spend surface runs.

    Four call sites — the CFO supplier-concentration tile, its drill-through,
    the `vendor_spend` CSV export and the emailed scheduled report — each
    selected five columns of every invoice in the period and folded them in
    Python through `vendor_rollup_to_reporting_currency`: a synchronous
    per-row loop inside an `async def`, growing with the invoice table, the
    shape `docs/decisions.md` §103 removed from the dashboard's own tile.

    This groups in SQL instead, through `invoice_reporting_amount_sql` so the
    conversion rule has one owner and a vendor's total is built by exactly the
    rule the whole-book rollup uses. It returns **every** vendor, deliberately
    un-`LIMIT`ed: `analytics.compute_supplier_concentration` derives its
    denominator from what it is handed and takes its own top-10/top-50 cuts, so
    a pre-sliced list turns `total_spend` into that slice's subtotal and
    inflates every share. Slice for display *after* rolling up.

    Grouping by ``(vendor, currency)`` rather than vendor alone is what keeps
    `VendorSpendEntry.currencies` (the CSV's `currencies` column) and
    `unconverted_count` derivable without a second query; the extra rows are
    vendors x currencies, not invoices.

    Population: the period, a non-empty vendor name, and not `rejected` —
    rejected invoices were never real spend, and every one of the four sites
    must agree on this or a drill-through disagrees with the tile it was
    clicked from.
    """
    from app.models.invoice import Invoice, InvoiceStatus
    from app.tenant import apply_entity_scope

    stmt = vendor_currency_rollup_select(reporting_currency=reporting_currency).where(
        Invoice.invoice_date >= period_start,
        Invoice.vendor_name.isnot(None),
        Invoice.vendor_name != "",
        Invoice.status != InvoiceStatus.rejected.value,
    )
    return apply_entity_scope(stmt, Invoice, entity_id)


def rollup_from_grouped_rows(
    groups: list[dict],
    *,
    reporting_currency: str,
) -> ReportingRollup:
    """Same result as `rollup_to_reporting_currency`, but from rows the DB has
    already aggregated per currency — so an aggregate caller (the dashboard)
    doesn't have to stream every invoice into Python just to sum it.

    Each group dict carries the per-currency SUM/COUNT the DB computed:
        {"currency": str, "original_amount": Decimal, "reporting_amount": Decimal,
         "count": int, "unconverted_count": int}
    where `reporting_amount` already applied the per-row rule (locked
    `reporting_amount` when it matches the target currency, else face `amount`)
    and `unconverted_count` counted the foreign rows that fell back to face
    value — i.e. the CASE expressions in the query mirror
    `reporting_amount_for_row`.

    Each bucket's `reporting_amount`, and the total of those, is rounded onto
    the reporting currency's grid (`_on_grid`: the fils for a KWD reporting
    currency, the cent for every other), and its `original_amount` onto the
    bucket's own currency's. The row-at-a-time fold adds the same unrounded
    values and rounds at the same two points, so the two agree for every
    input, a three-decimal row beside a cent reporting currency included
    (decisions §840).
    """
    tgt = reporting_currency.upper()
    by_currency = [
        CurrencyBreakdownEntry(
            currency=(cur := _row_currency(g["currency"])),
            original_amount=_on_grid(Decimal(str(g["original_amount"] or 0)), cur),
            reporting_amount=_on_grid(Decimal(str(g["reporting_amount"] or 0)), tgt),
            count=int(g["count"] or 0),
            unconverted_count=int(g["unconverted_count"] or 0),
        )
        for g in groups
    ]
    # Ties break on the code, so the fold and the grouped reducer agree on
    # order as well as on figures once two buckets round to the same value.
    by_currency.sort(key=lambda e: e.currency or "")
    by_currency.sort(key=lambda e: e.reporting_amount, reverse=True)
    return ReportingRollup(
        reporting_currency=tgt,
        total_reporting_amount=_on_grid(
            sum((e.reporting_amount for e in by_currency), Decimal("0")), tgt
        ),
        total_count=sum(e.count for e in by_currency),
        unconverted_count=sum(e.unconverted_count for e in by_currency),
        by_currency=by_currency,
    )


@dataclass(frozen=True)
class UnrealizedFXEntry:
    currency: str
    open_original_amount: Decimal
    booked_reporting_amount: Decimal  # at the locked rate when materialized
    current_reporting_amount: Decimal  # at today's rate
    unrealized_gain_loss: Decimal  # booked - current (gain when liability shrank)
    #: Open invoices in this currency carrying no usable reporting lock. They
    #: are EXCLUDED from every figure above — see `compute_unrealized_fx_gain_loss`.
    unconverted_count: int = 0


@dataclass(frozen=True)
class UnrealizedFXResult:
    reporting_currency: str
    total_unrealized_gain_loss: Decimal
    by_currency: list[UnrealizedFXEntry]
    #: Open foreign invoices left out of the exposure entirely because no rate
    #: was ever locked on them (`decisions §35`).
    unconverted_count: int = 0


async def compute_unrealized_fx_gain_loss(
    open_invoices: list[dict],
    *,
    reporting_currency: str,
    fx_adapter: FXAdapter,
) -> UnrealizedFXResult:
    """Unrealized FX gain/loss on open (unsettled) foreign-currency invoices.

    For each foreign-currency open invoice we hold a liability booked at the
    rate locked when its reporting amount was materialized. The mark-to-market
    value is that same original-currency amount converted at *today's* rate. The
    difference is unrealized — it becomes realized only when the invoice is paid
    (which is what `international_payments.realized_fx_gain_loss_for_settlement`
    measures, on the settlement audit row). This
    is the reporting-layer companion: same sign convention (a positive number is
    a gain — the liability in reporting terms shrank since booking).

    Each row dict: {"amount": Decimal, "currency": str,
                    "reporting_amount": Decimal | None,
                    "reporting_currency": str | None}.

    Same-currency invoices carry no FX exposure and are skipped. One FX call per
    distinct foreign currency (today's rate), not per row.

    **A row with no usable reporting lock is EXCLUDED and counted**, never
    booked at face value — `decisions §35`. The booked leg is what the row was
    recorded at in the reporting currency; `reporting_amount_for_row`'s
    face-value fallback returns the amount in the row's OWN currency, which is
    right for a spend rollup (an approximate total with a caveat beats a blank
    panel) and wrong here, because the mark-to-market leg then converts the same
    original amount at today's rate and the arithmetic reports the *conversion
    itself* as a gain or loss. A single EUR 1 000 invoice whose materialization
    failed once produced an $87 unrealized LOSS on an exposure that never moved.
    `invoice_warnings._refresh_reporting_amount` is best-effort and documents
    leaving the fields NULL on an FX blip, and the `/cfo` query applies no
    `IS NOT NULL` filter, so this is a live path rather than a theoretical one.
    """
    tgt = reporting_currency.upper()

    # Group open foreign exposure by currency.
    by_cur: dict[str, dict] = {}
    unknown_currency = 0
    for inv in open_invoices:
        cur = _row_currency(inv.get("currency"))
        if cur is None:
            # No known currency: no pair to mark to market and no booked
            # figure (decisions §473). Counted, never valued.
            unknown_currency += 1
            continue
        if cur == tgt:
            continue
        amount = Decimal(str(inv.get("amount") or 0))
        rep_amt, unconverted = reporting_amount_for_row(
            amount=amount,
            currency=cur,
            reporting_currency=tgt,
            persisted_reporting_currency=inv.get("reporting_currency"),
            persisted_reporting_amount=inv.get("reporting_amount"),
        )
        b = by_cur.setdefault(
            cur,
            {"open_original": Decimal("0"), "booked_reporting": Decimal("0"), "unconverted": 0},
        )
        if unconverted:
            # No booked reporting figure exists for this row, so it can be on
            # NEITHER side of the comparison. Counted so the omission is visible.
            b["unconverted"] += 1
            continue
        b["open_original"] += amount
        b["booked_reporting"] += rep_amt

    entries: list[UnrealizedFXEntry] = []
    total = Decimal("0")
    unconverted_total = unknown_currency
    for cur, b in by_cur.items():
        unconverted_total += b["unconverted"]
        if b["open_original"] == 0 and b["booked_reporting"] == 0:
            # Every open row in this currency is unconverted. There is no
            # exposure to mark, and no rate to fetch — but the currency still
            # appears, carrying its count, rather than vanishing from the report.
            entries.append(
                UnrealizedFXEntry(
                    currency=cur,
                    open_original_amount=Decimal("0.00"),
                    booked_reporting_amount=Decimal("0.00"),
                    current_reporting_amount=Decimal("0.00"),
                    unrealized_gain_loss=Decimal("0.00"),
                    unconverted_count=b["unconverted"],
                )
            )
            continue
        fx = await fx_adapter.get_rate(cur, tgt)
        if fx.rate <= 0:
            raise ValueError(f"FX provider returned non-positive rate for {cur}->{tgt}: {fx.rate}")
        current_reporting = _quantize_money(b["open_original"] * fx.rate, tgt)
        booked = _quantize_money(b["booked_reporting"], tgt)
        gain_loss = _quantize_money(booked - current_reporting, tgt)
        total += gain_loss
        entries.append(
            UnrealizedFXEntry(
                currency=cur,
                open_original_amount=_on_grid(b["open_original"], cur),
                booked_reporting_amount=booked,
                current_reporting_amount=current_reporting,
                unrealized_gain_loss=gain_loss,
                unconverted_count=b["unconverted"],
            )
        )

    entries.sort(key=lambda e: abs(e.unrealized_gain_loss), reverse=True)
    return UnrealizedFXResult(
        reporting_currency=tgt,
        total_unrealized_gain_loss=_quantize_money(total, tgt),
        by_currency=entries,
        unconverted_count=unconverted_total,
    )

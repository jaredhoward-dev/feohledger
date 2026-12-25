"""Reporting-currency conversion service + aggregate rollups.

Covers the multi-currency reporting layer that sits ON TOP of the existing
payment-level FX (international_payments). Pins:

  resolve_reporting_currency
    - explicit settings.reporting_currency wins
    - falls back to payments.home_currency, then invoice_defaults.currency,
      then the platform default
    - always uppercased; empty degrades to the next rung, a set malformed rung answers "" (§473)

  convert_amount
    - same currency → rate 1, no adapter call, exact
    - cross currency → amount * rate, quantized 2dp
    - non-positive provider rate → ValueError (no silent zero)

  materialize_reporting_amount
    - locks reporting_* onto a row, rate persisted
    - idempotent: a second call with the same reporting currency is a no-op
    - re-materializes when the reporting currency changes
    - never recomputes an already-locked row (historical stability)

  rollup_to_reporting_currency
    - sums rate-locked reporting_amount where present
    - same-currency rows convert 1:1
    - foreign rows with no lock fall back to face value + flagged unconverted
    - per-currency breakdown

  compute_unrealized_fx_gain_loss
    - gain when the open foreign liability is worth less at today's rate
    - loss when it's worth more
    - same-currency invoices contribute nothing
    - one FX call per distinct currency

The mock FX adapter is fed pinned rates so all arithmetic is deterministic.
"""

from __future__ import annotations

from datetime import UTC, datetime
from decimal import ROUND_HALF_UP, Decimal
from types import SimpleNamespace

import pytest

from app.services.currency_conversion import (
    ReportingRate,
    clear_lock_for_another_currency,
    compute_unrealized_fx_gain_loss,
    convert_amount,
    materialize_reporting_amount,
    reporting_amount_for_row,
    reporting_rate_pair,
    resolve_reporting_currency,
    rollup_from_grouped_rows,
    rollup_to_reporting_currency,
    vendor_rollup_to_reporting_currency,
)
from app.services.fx_adapters.mock_adapter import MockFXAdapter

# ---------------------------------------------------------------------------
# resolve_reporting_currency
# ---------------------------------------------------------------------------


def test_resolve_explicit_reporting_currency_wins():
    assert (
        resolve_reporting_currency(
            {
                "reporting_currency": "gbp",
                "payments": {"home_currency": "USD"},
                "invoice_defaults": {"currency": "EUR"},
            }
        )
        == "GBP"
    )


def test_resolve_falls_back_to_home_currency():
    assert resolve_reporting_currency({"payments": {"home_currency": "eur"}}) == "EUR"


def test_resolve_falls_back_to_invoice_defaults_currency():
    assert resolve_reporting_currency({"invoice_defaults": {"currency": "cad"}}) == "CAD"


def test_resolve_defaults_to_platform_default_when_unset():
    # The platform default is "USD" (config.reporting_currency_default).
    assert resolve_reporting_currency({}) == "USD"
    assert resolve_reporting_currency(None) == "USD"


def test_resolve_ignores_blank_values():
    assert resolve_reporting_currency({"reporting_currency": "   ", "payments": {}}) == "USD"


# ---------------------------------------------------------------------------
# convert_amount
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_convert_same_currency_is_rate_one_no_adapter_call():
    fx = MockFXAdapter()
    fx.get_rate = _exploding_get_rate()
    out = await convert_amount(
        amount=Decimal("1234.56"),
        source_currency="USD",
        reporting_currency="USD",
        fx_adapter=fx,
    )
    assert out.fx_rate == Decimal("1")
    assert out.amount == Decimal("1234.56")


@pytest.mark.asyncio
async def test_convert_cross_currency_applies_rate():
    # EUR->USD: mock USD->EUR=0.92, so EUR->USD = 1/0.92 ≈ 1.08695652.
    fx = MockFXAdapter({"mock_rates": {"EUR": "0.92"}})
    out = await convert_amount(
        amount=Decimal("1000.00"),
        source_currency="EUR",
        reporting_currency="USD",
        fx_adapter=fx,
    )
    # 1000 * (1/0.92) = 1086.9565… → 1086.96
    assert out.amount == Decimal("1086.96")
    assert out.source_currency == "EUR"
    assert out.reporting_currency == "USD"


@pytest.mark.asyncio
async def test_convert_refuses_non_positive_rate():
    fx = MockFXAdapter()
    fx.get_rate = _fixed_rate(Decimal("0"))
    with pytest.raises(ValueError, match="non-positive"):
        await convert_amount(
            amount=Decimal("100"),
            source_currency="EUR",
            reporting_currency="USD",
            fx_adapter=fx,
        )


# ---------------------------------------------------------------------------
# materialize_reporting_amount
# ---------------------------------------------------------------------------


def _invoice_row(*, amount=Decimal("1000.00"), currency="EUR"):
    return SimpleNamespace(
        amount=amount,
        currency=currency,
        reporting_currency=None,
        reporting_amount=None,
        reporting_fx_rate=None,
        reporting_source_currency=None,
        reporting_fx_locked_at=None,
    )


@pytest.mark.asyncio
async def test_materialize_locks_rate_onto_row():
    fx = MockFXAdapter({"mock_rates": {"EUR": "0.92"}})
    inv = _invoice_row()
    changed = await materialize_reporting_amount(inv, reporting_currency="USD", fx_adapter=fx)
    assert changed is True
    assert inv.reporting_currency == "USD"
    assert inv.reporting_amount == Decimal("1086.96")
    # The mock adapter returns the cross-rate quantized to the column's 8dp
    # (1/0.92 → 1.08695652), which is persisted as is. We assert the exact
    # rate the adapter handed us rather than the full-precision quotient.
    assert inv.reporting_fx_rate == Decimal("1.08695652")
    assert inv.reporting_fx_locked_at is not None


@pytest.mark.asyncio
async def test_materialize_is_idempotent_for_same_currency_and_does_not_refetch():
    fx = MockFXAdapter({"mock_rates": {"EUR": "0.92"}})
    inv = _invoice_row()
    await materialize_reporting_amount(inv, reporting_currency="USD", fx_adapter=fx)
    locked_at = inv.reporting_fx_locked_at
    locked_amount = inv.reporting_amount

    # Market moves, but a second materialize for the SAME reporting currency
    # must NOT refetch — historical stability.
    fx2 = MockFXAdapter({"mock_rates": {"EUR": "0.80"}})
    fx2.get_rate = _exploding_get_rate()
    changed = await materialize_reporting_amount(inv, reporting_currency="USD", fx_adapter=fx2)
    assert changed is False
    assert inv.reporting_amount == locked_amount
    assert inv.reporting_fx_locked_at == locked_at


@pytest.mark.asyncio
async def test_materialize_refetches_when_reporting_currency_changes():
    fx = MockFXAdapter({"mock_rates": {"EUR": "0.92", "GBP": "0.79"}})
    inv = _invoice_row()
    await materialize_reporting_amount(inv, reporting_currency="USD", fx_adapter=fx)
    # Org switches reporting currency to GBP → must re-lock.
    changed = await materialize_reporting_amount(inv, reporting_currency="GBP", fx_adapter=fx)
    assert changed is True
    assert inv.reporting_currency == "GBP"
    # EUR->GBP = 0.79/0.92 ≈ 0.85869565; 1000 * that = 858.70
    assert inv.reporting_amount == Decimal("858.70")


@pytest.mark.asyncio
async def test_materialize_same_currency_invoice_locks_rate_one():
    fx = MockFXAdapter()
    fx.get_rate = _exploding_get_rate()
    inv = _invoice_row(currency="USD")
    changed = await materialize_reporting_amount(inv, reporting_currency="USD", fx_adapter=fx)
    assert changed is True
    assert inv.reporting_amount == Decimal("1000.00")
    assert inv.reporting_fx_rate == Decimal("1").quantize(Decimal("0.00000001"))


# --- the persisted lock must keep describing the row it was locked onto -----
# `amount` and `currency` are both editable on PATCH /api/invoices/{id} right up
# to approval, and `refresh_warnings` re-runs this function afterwards. Before
# these, the lock survived any edit untouched and the rollup reported the stale
# figure as CONVERTED (unconverted=False) — a corrected invoice never reached
# the dashboard / CFO reporting totals.


@pytest.mark.asyncio
async def test_materialize_rescales_at_the_locked_rate_when_the_amount_is_corrected():
    fx = MockFXAdapter({"mock_rates": {"EUR": "0.92"}})
    inv = _invoice_row()
    await materialize_reporting_amount(inv, reporting_currency="USD", fx_adapter=fx)
    locked_rate = inv.reporting_fx_rate
    locked_at = inv.reporting_fx_locked_at

    # AP corrects a mis-extracted amount. No FX call is legitimate here — the
    # liability was accrued at the booking rate — so an exploding adapter must
    # not be reached.
    inv.amount = Decimal("5000.00")
    fx_dead = MockFXAdapter()
    fx_dead.get_rate = _exploding_get_rate()
    changed = await materialize_reporting_amount(inv, reporting_currency="USD", fx_adapter=fx_dead)

    assert changed is True
    # 5000 * 1.08695652 = 5434.7826 → ROUND_HALF_UP → 5434.78
    assert inv.reporting_amount == Decimal("5434.78")
    assert inv.reporting_fx_rate == locked_rate  # historical rate preserved
    assert inv.reporting_fx_locked_at == locked_at


@pytest.mark.asyncio
async def test_materialize_rollup_sees_the_corrected_amount_as_converted():
    fx = MockFXAdapter({"mock_rates": {"EUR": "0.92"}})
    inv = _invoice_row()
    await materialize_reporting_amount(inv, reporting_currency="USD", fx_adapter=fx)
    inv.amount = Decimal("5000.00")
    await materialize_reporting_amount(inv, reporting_currency="USD", fx_adapter=fx)

    rollup = rollup_to_reporting_currency(
        [
            {
                "amount": inv.amount,
                "currency": inv.currency,
                "reporting_amount": inv.reporting_amount,
                "reporting_currency": inv.reporting_currency,
            }
        ],
        reporting_currency="USD",
    )
    # EUR -> USD at the mock's 0.92 USD -> EUR: 1 / 0.92 = 1.0869565217…, held
    # at 8 dp as 1.08695652 (decisions §622). 5000.00 x 1.08695652 =
    # 5434.7826 -> 5434.78, which is also 5000 / 0.92 = 5434.7826… exactly
    # rounded. The old 5434.79 came from the 6 dp rate 1.086957 (5434.785,
    # rounded half-up): a cent of rounding error the wider rate removes.
    assert rollup.total_reporting_amount == Decimal("5434.78")
    assert rollup.unconverted_count == 0


@pytest.mark.asyncio
async def test_materialize_refetches_when_the_invoice_currency_leaves_the_reporting_currency():
    fx = MockFXAdapter({"mock_rates": {"EUR": "0.92"}})
    inv = _invoice_row(currency="USD")
    await materialize_reporting_amount(inv, reporting_currency="USD", fx_adapter=fx)
    assert inv.reporting_fx_rate == Decimal("1").quantize(Decimal("0.00000001"))

    # Currency corrected USD -> EUR: the persisted rate of 1 no longer
    # describes the pair, so a fresh rate is required.
    inv.currency = "EUR"
    changed = await materialize_reporting_amount(inv, reporting_currency="USD", fx_adapter=fx)
    assert changed is True
    assert inv.reporting_amount == Decimal("1086.96")
    assert inv.reporting_fx_rate != Decimal("1")


@pytest.mark.asyncio
async def test_materialize_refetches_when_the_invoice_currency_becomes_the_reporting_currency():
    fx = MockFXAdapter({"mock_rates": {"EUR": "0.92"}})
    inv = _invoice_row()  # EUR
    await materialize_reporting_amount(inv, reporting_currency="USD", fx_adapter=fx)
    assert inv.reporting_amount == Decimal("1086.96")

    inv.currency = "USD"
    changed = await materialize_reporting_amount(inv, reporting_currency="USD", fx_adapter=fx)
    assert changed is True
    assert inv.reporting_amount == Decimal("1000.00")
    assert inv.reporting_fx_rate == Decimal("1").quantize(Decimal("0.00000001"))


@pytest.mark.asyncio
async def test_materialize_persists_a_self_consistent_triple():
    """amount * reporting_fx_rate == reporting_amount, exactly."""
    fx = MockFXAdapter({"mock_rates": {"EUR": "0.92"}})
    inv = _invoice_row(amount=Decimal("1234.56"))
    await materialize_reporting_amount(inv, reporting_currency="USD", fx_adapter=fx)
    expected = (inv.amount * inv.reporting_fx_rate).quantize(
        Decimal("0.01"), rounding=ROUND_HALF_UP
    )
    assert inv.reporting_amount == expected


# ---------------------------------------------------------------------------
# reporting_amount_for_row
# ---------------------------------------------------------------------------


def test_row_uses_persisted_lock_when_currency_matches():
    amt, unconv = reporting_amount_for_row(
        amount=Decimal("1000.00"),
        currency="EUR",
        reporting_currency="USD",
        persisted_reporting_currency="USD",
        persisted_reporting_amount=Decimal("1086.96"),
    )
    assert amt == Decimal("1086.96")
    assert unconv is False


def test_row_same_currency_converts_one_to_one_without_lock():
    amt, unconv = reporting_amount_for_row(
        amount=Decimal("500.00"),
        currency="USD",
        reporting_currency="USD",
        persisted_reporting_currency=None,
        persisted_reporting_amount=None,
    )
    assert amt == Decimal("500.00")
    assert unconv is False


def test_row_foreign_without_lock_flagged_unconverted():
    amt, unconv = reporting_amount_for_row(
        amount=Decimal("1000.00"),
        currency="EUR",
        reporting_currency="USD",
        persisted_reporting_currency=None,
        persisted_reporting_amount=None,
    )
    assert amt == Decimal("1000.00")  # falls back to face value
    assert unconv is True


def test_row_stale_lock_for_different_currency_is_not_used():
    # Persisted lock is in GBP but org reports in USD → can't reuse it.
    amt, unconv = reporting_amount_for_row(
        amount=Decimal("1000.00"),
        currency="EUR",
        reporting_currency="USD",
        persisted_reporting_currency="GBP",
        persisted_reporting_amount=Decimal("858.70"),
    )
    assert unconv is True


# ---------------------------------------------------------------------------
# rollup_to_reporting_currency
# ---------------------------------------------------------------------------


def test_rollup_mixes_locked_and_same_currency_rows():
    rows = [
        # USD invoice, no lock needed
        {
            "amount": Decimal("1000.00"),
            "currency": "USD",
            "reporting_amount": None,
            "reporting_currency": None,
        },
        # EUR invoice with a locked USD reporting amount
        {
            "amount": Decimal("1000.00"),
            "currency": "EUR",
            "reporting_amount": Decimal("1086.96"),
            "reporting_currency": "USD",
        },
    ]
    rollup = rollup_to_reporting_currency(rows, reporting_currency="USD")
    assert rollup.reporting_currency == "USD"
    assert rollup.total_reporting_amount == Decimal("2086.96")
    assert rollup.total_count == 2
    assert rollup.unconverted_count == 0
    currencies = {e.currency: e for e in rollup.by_currency}
    assert currencies["USD"].reporting_amount == Decimal("1000.00")
    assert currencies["EUR"].reporting_amount == Decimal("1086.96")


def test_rollup_flags_foreign_rows_without_lock():
    rows = [
        {
            "amount": Decimal("500.00"),
            "currency": "USD",
            "reporting_amount": None,
            "reporting_currency": None,
        },
        {
            "amount": Decimal("300.00"),
            "currency": "GBP",
            "reporting_amount": None,
            "reporting_currency": None,
        },  # no lock
    ]
    rollup = rollup_to_reporting_currency(rows, reporting_currency="USD")
    assert rollup.unconverted_count == 1
    # GBP falls through at face value.
    assert rollup.total_reporting_amount == Decimal("800.00")
    gbp = next(e for e in rollup.by_currency if e.currency == "GBP")
    assert gbp.unconverted_count == 1


def test_rollup_empty_is_zero_snapshot():
    rollup = rollup_to_reporting_currency([], reporting_currency="EUR")
    assert rollup.total_reporting_amount == Decimal("0.00")
    assert rollup.total_count == 0
    assert rollup.by_currency == []


# ---------------------------------------------------------------------------
# rollup_from_grouped_rows — the aggregate (DB-side GROUP BY) path used by the
# dashboard must produce the EXACT same ReportingRollup as the row-at-a-time
# path. This pins the equivalence the dashboard perf fix relies on.
# ---------------------------------------------------------------------------


def _group_like_sql(rows: list[dict], *, reporting_currency: str) -> list[dict]:
    """Reduce per-row dicts to per-currency group dicts exactly the way the
    dashboard's SQL GROUP BY does (the CASE expressions mirror
    `reporting_amount_for_row`), so the two rollup entry points can be compared
    on identical inputs."""
    tgt = reporting_currency.upper()
    groups: dict[str, dict] = {}
    for r in rows:
        amount = Decimal(str(r["amount"]))
        cur = (r["currency"] or tgt).upper()
        rep_cur = r["reporting_currency"]
        rep_amt = r["reporting_amount"]
        locked = rep_amt is not None and rep_cur is not None and rep_cur.upper() == tgt
        g = groups.setdefault(
            cur,
            {
                "currency": cur,
                "original_amount": Decimal("0"),
                "reporting_amount": Decimal("0"),
                "count": 0,
                "unconverted_count": 0,
            },
        )
        g["original_amount"] += amount
        g["reporting_amount"] += Decimal(str(rep_amt)) if locked else amount
        g["count"] += 1
        if not locked and cur != tgt:
            g["unconverted_count"] += 1
    return list(groups.values())


def test_rollup_from_grouped_matches_row_path():
    def _row(amount, currency, rep_amt=None, rep_cur=None):
        return {
            "amount": Decimal(amount),
            "currency": currency,
            "reporting_amount": Decimal(rep_amt) if rep_amt is not None else None,
            "reporting_currency": rep_cur,
        }

    rows = [
        _row("1000.00", "USD"),  # same-currency, no lock
        _row("250.50", "USD"),  # second USD row → exercises per-currency grouping
        _row("1000.00", "EUR", "1086.96", "USD"),  # locked to USD
        _row("400.00", "EUR", "435.00", "USD"),  # second locked EUR row
        _row("300.00", "GBP"),  # foreign, no lock → unconverted
        _row("99.00", "CHF", "120.00", "EUR"),  # stale lock (wrong ccy) → face + unconverted
    ]
    row_based = rollup_to_reporting_currency(rows, reporting_currency="USD")
    grouped = rollup_from_grouped_rows(
        _group_like_sql(rows, reporting_currency="USD"), reporting_currency="USD"
    )
    assert grouped == row_based


def test_rollup_from_grouped_empty_is_zero_snapshot():
    grouped = rollup_from_grouped_rows([], reporting_currency="EUR")
    assert grouped == rollup_to_reporting_currency([], reporting_currency="EUR")


# ---------------------------------------------------------------------------
# vendor_rollup_to_reporting_currency — issue #127: a vendor billing in more
# than one currency was previously summed with a naive SQL SUM(amount),
# silently adding face values across currencies (e.g. 1000 USD + 1000 EUR =
# "2000"). Each vendor's rows must instead be converted into the reporting
# currency before summing.
# ---------------------------------------------------------------------------


def _vs_row(amount, currency, vendor="Acme Co", rep_amt=None, rep_cur=None):
    return {
        "vendor": vendor,
        "amount": Decimal(amount),
        "currency": currency,
        "reporting_amount": Decimal(rep_amt) if rep_amt is not None else None,
        "reporting_currency": rep_cur,
    }


def test_vendor_rollup_converts_mixed_currency_invoices_for_same_vendor():
    # Acme billed once in USD and once in EUR (locked to a real USD rate) —
    # the naive bug would report 1000.00 + 1000.00 = 2000.00 regardless of
    # the EUR row's true USD value.
    rows = [
        _vs_row("1000.00", "USD"),
        _vs_row("1000.00", "EUR", rep_amt="1086.96", rep_cur="USD"),
    ]
    entries = vendor_rollup_to_reporting_currency(rows, reporting_currency="USD")
    assert len(entries) == 1
    acme = entries[0]
    assert acme.vendor == "Acme Co"
    # Correctly converted total, not the naive face-value sum of 2000.00.
    assert acme.amount == Decimal("2086.96")
    assert acme.invoice_count == 2
    assert acme.currencies == ["EUR", "USD"]


def test_vendor_rollup_keeps_vendors_separate_and_sorts_by_amount_desc():
    rows = [
        _vs_row("500.00", "USD", vendor="Small Vendor"),
        _vs_row("1000.00", "USD", vendor="Big Vendor"),
        _vs_row("250.00", "USD", vendor="Big Vendor"),
    ]
    entries = vendor_rollup_to_reporting_currency(rows, reporting_currency="USD")
    assert [e.vendor for e in entries] == ["Big Vendor", "Small Vendor"]
    big = next(e for e in entries if e.vendor == "Big Vendor")
    assert big.amount == Decimal("1250.00")
    assert big.invoice_count == 2
    assert big.currencies == ["USD"]


def test_vendor_rollup_empty_is_empty_list():
    assert vendor_rollup_to_reporting_currency([], reporting_currency="USD") == []


# ---------------------------------------------------------------------------
# compute_unrealized_fx_gain_loss
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_unrealized_gain_when_foreign_liability_worth_less_today():
    # Booked a 1000 EUR invoice at EUR->USD = 1/0.90 = 1.1111 → $1111.11.
    # Today EUR weakened: EUR->USD = 1/0.92 = 1.0870 → mark-to-market $1086.96.
    # Liability shrank in USD terms → unrealized GAIN ≈ +24.15.
    inv = {
        "amount": Decimal("1000.00"),
        "currency": "EUR",
        "reporting_amount": Decimal("1111.11"),
        "reporting_currency": "USD",
    }
    fx = MockFXAdapter({"mock_rates": {"EUR": "0.92"}})
    result = await compute_unrealized_fx_gain_loss([inv], reporting_currency="USD", fx_adapter=fx)
    entry = result.by_currency[0]
    assert entry.currency == "EUR"
    assert entry.booked_reporting_amount == Decimal("1111.11")
    assert entry.current_reporting_amount == Decimal("1086.96")
    assert entry.unrealized_gain_loss == Decimal("24.15")
    assert result.total_unrealized_gain_loss == Decimal("24.15")


@pytest.mark.asyncio
async def test_unrealized_loss_when_foreign_liability_worth_more_today():
    # Booked at 1/0.90 = $1111.11; today EUR strengthened to 1/0.85 = $1176.47.
    # Liability grew → unrealized LOSS ≈ -65.36.
    inv = {
        "amount": Decimal("1000.00"),
        "currency": "EUR",
        "reporting_amount": Decimal("1111.11"),
        "reporting_currency": "USD",
    }
    fx = MockFXAdapter({"mock_rates": {"EUR": "0.85"}})
    result = await compute_unrealized_fx_gain_loss([inv], reporting_currency="USD", fx_adapter=fx)
    assert result.total_unrealized_gain_loss == Decimal("-65.36")


@pytest.mark.asyncio
async def test_unrealized_skips_same_currency_invoices():
    inv = {
        "amount": Decimal("1000.00"),
        "currency": "USD",
        "reporting_amount": Decimal("1000.00"),
        "reporting_currency": "USD",
    }
    fx = MockFXAdapter()
    fx.get_rate = _exploding_get_rate()  # must not be called
    result = await compute_unrealized_fx_gain_loss([inv], reporting_currency="USD", fx_adapter=fx)
    assert result.total_unrealized_gain_loss == Decimal("0.00")
    assert result.by_currency == []


@pytest.mark.asyncio
async def test_unrealized_one_fx_call_per_distinct_currency():
    calls: list[tuple[str, str]] = []

    fx = MockFXAdapter({"mock_rates": {"EUR": "0.92", "GBP": "0.79"}})
    real_get_rate = fx.get_rate

    async def _counting(src, tgt):
        calls.append((src, tgt))
        return await real_get_rate(src, tgt)

    fx.get_rate = _counting
    invs = [
        {
            "amount": Decimal("1000.00"),
            "currency": "EUR",
            "reporting_amount": Decimal("1111.11"),
            "reporting_currency": "USD",
        },
        {
            "amount": Decimal("500.00"),
            "currency": "EUR",
            "reporting_amount": Decimal("555.56"),
            "reporting_currency": "USD",
        },
        {
            "amount": Decimal("200.00"),
            "currency": "GBP",
            "reporting_amount": Decimal("253.16"),
            "reporting_currency": "USD",
        },
    ]
    await compute_unrealized_fx_gain_loss(invs, reporting_currency="USD", fx_adapter=fx)
    # Two EUR rows + one GBP row → exactly two FX calls (one per currency).
    assert sorted(calls) == [("EUR", "USD"), ("GBP", "USD")]


@pytest.mark.asyncio
async def test_unrealized_excludes_and_counts_a_row_with_no_locked_rate():
    """An open foreign invoice whose reporting materialization never succeeded
    has no booked figure, so it can be on NEITHER side of the comparison.

    `reporting_amount_for_row` falls back to the row's face value in its OWN
    currency — right for a spend rollup, wrong here: the mark-to-market leg
    converts the same original amount at today's rate, so the arithmetic
    reports the *conversion itself* as a gain or loss. Dropping the helper's
    `unconverted` flag made one EUR 1,000 invoice produce an $87 unrealized
    LOSS on an exposure that never moved. `decisions §35`.
    """
    inv = {
        "amount": Decimal("1000.00"),
        "currency": "EUR",
        "reporting_amount": None,
        "reporting_currency": None,
    }
    fx = MockFXAdapter({"mock_rates": {"EUR": "0.92"}})
    result = await compute_unrealized_fx_gain_loss([inv], reporting_currency="USD", fx_adapter=fx)
    assert result.total_unrealized_gain_loss == Decimal("0.00")
    assert result.unconverted_count == 1
    # The currency still appears, carrying its count — excluded, not vanished.
    entry = result.by_currency[0]
    assert entry.currency == "EUR"
    assert entry.unconverted_count == 1
    assert entry.open_original_amount == Decimal("0.00")
    assert entry.booked_reporting_amount == Decimal("0.00")
    assert entry.current_reporting_amount == Decimal("0.00")


@pytest.mark.asyncio
async def test_unrealized_mixes_converted_and_unconverted_rows_in_one_currency():
    """The converted rows still produce a real gain/loss; the unconverted one is
    left out of BOTH legs (not just the booked one) so the exposure stays
    internally consistent."""
    invs = [
        {
            "amount": Decimal("1000.00"),
            "currency": "EUR",
            "reporting_amount": Decimal("1111.11"),
            "reporting_currency": "USD",
        },
        {
            "amount": Decimal("9999.00"),
            "currency": "EUR",
            "reporting_amount": None,
            "reporting_currency": None,
        },
    ]
    fx = MockFXAdapter({"mock_rates": {"EUR": "0.92"}})
    result = await compute_unrealized_fx_gain_loss(invs, reporting_currency="USD", fx_adapter=fx)
    entry = result.by_currency[0]
    # Identical to the single-converted-row case — the 9,999 row changed nothing.
    assert entry.open_original_amount == Decimal("1000.00")
    assert entry.booked_reporting_amount == Decimal("1111.11")
    assert entry.current_reporting_amount == Decimal("1086.96")
    assert entry.unrealized_gain_loss == Decimal("24.15")
    assert result.total_unrealized_gain_loss == Decimal("24.15")
    assert result.unconverted_count == 1


@pytest.mark.asyncio
async def test_unrealized_makes_no_fx_call_for_a_wholly_unconverted_currency():
    """No exposure to mark means no rate to fetch — and an FX outage must not
    be what decides whether the omission is reported."""
    inv = {
        "amount": Decimal("1000.00"),
        "currency": "GBP",
        "reporting_amount": None,
        "reporting_currency": None,
    }
    fx = MockFXAdapter()
    fx.get_rate = _exploding_get_rate()  # must not be called
    result = await compute_unrealized_fx_gain_loss([inv], reporting_currency="USD", fx_adapter=fx)
    assert result.unconverted_count == 1
    assert result.total_unrealized_gain_loss == Decimal("0.00")


# ---------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------


def _exploding_get_rate():
    async def _boom(src, tgt):
        raise AssertionError(f"FX adapter must not be called ({src}->{tgt})")

    return _boom


def _fixed_rate(rate: Decimal):
    async def _rate(src, tgt):
        return SimpleNamespace(
            source=src, target=tgt, rate=rate, as_of=datetime.now(UTC), provider="mock"
        )

    return _rate


# ---------------------------------------------------------------------------
# The lock records WHICH currency its rate was for (migration 0086)
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_materialize_records_the_source_currency_of_the_locked_rate():
    fx = MockFXAdapter({"mock_rates": {"EUR": "0.92"}})
    inv = _invoice_row()  # EUR
    await materialize_reporting_amount(inv, reporting_currency="USD", fx_adapter=fx)
    assert inv.reporting_source_currency == "EUR"

    same = _invoice_row(currency="USD")
    await materialize_reporting_amount(same, reporting_currency="USD", fx_adapter=fx)
    assert same.reporting_source_currency == "USD"


@pytest.mark.asyncio
async def test_materialize_refetches_on_a_foreign_to_foreign_currency_correction():
    """EUR -> GBP on a USD-reporting org, amount unchanged.

    Neither pre-0086 check could see this: the figure still reconciles
    (`amount * rate == reporting_amount`) and the rate still has the *shape* of
    a cross-currency rate (not exactly 1). The row recorded the rate but not
    which currency it was for, so the stale EUR-derived figure kept being
    reported as a converted, trustworthy number for a GBP invoice.
    """
    fx = MockFXAdapter({"mock_rates": {"EUR": "0.92", "GBP": "0.79"}})
    inv = _invoice_row()  # EUR 1000.00
    await materialize_reporting_amount(inv, reporting_currency="USD", fx_adapter=fx)
    eur_figure = inv.reporting_amount
    eur_rate = inv.reporting_fx_rate
    assert eur_figure == Decimal("1086.96")

    inv.currency = "GBP"  # correction only — the amount did not move
    changed = await materialize_reporting_amount(inv, reporting_currency="USD", fx_adapter=fx)

    assert changed is True
    assert inv.reporting_source_currency == "GBP"
    assert inv.reporting_fx_rate != eur_rate
    assert inv.reporting_amount != eur_figure
    assert inv.reporting_amount == (inv.amount * inv.reporting_fx_rate).quantize(
        Decimal("0.01"), rounding=ROUND_HALF_UP
    )


@pytest.mark.asyncio
async def test_an_unchanged_foreign_row_is_still_an_idempotent_no_op():
    """The exact pair check must not make every read re-fetch."""
    fx = MockFXAdapter({"mock_rates": {"EUR": "0.92"}})
    inv = _invoice_row()
    await materialize_reporting_amount(inv, reporting_currency="USD", fx_adapter=fx)
    changed = await materialize_reporting_amount(inv, reporting_currency="USD", fx_adapter=fx)
    assert changed is False


@pytest.mark.asyncio
async def test_amount_correction_still_rescales_at_the_locked_rate():
    """The pair still matches, so no FX call — the liability was accrued at the
    rate in force when the invoice was booked."""
    fx = MockFXAdapter({"mock_rates": {"EUR": "0.92"}})
    inv = _invoice_row()
    await materialize_reporting_amount(inv, reporting_currency="USD", fx_adapter=fx)
    locked_rate = inv.reporting_fx_rate

    inv.amount = Decimal("2000.00")
    fx_dead = MockFXAdapter({"mock_rates": {"EUR": "0.92"}})
    fx_dead.get_rate = _fixed_rate(Decimal("0"))  # any FX call would raise
    changed = await materialize_reporting_amount(inv, reporting_currency="USD", fx_adapter=fx_dead)

    assert changed is True
    assert inv.reporting_fx_rate == locked_rate
    assert inv.reporting_amount == (Decimal("2000.00") * locked_rate).quantize(
        Decimal("0.01"), rounding=ROUND_HALF_UP
    )


@pytest.mark.asyncio
async def test_legacy_row_without_the_column_falls_back_to_the_shape_heuristic():
    """A row locked before migration 0086 has no `reporting_source_currency`.

    It keeps the old inferential check — which still catches an amount edit and
    a currency edit that crosses the reporting currency — rather than being
    treated as unlocked and re-fetched on every read.
    """
    fx = MockFXAdapter({"mock_rates": {"EUR": "0.92"}})
    inv = _invoice_row()
    await materialize_reporting_amount(inv, reporting_currency="USD", fx_adapter=fx)
    inv.reporting_source_currency = None  # simulate a pre-0086 lock

    changed = await materialize_reporting_amount(inv, reporting_currency="USD", fx_adapter=fx)
    assert changed is False  # unchanged row: still a no-op

    inv.currency = "USD"  # crosses the reporting currency — the heuristic sees it
    changed = await materialize_reporting_amount(inv, reporting_currency="USD", fx_adapter=fx)
    assert changed is True
    assert inv.reporting_source_currency == "USD"  # and the column is now filled


# ---------------------------------------------------------------------------
# An invoice with no known currency (decisions §473): never the reporting
# currency, never locked, always counted as unconverted.
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
@pytest.mark.parametrize("currency", [None, "", "   ", "US"])
async def test_materialize_never_locks_an_unknown_currency(currency):
    fx = MockFXAdapter({})
    inv = _invoice_row(currency=currency)
    changed = await materialize_reporting_amount(inv, reporting_currency="USD", fx_adapter=fx)
    assert changed is False
    assert inv.reporting_amount is None
    assert inv.reporting_currency is None
    assert inv.reporting_fx_rate is None


@pytest.mark.asyncio
async def test_materialize_clears_a_made_up_lock_on_an_unknown_currency():
    """A row locked 1:1 before §473 (the blank read as the reporting currency)
    loses that lock, so no rollup trusts it."""
    fx = MockFXAdapter({})
    inv = _invoice_row(currency=None)
    inv.reporting_currency = "USD"
    inv.reporting_amount = Decimal("1000.00")
    inv.reporting_fx_rate = Decimal("1")
    inv.reporting_source_currency = "USD"
    inv.reporting_fx_locked_at = datetime.now(UTC)
    changed = await materialize_reporting_amount(inv, reporting_currency="USD", fx_adapter=fx)
    assert changed is True
    assert (
        inv.reporting_currency,
        inv.reporting_amount,
        inv.reporting_fx_rate,
        inv.reporting_source_currency,
        inv.reporting_fx_locked_at,
    ) == (None, None, None, None, None)


def test_row_with_unknown_currency_is_unconverted_even_with_a_lock():
    amt, unconverted = reporting_amount_for_row(
        amount=Decimal("100.00"),
        currency=None,
        reporting_currency="USD",
        persisted_reporting_currency="USD",
        persisted_reporting_amount=Decimal("100.00"),
    )
    assert (amt, unconverted) == (Decimal("100.00"), True)


def test_rollup_puts_an_unknown_currency_row_in_its_own_unconverted_group():
    rollup = rollup_to_reporting_currency(
        [
            {"amount": Decimal("100.00"), "currency": "USD"},
            {
                "amount": Decimal("40.00"),
                "currency": None,
                "reporting_amount": Decimal("40.00"),
                "reporting_currency": "USD",
            },
        ],
        reporting_currency="USD",
    )
    assert rollup.unconverted_count == 1
    groups = {e.currency: e for e in rollup.by_currency}
    assert set(groups) == {"USD", None}
    assert groups["USD"].unconverted_count == 0
    assert groups[None].unconverted_count == 1
    assert groups[None].count == 1


def test_rollup_from_grouped_rows_keeps_the_unknown_group_unlabelled():
    rollup = rollup_from_grouped_rows(
        [
            {
                "currency": "USD",
                "original_amount": Decimal("100"),
                "reporting_amount": Decimal("100"),
                "count": 1,
                "unconverted_count": 0,
            },
            {
                "currency": None,
                "original_amount": Decimal("40"),
                "reporting_amount": Decimal("40"),
                "count": 1,
                "unconverted_count": 1,
            },
        ],
        reporting_currency="USD",
    )
    assert rollup.unconverted_count == 1
    assert {e.currency for e in rollup.by_currency} == {"USD", None}


@pytest.mark.asyncio
async def test_unrealized_counts_an_unknown_currency_row_without_valuing_it():
    fx = MockFXAdapter({"mock_rates": {"EUR": "0.92"}})
    result = await compute_unrealized_fx_gain_loss(
        [{"amount": Decimal("500.00"), "currency": None}],
        reporting_currency="USD",
        fx_adapter=fx,
    )
    assert result.unconverted_count == 1
    assert result.by_currency == []
    assert result.total_unrealized_gain_loss == Decimal("0.00")


# ---------------------------------------------------------------------------
# Decisions §840: a figure this module restates or sums is on the grid its
# currency's money is stored on (`minor_units.input_step`), not the fixed cent.
# A KWD reporting total keeps its fils; a cent or zero-decimal reporting
# currency reads byte-for-byte as it did.
# ---------------------------------------------------------------------------


def _rollup_row(amount, currency, rep_amt=None, rep_cur=None):
    return {
        "amount": Decimal(amount),
        "currency": currency,
        "reporting_amount": Decimal(rep_amt) if rep_amt is not None else None,
        "reporting_currency": rep_cur,
    }


def _printed(rollup):
    """Every money figure of a rollup as text, so a test pins the scale a
    response serializes and not only the value (`Decimal` equality ignores
    trailing zeros)."""
    return (
        str(rollup.total_reporting_amount),
        [(e.currency, str(e.original_amount), str(e.reporting_amount)) for e in rollup.by_currency],
    )


_KWD_BOOK = [
    _rollup_row("10.005", "KWD"),  # same currency, fils
    _rollup_row("0.125", "KWD"),
    _rollup_row("100.00", "USD", "30.755", "KWD"),  # locked to KWD at fils
    _rollup_row("50.00", "USD", "15.3775", "KWD"),  # a lock finer than the grid
    _rollup_row("7.50", "EUR"),  # foreign, no lock: face value, unconverted
]


def test_kwd_reporting_rollup_keeps_the_fils_on_both_paths():
    row_based = rollup_to_reporting_currency(_KWD_BOOK, reporting_currency="KWD")
    grouped = rollup_from_grouped_rows(
        _group_like_sql(_KWD_BOOK, reporting_currency="KWD"), reporting_currency="KWD"
    )
    assert _printed(grouped) == _printed(row_based)
    assert grouped == row_based
    # 30.755 + 15.3775 = 46.1325 -> 46.133 (half-up on the fils); on the cent
    # this bucket read 46.13 and the KWD bucket 10.13.
    assert _printed(grouped) == (
        "63.763",
        [("USD", "150.00", "46.133"), ("KWD", "10.130", "10.130"), ("EUR", "7.50", "7.500")],
    )
    assert grouped.unconverted_count == 1


@pytest.mark.parametrize("reporting_currency", ["BHD", "OMR", "JOD", "TND"])
def test_every_three_decimal_reporting_currency_totals_to_the_fils(reporting_currency):
    rows = [_rollup_row("1.005", reporting_currency), _rollup_row("2.001", reporting_currency)]
    for rollup in (
        rollup_to_reporting_currency(rows, reporting_currency=reporting_currency),
        rollup_from_grouped_rows(
            _group_like_sql(rows, reporting_currency=reporting_currency),
            reporting_currency=reporting_currency,
        ),
    ):
        assert str(rollup.total_reporting_amount) == "3.006"


@pytest.mark.parametrize("reporting_currency", ["USD", "EUR", "JPY"])
def test_a_cent_or_zero_decimal_reporting_rollup_prints_as_it_did(reporting_currency):
    """The cent grid for every currency that is not three-decimal, JPY
    included: its rows are stored and accepted at cents (decisions §823), so
    the total is not rounded to the whole yen."""
    rows = [
        _rollup_row("1000.00", reporting_currency),
        _rollup_row("250.5", reporting_currency),
        _rollup_row("400.00", "GBP", "435.25", reporting_currency),
        _rollup_row("300.00", "CHF"),
    ]
    row_based = rollup_to_reporting_currency(rows, reporting_currency=reporting_currency)
    grouped = rollup_from_grouped_rows(
        _group_like_sql(rows, reporting_currency=reporting_currency),
        reporting_currency=reporting_currency,
    )
    assert _printed(grouped) == _printed(row_based)
    assert _printed(grouped) == (
        "1985.75",
        [
            (reporting_currency, "1250.50", "1250.50"),
            ("GBP", "400.00", "435.25"),
            ("CHF", "300.00", "300.00"),
        ],
    )


def test_fils_rows_under_a_cent_reporting_currency_fold_as_the_grouped_path_does():
    """Unconverted dinar rows at face value beside a USD reporting currency.
    Rounding each row to the cent before adding (1.005 -> 1.01, twice) gave the
    fold 2.02 where the SQL sum gives 2.010 -> 2.01; both now add the exact
    rows and round the bucket once."""
    rows = [
        _rollup_row("1.005", "KWD"),
        _rollup_row("1.005", "KWD"),
        _rollup_row("0.004", "OMR"),
        _rollup_row("0.004", "OMR"),
        _rollup_row("20.00", "USD"),
    ]
    row_based = rollup_to_reporting_currency(rows, reporting_currency="USD")
    grouped = rollup_from_grouped_rows(
        _group_like_sql(rows, reporting_currency="USD"), reporting_currency="USD"
    )
    assert _printed(grouped) == _printed(row_based)
    assert _printed(grouped) == (
        "22.02",
        [("USD", "20.00", "20.00"), ("KWD", "2.010", "2.01"), ("OMR", "0.008", "0.01")],
    )


def test_vendor_rollup_amount_is_on_the_reporting_currency_grid():
    from app.services.currency_conversion import vendor_rollup_from_grouped_rows

    def _group(vendor, currency, original, reporting, unconverted=0):
        return {
            "vendor": vendor,
            "currency": currency,
            "original_amount": Decimal(original),
            "reporting_amount": Decimal(reporting),
            "count": 1,
            "unconverted_count": unconverted,
        }

    kwd = vendor_rollup_from_grouped_rows(
        [_group("Gulf Co", "KWD", "12.345", "12.345"), _group("Gulf Co", "USD", "10.00", "3.076")],
        reporting_currency="KWD",
    )
    assert [(e.vendor, str(e.amount)) for e in kwd] == [("Gulf Co", "15.421")]
    usd = vendor_rollup_from_grouped_rows(
        [_group("Acme", "USD", "12.5", "12.5")], reporting_currency="USD"
    )
    assert [(e.vendor, str(e.amount)) for e in usd] == [("Acme", "12.50")]


@pytest.mark.parametrize(
    "row,reporting_currency,expected",
    [
        # same currency, three-decimal: the fils survive
        (("12.345", "KWD", None, None), "KWD", ("12.345", False)),
        # locked to a three-decimal reporting currency
        (("100.00", "USD", "30.755", "KWD"), "KWD", ("30.755", False)),
        # face-value fallback keeps the row's own grid, whatever the target
        (("12.345", "KWD", None, None), "USD", ("12.345", True)),
        (("12.34", "USD", None, None), "KWD", ("12.34", True)),
        # an unknown currency has no grid: the cent, as before
        (("12.345", None, None, None), "KWD", ("12.35", True)),
        # cent and zero-decimal currencies print as they did
        (("12.3", "USD", None, None), "USD", ("12.30", False)),
        (("100.5", "JPY", None, None), "JPY", ("100.50", False)),
        (("100.00", "EUR", "108.7", "USD"), "USD", ("108.70", False)),
    ],
)
def test_row_resolver_rounds_on_the_grid_of_the_currency_the_figure_is_in(
    row, reporting_currency, expected
):
    amount, currency, rep_amt, rep_cur = row
    amt, unconverted = reporting_amount_for_row(
        amount=Decimal(amount),
        currency=currency,
        reporting_currency=reporting_currency,
        persisted_reporting_currency=rep_cur,
        persisted_reporting_amount=Decimal(rep_amt) if rep_amt is not None else None,
    )
    assert (str(amt), unconverted) == expected


@pytest.mark.parametrize(
    "amount,currency,reporting_currency,expected",
    [
        ("1000.005", "KWD", "KWD", ("1000.005", False)),  # was 1000.01
        ("1000.005", "USD", "USD", ("1000.01", False)),
        ("1000.5", "JPY", "JPY", ("1000.50", False)),
        ("1000.005", "KWD", "USD", ("1000.005", True)),  # no lock: own grid, flagged
        ("1000.005", None, "KWD", ("1000.01", True)),
    ],
)
def test_locked_rate_resolver_restates_an_amount_on_its_currency_grid(
    amount, currency, reporting_currency, expected
):
    from app.services.currency_conversion import reporting_amount_at_locked_rate

    amt, unconverted = reporting_amount_at_locked_rate(
        amount=Decimal(amount),
        currency=currency,
        reporting_currency=reporting_currency,
        persisted_reporting_currency=None,
        persisted_reporting_source_currency=None,
        persisted_fx_rate=None,
    )
    assert (str(amt), unconverted) == expected


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "amount,currency,expected",
    [("12.345", "KWD", "12.345"), ("12.345", "USD", "12.35"), ("100.5", "JPY", "100.50")],
)
async def test_convert_same_currency_keeps_the_currency_grid(amount, currency, expected):
    out = await convert_amount(
        amount=Decimal(amount),
        source_currency=currency,
        reporting_currency=currency,
        fx_adapter=None,
    )
    assert str(out.amount) == expected
    assert out.fx_rate == Decimal("1")


@pytest.mark.asyncio
async def test_unrealized_open_original_amount_keeps_the_fils():
    fx = MockFXAdapter({"mock_rates": {"KWD": "0.30"}})
    result = await compute_unrealized_fx_gain_loss(
        [
            {
                "amount": Decimal("10.005"),
                "currency": "KWD",
                "reporting_amount": Decimal("33.35"),
                "reporting_currency": "USD",
            }
        ],
        reporting_currency="USD",
        fx_adapter=fx,
    )
    (entry,) = result.by_currency
    assert str(entry.open_original_amount) == "10.005"
    assert str(entry.booked_reporting_amount) == "33.35"


# ---------------------------------------------------------------------------
# reporting_rate_pair / clear_lock_for_another_currency / ReportingRate (§934)
# ---------------------------------------------------------------------------


def _locked_row(*, currency="EUR", source="EUR", target="USD", rate="1.1"):
    row = _invoice_row(currency=currency)
    row.reporting_currency = target
    row.reporting_amount = Decimal("1100.00")
    row.reporting_fx_rate = Decimal(rate)
    row.reporting_source_currency = source
    return row


@pytest.mark.parametrize(
    ("row", "pair"),
    [
        (_invoice_row(), ("EUR", "USD")),
        (_invoice_row(currency="usd"), None),
        (_invoice_row(currency=None), None),
        (_invoice_row(amount=None), None),
        (_locked_row(), None),  # in force
        (_locked_row(currency="GBP"), ("GBP", "USD")),  # made for the euro bill
        (_locked_row(target="CAD"), ("EUR", "USD")),  # into another reporting currency
        (_locked_row(rate="0"), ("EUR", "USD")),
    ],
)
def test_reporting_rate_pair_names_a_rate_only_when_one_is_needed(row, pair):
    assert reporting_rate_pair(row, reporting_currency="usd") == pair


@pytest.mark.parametrize(
    ("row", "cleared"),
    [
        (_locked_row(currency="GBP"), True),
        (_locked_row(), False),
        (_locked_row(currency="GBP", target="CAD"), False),
        (_invoice_row(), False),
    ],
)
def test_only_a_lock_made_for_another_currency_is_cleared(row, cleared):
    before = row.reporting_amount
    assert clear_lock_for_another_currency(row, reporting_currency="USD") is cleared
    assert row.reporting_amount == (None if cleared else before)
    assert (row.reporting_fx_rate is None) is (cleared or before is None)


@pytest.mark.asyncio
async def test_a_stored_rate_of_zero_is_fetched_again_not_rescaled():
    fx = MockFXAdapter({"mock_rates": {"EUR": "0.92"}})
    row = _locked_row(rate="0")
    assert await materialize_reporting_amount(row, reporting_currency="USD", fx_adapter=fx)
    assert row.reporting_amount == Decimal("1086.96")


@pytest.mark.asyncio
async def test_a_rate_in_hand_answers_only_for_its_own_pair():
    fx = await MockFXAdapter({"mock_rates": {"EUR": "0.92"}}).get_rate("EUR", "USD")
    assert await ReportingRate(("EUR", "USD"), fx).get_rate("EUR", "USD") is fx
    for held, asked in ((fx, ("GBP", "USD")), (None, ("EUR", "USD"))):
        with pytest.raises(ValueError):
            await ReportingRate(("EUR", "USD"), held).get_rate(*asked)

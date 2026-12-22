"""The reporting figures the discount tile, the cash-flow plan and the
assistant tools compute round on the reporting currency's own grid
(`minor_units.input_step`), not the fixed cent (decisions §837, extending
§825).

Every test here is pure: no Postgres. Each pins three things: a KWD figure
keeps its fils, a USD figure is what it was, and a caller that passes no
currency still gets the cent.
"""

from __future__ import annotations

import re
import uuid
from datetime import date
from decimal import Decimal
from types import SimpleNamespace

import pytest
from sqlalchemy.dialects import postgresql

from app.services import dashboard_metrics
from app.services.analytics import (
    compute_discount_capture,
    discount_capture_from_grouped_rows,
)
from app.services.assistant.tools import cashflow as cashflow_tool
from app.services.assistant.tools import forecast as forecast_tool
from app.services.assistant.tools.schemas import (
    CashflowForecastParams,
    ForecastParams,
    PaymentWhatifParams,
)
from app.services.cash_flow_plan import assemble_plan
from app.services.discount_optimizer import OptimizationResult
from app.utils.dates import utc_today

# --------------------------------------------------------------------------- #
# 1. discount capture
# --------------------------------------------------------------------------- #


def _row(bucket: str, amount: str, reporting: str):
    return SimpleNamespace(
        discount_eligible=True,
        discount_amount=Decimal(amount),
        discount_amount_reporting=Decimal(reporting),
        unconverted=False,
        paid_before_discount_date=bucket == "captured",
        discount_window_elapsed=bucket == "missed",
    )


_ROWS = [
    _row("captured", "1.234", "1.234"),
    _row("captured", "2.001", "2.001"),
    _row("missed", "0.125", "0.125"),
    _row("pending", "4.005", "4.005"),
]


def test_discount_capture_reporting_figures_keep_the_fils_of_a_kwd_book():
    d = compute_discount_capture(_ROWS, currency="KWD")
    assert d.captured_amount_reporting == Decimal("3.235")
    assert d.missed_amount_reporting == Decimal("0.125")
    assert d.pending_amount_reporting == Decimal("4.005")
    assert d.captured_amount_reporting.as_tuple().exponent == -3


def test_discount_capture_face_value_figures_stay_on_the_cent():
    """They sum invoices of every currency, so they are in no one currency
    (decisions §825 item 3): the reporting currency does not move them."""
    kwd = compute_discount_capture(_ROWS, currency="KWD")
    usd = compute_discount_capture(_ROWS, currency="USD")
    assert kwd.captured_amount == usd.captured_amount == Decimal("3.24")
    assert kwd.captured_amount.as_tuple().exponent == -2


@pytest.mark.parametrize("currency", [None, "USD", "EUR", "JPY", "ZZZ"])
def test_discount_capture_is_unchanged_for_every_other_currency(currency):
    """`input_step` is the cent for a two- or zero-decimal currency and for an
    unknown or absent code, so the result is what the fixed cent gave."""
    d = compute_discount_capture(_ROWS, currency=currency)
    # 3.235 on the default context (half-even) is 3.24; 0.125 is 0.12.
    assert d.captured_amount_reporting == Decimal("3.24")
    assert d.missed_amount_reporting == Decimal("0.12")
    assert d.pending_amount_reporting == Decimal("4.00")
    assert d.captured_amount_reporting.as_tuple().exponent == -2
    assert d == compute_discount_capture(_ROWS)


def _bucket_of(row) -> str:
    if row.paid_before_discount_date:
        return "captured"
    return "missed" if row.discount_window_elapsed else "pending"


def _groups(rows):
    out = []
    for bucket in ("captured", "missed", "pending"):
        mine = [r for r in rows if _bucket_of(r) == bucket]
        out.append(
            {
                "bucket": bucket,
                "count": len(mine),
                "amount": sum((r.discount_amount for r in mine), Decimal("0")),
                "reporting_amount": sum((r.discount_amount_reporting for r in mine), Decimal("0")),
                "unconverted_count": 0,
            }
        )
    return out


def test_grouped_reducer_keeps_fils_on_the_reporting_side_only():
    d = discount_capture_from_grouped_rows(_groups(_ROWS), currency="KWD")
    assert d.captured_amount_reporting == Decimal("3.235")
    assert d.missed_amount_reporting == Decimal("0.125")
    assert d.captured_amount == Decimal("3.24")
    assert discount_capture_from_grouped_rows(
        _groups(_ROWS), currency="USD"
    ) == discount_capture_from_grouped_rows(_groups(_ROWS))


@pytest.mark.parametrize("currency", [None, "USD", "KWD"])
def test_grouped_reducer_still_matches_the_row_at_a_time_fold(currency):
    assert compute_discount_capture(_ROWS, currency=currency) == discount_capture_from_grouped_rows(
        _groups(_ROWS), currency=currency
    )


class _CapturingDb:
    """Stands in for the tenant session: keeps the statement, returns no rows."""

    def __init__(self) -> None:
        self.statements: list = []

    async def execute(self, stmt):
        self.statements.append(stmt)
        return SimpleNamespace(all=lambda: [])


async def _discount_round_places(reporting_currency: str) -> list[str]:
    db = _CapturingDb()
    scope = dashboard_metrics.DashboardScope(
        db=db, entity_id=None, today=date(2026, 6, 1), reporting_currency=reporting_currency
    )
    out = await dashboard_metrics.discount_capture(scope)
    assert out["reporting_currency"] == reporting_currency
    (stmt,) = db.statements
    sql = str(stmt.compile(dialect=postgresql.dialect(), compile_kwargs={"literal_binds": True}))
    # The two per-row discount figures: `round(<base> * percent / 100, <places>)`,
    # by the label each is selected under.
    face = re.search(r", (\d)\) AS discount_amount\b(?!_)", sql)
    reporting = re.search(r", (\d)\) AS discount_amount_reporting\b", sql)
    assert face is not None and reporting is not None, sql
    return [face.group(1), reporting.group(1)]


async def test_dashboard_discount_sql_rounds_the_reporting_leg_to_fils_for_kwd():
    """Face value first, reporting second. The face-value leg is a
    mixed-currency sum and keeps `round(numeric, 2)`."""
    assert await _discount_round_places("KWD") == ["2", "3"]
    assert await _discount_round_places("BHD") == ["2", "3"]


@pytest.mark.parametrize("currency", ["USD", "EUR", "JPY"])
async def test_dashboard_discount_sql_is_unchanged_for_other_currencies(currency):
    assert await _discount_round_places(currency) == ["2", "2"]


# --------------------------------------------------------------------------- #
# 2. the cash-flow plan
# --------------------------------------------------------------------------- #


def _commit(due, amount, **extra):
    row = {
        "due_date": due,
        "amount": Decimal(amount),
        "committed": True,
        "discount_date": None,
        "discount_percent": None,
    }
    row.update(extra)
    return row


def _no_offers() -> OptimizationResult:
    return OptimizationResult(
        cost_of_capital_pct=Decimal("8.0"),
        total_savings_available=Decimal("0"),
        total_savings_selected=Decimal("0"),
        total_outlay_selected=Decimal("0"),
        recommendations=[],
    )


def _plan(currency):
    rows = [
        {**_commit(date(2026, 6, 2), "1.234"), "invoice_id": "a"},
        {**_commit(date(2026, 6, 3), "2.001"), "invoice_id": "b"},
    ]
    kwargs = {} if currency is None else {"currency": currency}
    return assemble_plan(
        rows,
        optimizer_result=_no_offers(),
        opening_balance=Decimal("10.000"),
        min_balance_threshold=None,
        granularity="week",
        horizon_days=90,
        today=date(2026, 6, 1),
        **kwargs,
    )


def test_a_kwd_plan_period_keeps_its_fils():
    (period,) = _plan("KWD").periods
    assert period.outflow == Decimal("3.235")
    assert period.closing == Decimal("6.765")


@pytest.mark.parametrize("currency", [None, "USD", "JPY"])
def test_a_plan_in_any_other_currency_rounds_as_before(currency):
    (period,) = _plan(currency).periods
    (baseline,) = _plan(None).periods
    assert period == baseline
    assert period.outflow.as_tuple().exponent == -2


# --------------------------------------------------------------------------- #
# 3. the assistant tools pass the reporting currency down
# --------------------------------------------------------------------------- #


def _tool_rows():
    today = utc_today()
    return [_commit(today, "1.234"), _commit(today, "2.001")]


def _patch_tool(monkeypatch, module, currency):
    async def _currency(org_id, control_db=None):
        return currency

    async def _rows(db, **kwargs):
        assert kwargs["reporting_currency"] == currency
        return _tool_rows()

    monkeypatch.setattr(module, "resolve_org_currency", _currency)
    monkeypatch.setattr(module, "commitment_rows", _rows)


_CALL = {"org_id": uuid.uuid4(), "entity_id": None, "current_user_id": uuid.uuid4()}


@pytest.mark.parametrize(("currency", "total"), [("KWD", "3.235"), ("USD", "3.24")])
async def test_payment_forecast_tool_rounds_on_the_reporting_currency(monkeypatch, currency, total):
    _patch_tool(monkeypatch, forecast_tool, currency)
    result = await forecast_tool.get_payment_forecast(None, params=ForecastParams(), **_CALL)
    assert result.currency == currency
    assert result.total == Decimal(total)
    assert sum((b.amount for b in result.buckets), Decimal("0")) == Decimal(total)


@pytest.mark.parametrize(("currency", "total"), [("KWD", "3.235"), ("USD", "3.24")])
async def test_cashflow_forecast_tool_rounds_on_the_reporting_currency(
    monkeypatch, currency, total
):
    _patch_tool(monkeypatch, cashflow_tool, currency)
    result = await cashflow_tool.get_cashflow_forecast(
        None, params=CashflowForecastParams(horizon_days=30), **_CALL
    )
    assert result.total_scheduled == Decimal(total)


@pytest.mark.parametrize(("currency", "total"), [("KWD", "3.235"), ("USD", "3.24")])
async def test_payment_whatif_tool_rounds_on_the_reporting_currency(monkeypatch, currency, total):
    _patch_tool(monkeypatch, cashflow_tool, currency)
    result = await cashflow_tool.run_payment_whatif(
        None, params=PaymentWhatifParams(horizon_days=30), **_CALL
    )
    on_time = next(s for s in result.scenarios if s.scenario == "on_time")
    assert on_time.total_outflow == Decimal(total)


# --------------------------------------------------------------------------- #
# 5. the scheduled cash-flow report buckets on the same grid as the export
# --------------------------------------------------------------------------- #


@pytest.mark.parametrize(("currency", "total"), [("KWD", "3.235"), ("USD", "3.24")])
async def test_scheduled_cashflow_report_buckets_on_the_reporting_currency(
    monkeypatch, currency, total
):
    from app.services import scheduled_reports

    async def _rows(db, **kwargs):
        assert kwargs["reporting_currency"] == currency
        return _tool_rows()

    monkeypatch.setattr(scheduled_reports, "commitment_rows", _rows)
    schedule = SimpleNamespace(report_type="cashflow_forecast", period_days=30)
    periods = await scheduled_reports._materialise_rows(
        None, schedule, lambda periods: periods, currency
    )
    amounts = (
        [
            value
            for period in periods
            for value in vars(period).values()
            if isinstance(value, Decimal)
        ]
        if periods and not isinstance(periods[0], dict)
        else [
            value for period in periods for value in period.values() if isinstance(value, Decimal)
        ]
    )
    assert Decimal(total) in amounts

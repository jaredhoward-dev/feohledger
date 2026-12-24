"""The recorded US-dollar figure of a completed payment (decisions §901):
the parts that need no database.

* the gate, ``payment_usd_figure.usd_figure_refusal``;
* the resolver's third rung, read off the SQL it builds;
* the request's own validation;
* that the 1099 aggregate is the ONLY caller that hands the resolver the
  recorded figure, and the service the only writer of the columns;
* that the model's CHECK and migration 0192 state the same rule.

The route, the audit rows and the 1099 totals are in ``tests/test_tax.py``.
"""

from __future__ import annotations

import importlib.util
import re
import uuid
from datetime import UTC, date, datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace

import pytest
from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.dialects import postgresql

from app.api.payments import RecordUsdFigureRequest
from app.models.invoice import Invoice
from app.models.payment import Payment
from app.services.currency_conversion import payment_reporting_amount_sql
from app.services.payment_usd_figure import (
    USD_FIGURE_ESTABLISHED,
    USD_FIGURE_NOT_COMPLETED,
    USD_FIGURE_YEAR_FILED,
    rate_date_window,
    tax_year_lock_sql,
    tax_year_of,
    usd_figure_refusal,
    usd_figure_write_refusal,
)

BACKEND = Path(__file__).resolve().parents[1]
APP = BACKEND / "app"


def _payment(**overrides):
    fields = {
        "status": "completed",
        "completed_at": datetime(2026, 6, 1, tzinfo=UTC),
        "source_amount": None,
        "source_currency": None,
    }
    fields.update(overrides)
    return SimpleNamespace(**fields)


def _invoice(currency):
    return SimpleNamespace(currency=currency)


# --- the gate -----------------------------------------------------------------


def test_a_completed_payment_in_another_currency_with_no_dollar_leg_may_carry_one():
    assert usd_figure_refusal(_payment(), _invoice("CAD")) is None
    # A leg locked in the tenant's own currency is not a dollar figure.
    home_leg = _payment(source_amount=Decimal("2800.00"), source_currency="CAD")
    assert usd_figure_refusal(home_leg, _invoice("EUR")) is None


@pytest.mark.parametrize("status", ["pending", "processing", "failed", "voided", "cancelled"])
def test_only_a_completed_payment_may_carry_one(status):
    refusal = usd_figure_refusal(_payment(status=status), _invoice("CAD"))
    assert refusal is not None
    assert (refusal.code, refusal.http_status) == (USD_FIGURE_NOT_COMPLETED, 409)
    assert refusal.http().detail["code"] == USD_FIGURE_NOT_COMPLETED


def test_a_completed_payment_with_no_completion_time_is_refused():
    """``completed_at`` is what places the payment in a tax year."""
    refusal = usd_figure_refusal(_payment(completed_at=None), _invoice("CAD"))
    assert refusal is not None and refusal.code == USD_FIGURE_NOT_COMPLETED


@pytest.mark.parametrize("currency", ["USD", " usd "])
def test_a_payment_in_dollars_already_states_its_figure(currency):
    refusal = usd_figure_refusal(_payment(), _invoice(currency))
    assert refusal is not None
    assert refusal.code == USD_FIGURE_ESTABLISHED
    assert refusal.params == {"basis": "invoice_currency"}


def test_a_dollar_leg_locked_at_prepare_already_states_its_figure():
    payment = _payment(source_amount=Decimal("1080.00"), source_currency="usd")
    refusal = usd_figure_refusal(payment, _invoice("EUR"))
    assert refusal is not None
    assert refusal.code == USD_FIGURE_ESTABLISHED
    assert refusal.params == {"basis": "source_amount"}


def test_the_tax_year_is_the_utc_year_of_completion():
    late = datetime(2026, 12, 31, 22, 0, tzinfo=timezone(timedelta(hours=-5)))
    assert tax_year_of(_payment(completed_at=late)) == 2027
    assert tax_year_of(_payment(completed_at=datetime(2026, 12, 31, 23, 59))) == 2026


@pytest.mark.parametrize(
    ("completed_at", "window"),
    [
        (datetime(2026, 6, 1, tzinfo=UTC), (date(2026, 1, 1), date(2027, 12, 31))),
        # Paid on 2 January: the last rate of December is within the week before.
        (datetime(2026, 1, 2, tzinfo=UTC), (date(2025, 12, 26), date(2027, 12, 31))),
        # The tax year is the UTC year, as the 1099 aggregate has it.
        (
            datetime(2026, 12, 31, 22, 0, tzinfo=timezone(timedelta(hours=-5))),
            (date(2026, 12, 25), date(2028, 12, 31)),
        ),
    ],
)
def test_the_rate_date_window_follows_the_payments_completion(completed_at, window):
    assert rate_date_window(_payment(completed_at=completed_at)) == window


def test_the_tax_year_lock_is_one_key_per_workspace_and_year():
    org = uuid.UUID(int=7)

    def compiled(stmt):
        return str(
            stmt.compile(dialect=postgresql.dialect(), compile_kwargs={"literal_binds": True})
        )

    filing = compiled(tax_year_lock_sql(org, 2026))
    writer = compiled(tax_year_lock_sql(org, 2026, shared_try=True))
    key = f"hashtextextended('tax_1099_year:{org}:2026', 0)"
    # The filing waits for it exclusively; the writer asks shared and never waits.
    assert f"pg_advisory_xact_lock({key})" in filing
    assert f"pg_try_advisory_xact_lock_shared({key})" in writer
    assert key not in compiled(tax_year_lock_sql(org, 2027))
    assert key not in compiled(tax_year_lock_sql(uuid.UUID(int=8), 2026))


# --- the resolver's third rung -------------------------------------------------


def _amount_sql(reporting_currency: str, *, with_recorded: bool) -> str:
    reported = payment_reporting_amount_sql(
        reporting_currency=reporting_currency,
        payment_amount=Payment.amount,
        payment_source_amount=Payment.source_amount,
        payment_source_currency=Payment.source_currency,
        invoice_currency=Invoice.currency,
        payment_usd_reported_amount=Payment.usd_reported_amount if with_recorded else None,
    )
    stmt = select(reported.amount, reported.is_expressible, reported.is_recorded_usd)
    return str(stmt.compile(dialect=postgresql.dialect()))


def test_the_recorded_figure_is_the_last_rung_and_only_in_dollars():
    sql = _amount_sql("USD", with_recorded=True)
    source = sql.index("THEN payments.source_amount")
    own = sql.index("THEN payments.amount")
    recorded = sql.index("THEN payments.usd_reported_amount")
    assert source < own < recorded


def test_a_caller_that_passes_no_recorded_figure_never_reads_it():
    assert "usd_reported_amount" not in _amount_sql("USD", with_recorded=False)


@pytest.mark.parametrize("currency", ["CAD", "EUR", "GBP"])
def test_a_recorded_dollar_figure_is_never_read_into_another_currency(currency):
    assert "usd_reported_amount" not in _amount_sql(currency, with_recorded=True)


def _modules_matching(pattern: str) -> list[str]:
    return sorted(
        str(module.relative_to(APP))
        for module in APP.rglob("*.py")
        if re.search(pattern, module.read_text())
    )


def test_only_the_1099_hands_the_resolver_the_recorded_figure():
    """The home-currency rollups state cash that left the bank; the recorded
    figure is for the US tax form. A second reader is a decision, not a
    convenience: add it here with its reason."""
    assert _modules_matching(r"payment_usd_reported_amount\s*=") == ["services/tax_1099.py"]


def test_only_the_service_writes_the_recorded_columns():
    pattern = r"\.usd_reported_(amount|rate_source|as_of|at|by_user_id)\s*=[^=]"
    assert _modules_matching(pattern) == ["services/payment_usd_figure.py"]


# --- the request ---------------------------------------------------------------


def _request(**overrides):
    body = {"usd_amount": "2190.00", "rate_source": "Bank of Canada", "rate_as_of": "2026-07-01"}
    body.update(overrides)
    return RecordUsdFigureRequest.model_validate(body)


def test_the_request_keeps_the_figure_exact():
    req = _request(rate_source="  Bank of Canada  ")
    assert req.usd_amount == Decimal("2190.00")
    assert req.rate_source == "Bank of Canada"
    assert req.rate_as_of == date(2026, 7, 1)


@pytest.mark.parametrize(
    "overrides",
    [
        {"usd_amount": "0"},
        {"usd_amount": "-5.00"},
        {"usd_amount": "10.005"},
        {"usd_amount": "10000000000000.00"},
        # Each of these made `quantize` raise `InvalidOperation` (a 500) while
        # it ran before the bound: refused as input instead.
        {"usd_amount": "1e30"},
        {"usd_amount": "1E+400"},
        {"usd_amount": "NaN"},
        {"usd_amount": "Infinity"},
        {"usd_amount": "-Infinity"},
        {"usd_amount": 10.5},
        {"rate_source": "   "},
        {"rate_source": "x" * 201},
        {"rate_as_of": "not-a-date"},
    ],
)
def test_the_request_refuses_a_figure_that_is_not_positive_whole_cents_with_a_source(overrides):
    with pytest.raises(ValidationError):
        _request(**overrides)


# --- model and migration state one rule ------------------------------------------


def _squash(sql: str) -> str:
    return re.sub(r"\s+", " ", sql).replace("( ", "(").replace(" )", ")").strip()


def _migration_0192():
    revision = BACKEND / "alembic/versions/0192_payment_usd_reported.py"
    spec = importlib.util.spec_from_file_location("_mig_0192", revision)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_the_model_check_and_migration_0192_state_the_same_rule():
    migration = _migration_0192()
    constraint = next(c for c in Payment.__table__.constraints if c.name == migration.CONSTRAINT)
    assert _squash(migration.CHECK) == _squash(str(constraint.sqltext))
    assert {name for name, _ in migration.COLUMNS} == {
        "usd_reported_amount",
        "usd_reported_rate_source",
        "usd_reported_as_of",
        "usd_reported_at",
    }
    for name, _ in migration.COLUMNS:
        assert name in Payment.__table__.c


# --- the History row's verdict (decisions §913) --------------------------------


def _recorded(**overrides):
    return _payment(usd_reported_amount=Decimal("2190.00"), **overrides)


def test_a_first_figure_is_open_whether_or_not_the_year_is_filed():
    payment = _payment(usd_reported_amount=None)
    assert usd_figure_write_refusal(payment, _invoice("CAD"), filed_years=set()) is None
    assert usd_figure_write_refusal(payment, _invoice("CAD"), filed_years={2026}) is None


def test_a_correction_is_refused_only_in_a_filed_year():
    assert usd_figure_write_refusal(_recorded(), _invoice("CAD"), filed_years={2025}) is None
    refusal = usd_figure_write_refusal(_recorded(), _invoice("CAD"), filed_years={2025, 2026})
    assert refusal is not None and refusal.code == USD_FIGURE_YEAR_FILED
    assert refusal.http_status == 409
    assert refusal.verdict()["params"] == {"tax_year": 2026}


@pytest.mark.parametrize(
    ("payment", "currency", "code"),
    [
        (_payment(status="pending", usd_reported_amount=None), "CAD", USD_FIGURE_NOT_COMPLETED),
        (_payment(usd_reported_amount=None), "USD", USD_FIGURE_ESTABLISHED),
        (
            _payment(
                source_amount=Decimal("10.00"), source_currency="USD", usd_reported_amount=None
            ),
            "CAD",
            USD_FIGURE_ESTABLISHED,
        ),
    ],
)
def test_the_verdict_answers_the_gate_before_the_filed_year(payment, currency, code):
    """Whatever `usd_figure_refusal` says comes first, and unchanged."""
    invoice = _invoice(currency)
    verdict = usd_figure_write_refusal(payment, invoice, filed_years={2026})
    assert verdict is not None and verdict.code == code
    assert verdict.verdict() == usd_figure_refusal(payment, invoice).verdict()


def _function_source(module: Path, name: str) -> str:
    import ast

    source = module.read_text()
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef) and node.name == name:
            return ast.get_source_segment(source, node)
    raise AssertionError(f"{name} not found in {module}")


def test_the_row_verdict_and_the_writer_ask_one_rule():
    """The History row's verdict and `record_usd_figure` both go through
    `usd_figure_write_refusal`, and the year-filed refusal is built nowhere
    else: a second copy of the rule is how the page and the route disagree."""
    service = APP / "services" / "payment_usd_figure.py"
    writer = _function_source(service, "record_usd_figure")
    verdicts = _function_source(APP / "api" / "payments.py", "payment_row_verdicts")
    assert "usd_figure_write_refusal(" in writer
    assert "usd_figure_write_refusal(" in verdicts
    assert "USD_FIGURE_YEAR_FILED" not in writer
    # Named twice in the service (the constant, the one refusal) and by no
    # other module under app/.
    assert _modules_matching(r"USD_FIGURE_YEAR_FILED") == ["services/payment_usd_figure.py"]
    assert service.read_text().count("USD_FIGURE_YEAR_FILED") == 2
    # One reader of the filings table for the rule, the list's and the writer's.
    assert "services/payment_usd_figure.py" in _modules_matching(r"Tax1099Filing\.tax_year\.in_")
    lister = _function_source(APP / "api" / "payments.py", "list_payments")
    assert "years_with_filing(" in lister and "years_with_filing(" in writer


def test_the_list_filter_is_the_1099s_own_predicate():
    """`needs_usd_figure` reads `payment_needs_usd_figure_sql`, built on the
    one resolver call the 1099 aggregate counts `unconverted_payment_count`
    from, so the list and the report cannot name different payments."""
    from app.services.tax_1099 import payment_1099_shares_sql, payment_needs_usd_figure_sql

    builder = _function_source(APP / "api" / "payments.py", "_payment_list_filters")
    assert "payment_needs_usd_figure_sql()" in builder
    assert "payment_reporting_amount_sql" not in builder
    tax = APP / "services" / "tax_1099.py"
    assert tax.read_text().count("payment_usd_reported_amount=") == 1
    assert "payment_1099_figure_sql()" in _function_source(tax, "payment_1099_shares_sql")

    def sql(clause) -> str:
        return str(
            select(Payment.id)
            .join(Invoice, Invoice.id == Payment.invoice_id)
            .where(clause)
            .compile(dialect=postgresql.dialect(), compile_kwargs={"literal_binds": True})
        )

    needs = sql(payment_needs_usd_figure_sql())
    uncounted = sql(~payment_1099_shares_sql().countable)
    assert "payments.status = 'completed'" in needs
    assert uncounted.split("WHERE", 1)[1].strip() in needs
    assert "usd_reported_amount" in needs


def test_the_list_and_its_counts_take_the_filter_through_one_builder():
    from app.main import app

    spec = app.openapi()
    for route in ("/api/payments", "/api/payments/counts"):
        names = {p["name"] for p in spec["paths"][route]["get"]["parameters"]}
        assert {"needs_usd_figure", "vendor_id"} <= names, route
    item = spec["components"]["schemas"]["PaymentListItem"]
    assert "usd_figure_refusal" in item["required"]

"""Three-decimal currencies keep their third decimal end to end (decisions §823).

Pins the pure halves: the exponent helpers, the invoice schema's per-currency
place limit, and the flush hook that rounds each money value to its
currency's grid now that the columns no longer round to cents for everyone.
The migration's realdb half is `test_migration_0183_money_three_decimals.py`.
"""

from __future__ import annotations

from decimal import Decimal

import pytest
from pydantic import ValidationError
from sqlalchemy import Numeric

from app.models import Invoice, InvoiceLineItem, Payment
from app.models.base import Base
from app.models.money_grid import MONEY_NUMERIC, round_money_on
from app.schemas.invoice import InvoiceCreate, InvoiceUpdate
from app.utils.minor_units import (
    MONEY_COLUMN_SCALE,
    THREE_DECIMAL_CURRENCIES,
    excess_places,
    input_places,
    input_step,
    money_scale,
    quantize_money,
)


def test_the_column_scale_holds_every_minor_unit():
    assert MONEY_COLUMN_SCALE == 3
    assert MONEY_NUMERIC[1] == MONEY_COLUMN_SCALE
    assert {"BHD", "IQD", "JOD", "KWD", "LYD", "OMR", "TND"} == THREE_DECIMAL_CURRENCIES


@pytest.mark.parametrize(
    ("currency", "scale", "places", "step"),
    [
        ("KWD", 3, 3, Decimal("0.001")),
        ("bhd", 3, 3, Decimal("0.001")),
        ("USD", 2, 2, Decimal("0.01")),
        ("JPY", 0, 2, Decimal("0.01")),
        (None, 2, 2, Decimal("0.01")),
        ("ZZZ", 2, 2, Decimal("0.01")),
    ],
)
def test_scale_places_and_step(currency, scale, places, step):
    assert money_scale(currency) == scale
    assert input_places(currency) == places
    assert input_step(currency) == step


def test_quantize_money_keeps_the_fils_and_still_rounds_dollars():
    assert quantize_money(Decimal("1.2345"), "KWD") == Decimal("1.235")
    assert quantize_money(Decimal("1.2345"), "USD") == Decimal("1.23")
    assert quantize_money(Decimal("1.5"), "JPY") == Decimal("2")


def test_excess_places_ignores_trailing_zeros():
    assert not excess_places(Decimal("1.230"), "USD")
    assert excess_places(Decimal("1.231"), "USD")
    assert not excess_places(Decimal("1.231"), "KWD")
    assert excess_places(Decimal("1.2311"), "KWD")
    assert not excess_places(None, "USD")


def test_every_money_column_is_eighteen_three():
    """No `Numeric(15, 2)` money column survives: a new one would round a fils
    amount away again. Migration 0183 lists exactly these columns."""
    import importlib.util
    from pathlib import Path

    path = Path(__file__).resolve().parents[1] / "alembic/versions/0183_money_three_decimals.py"
    spec = importlib.util.spec_from_file_location("_mig_0183_shape", path)
    mig = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mig)

    found: dict[str, set[str]] = {}
    for table in Base.metadata.tables.values():
        for col in table.columns:
            if not isinstance(col.type, Numeric):
                continue
            assert (col.type.precision, col.type.scale) != (15, 2), f"{table.name}.{col.name}"
            if (col.type.precision, col.type.scale) == MONEY_NUMERIC:
                found.setdefault(table.name, set()).add(col.name)
    assert found == {t: set(cols) for t, cols in mig.MONEY_COLUMNS.items()}


# --- the invoice schema ------------------------------------------------------


def _create(**kw):
    body = {"vendor": "Acme", "invoice_number": "INV-1", "amount": "1.00", "currency": "USD"}
    body.update(kw)
    return InvoiceCreate(**body)


def test_a_kwd_invoice_keeps_three_places():
    inv = _create(amount="1234.567", tax_amount="12.345", currency="KWD")
    assert inv.amount == Decimal("1234.567")
    assert inv.tax_amount == Decimal("12.345")


def test_a_usd_invoice_with_three_places_is_still_refused():
    with pytest.raises(ValidationError, match="more decimal places"):
        _create(amount="1234.567", currency="USD")
    with pytest.raises(ValidationError, match="more decimal places"):
        _create(subtotal="1.001", currency="EUR")


def test_four_places_are_refused_even_for_kwd():
    with pytest.raises(ValidationError):
        _create(amount="1.2345", currency="KWD")


def test_a_patch_without_its_currency_is_held_to_two_places():
    assert InvoiceUpdate(amount="1.23").amount == Decimal("1.23")
    with pytest.raises(ValidationError, match="more decimal places"):
        InvoiceUpdate(amount="1.234")
    assert InvoiceUpdate(amount="1.234", currency="OMR").amount == Decimal("1.234")


# --- the flush hook ----------------------------------------------------------


def test_a_dollar_amount_rounds_to_cents_as_the_old_column_did():
    inv = Invoice(amount=Decimal("123.455"), currency="USD", subtotal=Decimal("-1.005"))
    round_money_on(inv)
    # Half away from zero, both signs: what NUMERIC(15, 2) did on write.
    assert inv.amount == Decimal("123.46")
    assert inv.subtotal == Decimal("-1.01")


def test_a_dinar_amount_keeps_its_fils():
    inv = Invoice(amount=Decimal("123.4565"), currency="KWD")
    round_money_on(inv)
    assert inv.amount == Decimal("123.457")


def test_a_second_figure_rounds_in_its_own_currency():
    inv = Invoice(
        amount=Decimal("1.234"),
        currency="KWD",
        reporting_amount=Decimal("4.016"),
        reporting_currency="USD",
    )
    round_money_on(inv)
    assert inv.amount == Decimal("1.234")
    assert inv.reporting_amount == Decimal("4.02")


def test_a_line_item_rounds_in_its_loaded_invoice_currency():
    usd = Invoice(amount=Decimal("1"), currency="USD")
    kwd = Invoice(amount=Decimal("1"), currency="KWD")
    a = InvoiceLineItem(total=Decimal("9.876"), invoice=usd)
    b = InvoiceLineItem(total=Decimal("9.876"), invoice=kwd)
    round_money_on(a)
    round_money_on(b)
    assert a.total == Decimal("9.88")
    assert b.total == Decimal("9.876")


def test_a_row_whose_currency_is_not_on_it_keeps_three_places():
    """A payment's code is its invoice's, read only with a query: rounding it
    to cents would drop a dinar payment's fils, so it is left to the column."""
    p = Payment(amount=Decimal("1.234"))
    round_money_on(p)
    assert p.amount == Decimal("1.234")


def test_a_yen_figure_is_left_whole():
    inv = Invoice(amount=Decimal("2470"), currency="JPY")
    round_money_on(inv)
    assert inv.amount.as_tuple().exponent == 0


# --- the read rule -----------------------------------------------------------


@pytest.mark.parametrize(
    ("stored", "read"),
    [
        ("100.000", "100.00"),  # a two-decimal amount reads as it did before 0183
        ("1.230", "1.23"),  # the zero third place carries nothing
        ("1.234", "1.234"),  # a fils amount keeps it
        ("-0.010", "-0.01"),
    ],
)
def test_a_money_column_reads_back_at_two_places_unless_the_third_is_used(stored, read):
    from sqlalchemy.dialects import postgresql

    from app.models.money_grid import Money

    # Through the dialect's own impl, as execution does (asyncpg swaps in
    # `AsyncpgNumeric`, which must keep the rule).
    dialect = postgresql.asyncpg.dialect()
    impl = Money().dialect_impl(dialect)
    process = impl.result_processor(dialect, 1700)  # the numeric OID
    value = process(Decimal(stored)) if process else Decimal(stored)
    assert str(value) == read


def test_a_sum_over_a_money_column_inherits_the_read_rule():
    from sqlalchemy import func

    from app.models.money_grid import Money

    assert isinstance(func.sum(Invoice.amount).type, Money)
    assert isinstance(func.coalesce(func.sum(Invoice.amount), 0).type, Money)

"""Round every money value onto its currency's grid before it is written.

Until migration 0183 every tenant money column was ``Numeric(15, 2)``, and
Postgres rounded whatever a writer sent (half away from zero) to cents. Several
writers lean on that: an extracted ``123.456`` became ``123.46`` at the INSERT.
The columns are ``Numeric(18, 3)`` now so a KWD / BHD / OMR amount keeps its
fils, which means the database no longer rounds a dollar amount for anyone.

This flush hook puts that rounding back where it is decided by the currency:
each money attribute a flush writes is rounded half-up (Python's
``ROUND_HALF_UP`` is half away from zero, exactly the rounding the old column
applied) to :func:`app.utils.minor_units.input_step` of the row's currency —
cents for every two-decimal currency, as before, and the fils for a
three-decimal one (decisions §823).

The currency is the row's own code column (``currency``, or the named column
for a second figure such as ``reporting_amount``), else a loaded parent's (a
line item's invoice / PO / requisition / contract). A row whose currency
cannot be read without a query (a ``payments`` amount, whose code is its
invoice's; a parent not loaded) keeps the column's three places: rounding it
to cents would drop the fils of a dinar amount, which is the defect this
replaces. Only plain numbers are touched; a SQL expression is left to the
database.
"""

from __future__ import annotations

from decimal import ROUND_HALF_UP, Decimal

from sqlalchemy import Numeric, event
from sqlalchemy import inspect as sa_inspect
from sqlalchemy.orm import Session
from sqlalchemy.orm.attributes import NO_VALUE

from app.utils.minor_units import input_step

#: The shape every money column has (migration 0183).
MONEY_NUMERIC = (18, 3)

_CENT = Decimal("0.01")


def _trim_cent_zero(value):
    """``100.000`` → ``100.00``; ``1.234`` and ``1.230``'s value unchanged.

    A two-decimal amount stored in a three-place column reads back as
    ``100.000``. Every client, export, ERP payload and audit string that
    renders a ``Decimal`` as written would then show a third digit no
    two-decimal currency has. A third place that is zero carries no
    information, so it is dropped on read and the figure comes back at the
    scale it had before migration 0183."""
    if isinstance(value, Decimal) and value.is_finite():
        t = value.as_tuple()
        if t.exponent == -3 and t.digits and t.digits[-1] == 0:
            return value.quantize(_CENT)
    return value


class _TrimsCentZero:
    """Mixed into a dialect's numeric type: its read path, then
    :func:`_trim_cent_zero`."""

    def result_processor(self, dialect, coltype):
        parent = super().result_processor(dialect, coltype)
        if parent is None:
            return _trim_cent_zero

        def process(value):
            return _trim_cent_zero(parent(value))

        return process


_DIALECT_MONEY: dict[type, type] = {}


class Money(_TrimsCentZero, Numeric):
    """A money column: ``NUMERIC(18, 3)`` read back at two places unless the
    third is used (:func:`_trim_cent_zero`). A subclass of ``Numeric``, so it
    is still exactly ``Numeric(18, 3)`` to DDL, ``create_all`` and Alembic's
    compare; a ``SUM`` / ``COALESCE`` over it inherits the read rule.

    A dialect swaps ``Numeric`` for its own class at execution (asyncpg's
    ``AsyncpgNumeric``), which would drop the read rule; :meth:`adapt` mixes
    it into that class instead."""

    cache_ok = True

    def __init__(self, precision: int = MONEY_NUMERIC[0], scale: int = MONEY_NUMERIC[1], **kw):
        kw.setdefault("asdecimal", True)
        super().__init__(precision, scale, **kw)

    def adapt(self, cls, **kw):
        if issubclass(cls, _TrimsCentZero):
            return super().adapt(cls, **kw)
        mixed = _DIALECT_MONEY.get(cls)
        if mixed is None:
            mixed = type(f"Money{cls.__name__}", (_TrimsCentZero, cls), {"cache_ok": True})
            _DIALECT_MONEY[cls] = mixed
        return super().adapt(mixed, **kw)


#: A money column whose currency is NOT the row's ``currency`` column.
CURRENCY_COLUMN_OF: dict[tuple[str, str], str] = {
    ("invoices", "reporting_amount"): "reporting_currency",
    ("expense_reports", "reporting_amount"): "reporting_currency",
    ("expenses", "converted_amount"): "converted_currency",
    ("expense_policies", "per_diem_amount"): "per_diem_currency",
    ("expense_policies", "category_limit"): "threshold_currency",
    ("expense_policies", "requires_preapproval_above"): "threshold_currency",
    ("expense_policies", "requires_receipt_above"): "threshold_currency",
    ("payments", "settled_amount"): "settled_currency",
    ("payments", "source_amount"): "source_currency",
}

#: A table with no code of its own, by the relationship whose ``currency`` its
#: money is in. Read only when already loaded (never a lazy load in a flush).
PARENT_OF: dict[str, str] = {
    "invoice_line_items": "invoice",
    "po_line_items": "purchase_order",
    "requisition_line_items": "requisition",
    "contract_line_items": "contract",
}

_UNKNOWN = object()


def _is_money(column) -> bool:
    return isinstance(column.type, Money)


def _currency_for(obj, state, table: str, column: str):
    """The code ``column`` of ``obj`` is in, or ``_UNKNOWN``."""
    attr = CURRENCY_COLUMN_OF.get((table, column))
    if attr is not None:
        return getattr(obj, attr, None)
    if table in PARENT_OF:
        rel = PARENT_OF[table]
        parent = state.attrs[rel].loaded_value if rel in state.mapper.relationships else NO_VALUE
        if parent is NO_VALUE or parent is None:
            return _UNKNOWN
        return getattr(parent, "currency", None)
    if table == "payments":
        return _UNKNOWN
    if "currency" in state.mapper.columns:
        return getattr(obj, "currency", None)
    return _UNKNOWN


def round_money_on(obj) -> None:
    """Round ``obj``'s written money attributes onto their currency's grid."""
    state = sa_inspect(obj)
    mapper = state.mapper
    table = getattr(mapper.local_table, "name", None)
    if table is None:
        return
    for prop in mapper.column_attrs:
        column = prop.columns[0]
        if not _is_money(column):
            continue
        key = prop.key
        if not state.pending and not state.attrs[key].history.added:
            continue
        value = state.dict.get(key)
        if not isinstance(value, Decimal | int) or isinstance(value, bool):
            continue
        value = Decimal(value)
        if not value.is_finite():
            continue
        currency = _currency_for(obj, state, table, column.name)
        if currency is _UNKNOWN:
            continue
        rounded = value.quantize(input_step(currency), rounding=ROUND_HALF_UP)
        # Numerically equal is left as written: a whole-yen figure stays
        # `2470`, not `2470.00` (the grid never coarsens a finer rounding).
        if rounded != value:
            setattr(obj, key, rounded)


@event.listens_for(Session, "before_flush")
def _round_money(session, flush_context, instances) -> None:  # noqa: ARG001
    for obj in list(session.new) + list(session.dirty):
        round_money_on(obj)

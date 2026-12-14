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
for a second figure such as ``reporting_amount``), else its parent's (a line
item's invoice / PO / requisition / contract; a payment's invoice). The parent
is found without IO: the loaded relationship, else the session's own copy by
foreign key (identity map, or pending in ``session.new``) — production builds
lines with ``invoice_id=`` only. A row whose currency cannot be read without a
query (a parent not in the session) keeps the column's three places: rounding
it to cents would drop the fils of a dinar amount, which is the defect this
replaces. So does a row whose governing code is NULL or blank (an intake
invoice before its currency is known): no grid is known yet, and the flush
that sets the real code re-rounds it. A currency-less settlement rounds on
the leg the verifier compared it on, when every leg it could have matched
shares one grid.

When a row's currency changes in a flush, every money figure it governs is
re-rounded onto the new grid, its in-session line items included. The PATCH
door refuses such a re-code when it would lose a place
(``api/invoices.refuse_places_beyond_currency``); this is the backstop for
every other writer.

A Core ``insert(...).values(...)`` never reaches this hook; such a writer
passes its values through :func:`round_money_values`. Only plain numbers are
touched; a SQL expression is left to the database (decisions §823).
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

#: The wider shape of the statement and reconciliation figures (bank
#: statements and transactions, Positive Pay totals, vendor-statement runs and
#: lines): 18 integer digits, three more than an invoice, at the same three
#: places (migration 0184, decisions §826).
STATEMENT_MONEY_NUMERIC = (21, 3)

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
    "vendor_statement_recon_lines": "reconciliation",
}

_UNKNOWN = object()

#: The table a ``payments`` row's own money is denominated by: a payment's
#: ``amount`` is its invoice's currency (the verifier's target leg).
_PAYMENT_PARENT = ("invoice_id", "app.models.invoice", "Invoice")


def _is_money(column) -> bool:
    return isinstance(column.type, Money)


def _session_instance(session, parent_mapper, pk):
    """The ``parent_mapper`` row with primary key ``pk`` this session already
    holds — persistent (identity map) or pending (``session.new``) — else
    ``None``. Never a query: a flush must not lazy-load."""
    if session is None or pk is None:
        return None
    found = session.identity_map.get(parent_mapper.identity_key_from_primary_key([pk]))
    if found is not None:
        return found
    pk_key = parent_mapper.get_property_by_column(parent_mapper.primary_key[0]).key
    for candidate in session.new:
        if sa_inspect(candidate).mapper.isa(parent_mapper) and getattr(candidate, pk_key) == pk:
            return candidate
    return None


def _parent_row(state, rel_name: str):
    """The row ``rel_name`` points at, read without IO: the loaded relationship,
    else the session's own copy found by the foreign key. ``None`` when neither
    is in memory (the caller then keeps the column's three places)."""
    mapper = state.mapper
    if rel_name not in mapper.relationships:
        return None
    loaded = state.attrs[rel_name].loaded_value
    if loaded is not NO_VALUE and loaded is not None:
        return loaded
    rel = mapper.relationships[rel_name]
    local = list(rel.local_columns)
    if len(local) != 1:
        return None
    fk = state.dict.get(mapper.get_property_by_column(local[0]).key)
    return _session_instance(state.session, rel.mapper, fk)


def _loaded(obj, key: str):
    """``obj.key`` as already in memory, else ``_UNKNOWN`` — never a load (an
    expired or deferred attribute would query inside the flush). A row not yet
    in the database has nothing to load: an unset attribute reads ``None``."""
    state = sa_inspect(obj)
    if state.pending or state.transient:
        return getattr(obj, key, None)
    return state.dict.get(key, _UNKNOWN)


def _scalar_default(mapper, key: str):
    """The plain Python default of column ``key``, else ``None``."""
    column = mapper.columns.get(key)
    default = getattr(column, "default", None)
    if default is not None and getattr(default, "is_scalar", False):
        return default.arg
    return None


def _code(obj, key: str):
    """The currency code ``obj.key`` holds, else ``_UNKNOWN``.

    A NULL or blank code is no grid at all, so it is ``_UNKNOWN`` (keep the
    column's three places), never ``input_step(None)``'s cents: an intake row
    whose currency is not known yet may turn out to be a dinar amount, and the
    flush that sets its real code re-rounds it then. An attribute a pending
    row never set gets its column's Python default at INSERT, so that default
    is its code."""
    code = _loaded(obj, key)
    if code is _UNKNOWN or code:
        return code
    state = sa_inspect(obj)
    if (state.pending or state.transient) and key not in state.dict:
        return _scalar_default(state.mapper, key) or _UNKNOWN
    return _UNKNOWN


def _payment_invoice_currency(state):
    import importlib

    fk_key, module, name = _PAYMENT_PARENT
    invoice_cls = getattr(importlib.import_module(module), name)
    invoice = _session_instance(state.session, sa_inspect(invoice_cls), state.dict.get(fk_key))
    return _UNKNOWN if invoice is None else _code(invoice, "currency")


def _payment_currency(obj, state, column: str):
    """The grid a ``payments`` figure is on.

    ``amount`` is the invoice's currency. ``settled_amount`` is its
    ``settled_currency``; with none reported, the verifier compared it on the
    leg it matched — the invoice's currency, or the source leg's — so it is
    rounded on that grid only when every leg it could have matched shares one,
    else kept at three places. ``source_amount`` with no ``source_currency``
    is kept at three places (decisions §823)."""
    if column == "amount":
        return _payment_invoice_currency(state)
    if column == "settled_amount":
        settled_currency = _loaded(obj, "settled_currency")
        if settled_currency is _UNKNOWN or settled_currency:
            return settled_currency
        source_amount = _loaded(obj, "source_amount")
        legs = [_payment_invoice_currency(state)]
        if source_amount is _UNKNOWN:
            return _UNKNOWN
        if source_amount is not None:
            legs.append(_code(obj, "source_currency"))
        if any(leg is _UNKNOWN for leg in legs):
            return _UNKNOWN
        if len({input_step(leg) for leg in legs}) != 1:
            return _UNKNOWN
        return legs[0]
    if column == "source_amount":
        return _code(obj, "source_currency")
    return _UNKNOWN


def _currency_for(obj, state, table: str, column: str):
    """The code ``column`` of ``obj`` is in, or ``_UNKNOWN``."""
    if table == "payments":
        return _payment_currency(obj, state, column)
    attr = CURRENCY_COLUMN_OF.get((table, column))
    if attr is not None:
        return _code(obj, attr)
    if table in PARENT_OF:
        parent = _parent_row(state, PARENT_OF[table])
        if parent is None:
            return _UNKNOWN
        return _code(parent, "currency")
    if "currency" in state.mapper.columns:
        return _code(obj, "currency")
    return _UNKNOWN


def _currency_attr(table: str, column: str, mapper) -> str | None:
    """The attribute on the row itself that governs ``column``'s grid."""
    attr = CURRENCY_COLUMN_OF.get((table, column))
    if attr is not None:
        return attr
    if table not in PARENT_OF and "currency" in mapper.columns:
        return "currency"
    return None


def _changed(state, key: str) -> bool:
    return key in state.mapper.attrs and bool(state.attrs[key].history.added)


def round_money_on(obj, *, all_money: bool = False) -> None:
    """Round ``obj``'s written money attributes onto their currency's grid.

    A money attribute is rounded when it is written, and also when the code
    that governs it changes in the same flush (a KWD ``1234.567`` whose row is
    re-coded to USD is put on the cent grid rather than kept as a USD figure
    with a third place). ``all_money`` re-rounds every money attribute: a
    line item whose parent's currency changed."""
    state = sa_inspect(obj)
    mapper = state.mapper
    table = getattr(mapper.local_table, "name", None)
    if table is None:
        return
    fresh = state.pending or state.transient
    for prop in mapper.column_attrs:
        column = prop.columns[0]
        if not _is_money(column):
            continue
        key = prop.key
        if not (fresh or all_money or state.attrs[key].history.added):
            governing = _currency_attr(table, column.name, mapper)
            if governing is None or not _changed(state, governing):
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


def round_money_values(model, values: dict) -> dict:
    """``values`` for a Core ``insert(model).values(...)`` with each money
    column rounded onto its currency's grid — the flush hook's rule for a write
    that never passes through the ORM flush (decisions §823). Only the row's
    own code column is consulted (no parent lookup)."""
    mapper = sa_inspect(model)
    table = mapper.local_table.name
    out = dict(values)
    for prop in mapper.column_attrs:
        column = prop.columns[0]
        if not _is_money(column) or prop.key not in out:
            continue
        value = out[prop.key]
        if not isinstance(value, Decimal | int) or isinstance(value, bool):
            continue
        value = Decimal(value)
        if not value.is_finite():
            continue
        attr = _currency_attr(table, column.name, mapper)
        if attr is None:
            continue
        # A key the insert omits takes its column default; a NULL or blank
        # code is no grid, so the figure keeps three places (see `_code`).
        code = out[attr] if attr in out else _scalar_default(mapper, attr)
        if not code:
            continue
        rounded = value.quantize(input_step(code), rounding=ROUND_HALF_UP)
        if rounded != value:
            out[prop.key] = rounded
    return out


def _children_in_session(session, parent):
    """Line-item rows already in ``session`` whose parent is ``parent``."""
    parent_mapper = sa_inspect(parent).mapper
    pk = sa_inspect(parent).identity
    if pk is None:
        return
    for child in list(session.identity_map.values()) + list(session.new):
        child_state = sa_inspect(child)
        table = getattr(child_state.mapper.local_table, "name", None)
        rel_name = PARENT_OF.get(table)
        if rel_name is None or rel_name not in child_state.mapper.relationships:
            continue
        rel = child_state.mapper.relationships[rel_name]
        if not parent_mapper.isa(rel.mapper):
            continue
        local = list(rel.local_columns)
        if len(local) != 1:
            continue
        fk = child_state.dict.get(child_state.mapper.get_property_by_column(local[0]).key)
        if fk == pk[0]:
            yield child


@event.listens_for(Session, "before_flush")
def _round_money(session, flush_context, instances) -> None:  # noqa: ARG001
    dirty = list(session.dirty)
    for obj in list(session.new) + dirty:
        round_money_on(obj)
    for obj in dirty:
        if _changed(sa_inspect(obj), "currency"):
            for child in _children_in_session(session, obj):
                round_money_on(child, all_money=True)

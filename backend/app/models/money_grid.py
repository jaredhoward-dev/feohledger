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
item's invoice / PO / requisition / contract; a payment's invoice; a card
rebate's virtual card), else, for a payment run, the one currency its
payments' invoices share (the run-creation guard refuses a run spanning two).
A parent is read from memory when the session holds it (the loaded
relationship, else the session's own copy by foreign key: identity map, or
pending in ``session.new``) and otherwise looked up by primary key inside the
flush, once per parent per flush. ``before_flush`` runs on the sync session
inside the async session's greenlet, so that lookup is an ordinary
``session.execute`` under ``no_autoflush`` (decisions §846).

A row whose currency still cannot be known (its parent does not exist, a run
with no payments yet or whose legs disagree) keeps the column's three places,
never cents: rounding it to cents would drop the fils of a dinar amount, which
is the defect this replaces. So does a row whose governing code is NULL or
blank (an intake invoice before its currency is known): no grid is known yet,
and the flush that sets the real code re-rounds it. A currency-less settlement
rounds on the leg the verifier compared it on, when every leg it could have
matched shares one grid. A payment run is first written before its payments
(it needs the run's id), so the flush that adds a payment to a run re-rounds
the run's total once its currency is known.

When a row's currency changes in a flush, every money figure it governs is
re-rounded onto the new grid: its in-session line items in memory, and the
lines the session does not hold by one ``UPDATE ... SET x = round(x, places)``
per line table in the same flush. A payment's amount and a card rebate are
records of money sent or earned and are never re-graded (decisions §849). The PATCH
door refuses such a re-code when it would lose a place
(``api/invoices.refuse_places_beyond_currency``); this is the backstop for
every other writer.

A Core ``insert(...).values(...)`` never reaches this hook; such a writer
passes its values through :func:`round_money_values`. Only plain numbers are
touched; a SQL expression is left to the database (decisions §823).
"""

from __future__ import annotations

from decimal import ROUND_HALF_UP, Decimal

from sqlalchemy import Numeric, event, func, or_, select, update
from sqlalchemy import inspect as sa_inspect
from sqlalchemy.orm import Session
from sqlalchemy.orm.attributes import NO_VALUE

from app.utils.minor_units import input_places, input_step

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

#: A table with no code of its own and no relationship to its parent, by the
#: foreign key and model whose ``currency`` its money is in: a payment's
#: ``amount`` is its invoice's currency (the verifier's target leg); a card
#: rebate is earned on, and paid in, its card's currency (decisions §846).
FK_PARENT_OF: dict[str, tuple[str, str, str]] = {
    "payments": ("invoice_id", "app.models.invoice", "Invoice"),
    "card_rebates": ("virtual_card_id", "app.models.virtual_card", "VirtualCard"),
}

#: The key under which one flush caches the parent codes it looked up.
_LOOKUP_CACHE = "money_grid.currency_lookups"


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


def _parent_ref(state, table: str):
    """``(parent_mapper, pk, loaded_parent)`` for a row whose money is in its
    parent's currency, else ``None``. ``loaded_parent`` is the relationship's
    already-loaded value, when there is one (never a lazy load)."""
    mapper = state.mapper
    rel_name = PARENT_OF.get(table)
    if rel_name is not None:
        if rel_name not in mapper.relationships:
            return None
        rel = mapper.relationships[rel_name]
        loaded = state.attrs[rel_name].loaded_value
        if loaded is not NO_VALUE and loaded is not None:
            return rel.mapper, None, loaded
        local = list(rel.local_columns)
        if len(local) != 1:
            return None
        fk = state.dict.get(mapper.get_property_by_column(local[0]).key)
        return rel.mapper, fk, None
    spec = FK_PARENT_OF.get(table)
    if spec is None:
        return None
    import importlib

    fk_key, module, name = spec
    parent_cls = getattr(importlib.import_module(module), name)
    return sa_inspect(parent_cls), state.dict.get(fk_key), None


def _lookup_code(session, parent_mapper, pk):
    """The ``currency`` the database holds for ``parent_mapper`` row ``pk``,
    else ``_UNKNOWN`` (no session to ask, no such row, or a NULL / blank code).

    Called from inside ``before_flush``: the sync session there runs in the
    async session's greenlet, so ``execute`` is ordinary IO, and
    ``no_autoflush`` keeps the read from re-entering the flush. One query per
    parent per flush (``_LOOKUP_CACHE``, cleared by the hook)."""
    if session is None or pk is None:
        return _UNKNOWN
    cache = session.info.setdefault(_LOOKUP_CACHE, {})
    key = (parent_mapper.class_, pk)
    if key not in cache:
        pk_col = parent_mapper.primary_key[0]
        currency_col = parent_mapper.columns["currency"]
        with session.no_autoflush:
            cache[key] = session.execute(
                select(currency_col).where(pk_col == pk)
            ).scalar_one_or_none()
    return cache[key] or _UNKNOWN


def _parent_code(state, table: str):
    """The code a row's parent holds: from memory when the session has the
    parent with its ``currency`` loaded, else looked up (``_lookup_code``)."""
    ref = _parent_ref(state, table)
    if ref is None:
        return _UNKNOWN
    parent_mapper, pk, parent = ref
    if parent is None:
        parent = _session_instance(state.session, parent_mapper, pk)
    if parent is not None:
        code = _code(parent, "currency")
        parent_state = sa_inspect(parent)
        in_memory = (
            parent_state.pending or parent_state.transient or "currency" in parent_state.dict
        )
        if code is not _UNKNOWN or in_memory:
            return code
        pk = parent_state.identity[0] if parent_state.identity else pk
    return _lookup_code(state.session, parent_mapper, pk)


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
    return _parent_code(state, "payments")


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


def _run_currency(state):
    """The one currency a payment run's legs share, else ``_UNKNOWN``.

    ``payment_runs`` has no code of its own: its total sums payments that are
    each in their invoice's currency, and run creation refuses a run spanning
    two (``services/payment_runs.one_currency``). The legs are the payments
    this session holds for the run (pending ones included) plus the ones the
    database already has. No legs, a leg whose invoice has no code, or legs
    that disagree (a legacy run) is no grid: the total keeps three places."""
    session = state.session
    run_id = state.identity[0] if state.identity else state.dict.get("id")
    if session is None or run_id is None:
        return _UNKNOWN
    codes: set = set()
    for obj in list(session.identity_map.values()) + list(session.new):
        leg = sa_inspect(obj)
        if getattr(leg.mapper.local_table, "name", None) != "payments":
            continue
        if leg.dict.get("payment_run_id") != run_id:
            continue
        codes.add(_payment_invoice_currency(leg))
    if not (state.pending or state.transient):
        cache = session.info.setdefault(_LOOKUP_CACHE, {})
        key = ("payment_runs", run_id)
        if key not in cache:
            from app.models.invoice import Invoice
            from app.models.payment import Payment

            with session.no_autoflush:
                cache[key] = set(
                    session.execute(
                        select(Invoice.currency)
                        .join(Payment, Payment.invoice_id == Invoice.id)
                        .where(Payment.payment_run_id == run_id)
                    ).scalars()
                )
        codes |= {code or _UNKNOWN for code in cache[key]}
    if not codes or _UNKNOWN in codes:
        return _UNKNOWN
    distinct = {code.upper() for code in codes}
    return next(iter(distinct)) if len(distinct) == 1 else _UNKNOWN


def _currency_for(obj, state, table: str, column: str):
    """The code ``column`` of ``obj`` is in, or ``_UNKNOWN``."""
    if table == "payments":
        return _payment_currency(obj, state, column)
    attr = CURRENCY_COLUMN_OF.get((table, column))
    if attr is not None:
        return _code(obj, attr)
    if table in PARENT_OF or table in FK_PARENT_OF:
        return _parent_code(state, table)
    if table == "payment_runs":
        return _run_currency(state)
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


def _child_link(child_mapper):
    """``(parent_mapper, fk_key, fk_column)`` when ``child_mapper`` is a line
    table whose money is re-graded with its parent's currency (``PARENT_OF``),
    else ``None``. ``fk_key`` is the child attribute holding the parent's key.

    ``FK_PARENT_OF``'s rows are deliberately not here: a payment's ``amount``
    records what was sent and a card rebate what was earned, so neither is
    ever re-graded when its parent's code changes (the PATCH door refuses
    re-coding an invoice that has a payment, decisions §849)."""
    table = getattr(child_mapper.local_table, "name", None)
    rel_name = PARENT_OF.get(table)
    if rel_name is None or rel_name not in child_mapper.relationships:
        return None
    rel = child_mapper.relationships[rel_name]
    local = list(rel.local_columns)
    if len(local) != 1:
        return None
    return rel.mapper, child_mapper.get_property_by_column(local[0]).key, local[0]


#: Per parent class: ``[(child_mapper, fk_key, fk_column, money_keys, columns)]``.
_CHILD_SPECS: dict[type, list] = {}


def _child_specs(parent_mapper):
    """Every line table whose money ``parent_mapper``'s ``currency`` governs,
    with its money columns (attribute keys, and the columns)."""
    specs = _CHILD_SPECS.get(parent_mapper.class_)
    if specs is None:
        specs = []
        for child_mapper in parent_mapper.registry.mappers:
            link = _child_link(child_mapper)
            if link is None or not parent_mapper.isa(link[0]):
                continue
            props = [
                prop
                for prop in child_mapper.column_attrs
                if _is_money(prop.columns[0])
                and (child_mapper.local_table.name, prop.columns[0].name) not in CURRENCY_COLUMN_OF
            ]
            if props:
                keys = [prop.key for prop in props]
                columns = [prop.columns[0] for prop in props]
                specs.append((child_mapper, link[1], link[2], keys, columns))
        _CHILD_SPECS[parent_mapper.class_] = specs
    return specs


def _children_in_session(session, parent):
    """Line rows already in ``session`` whose parent is ``parent`` (by the
    foreign key the session holds for them)."""
    parent_mapper = sa_inspect(parent).mapper
    pk = sa_inspect(parent).identity
    if pk is None:
        return
    for child in list(session.identity_map.values()) + list(session.new):
        child_state = sa_inspect(child)
        link = _child_link(child_state.mapper)
        if link is None or not parent_mapper.isa(link[0]):
            continue
        if child_state.dict.get(link[1]) == pk[0]:
            yield child


def _re_round_stored_children(session, parent) -> None:
    """Re-round, in the database, the money of ``parent``'s lines the session
    does not round in memory, onto the grid of ``parent``'s new ``currency``.

    The in-session lines are re-rounded in memory (``round_money_on``) and
    written by this flush; a line the session never loaded would otherwise
    keep the figure it was stored at — a USD line at ``12.345`` after its
    invoice's code went from NULL to USD, which the ERP later refuses
    (decisions §849). One ``UPDATE`` per line table, in the caller's
    transaction: ``round(x, places)`` is half away from zero on ``numeric``,
    the hook's ``ROUND_HALF_UP``, and ``places`` is ``input_places`` — the
    grid ``input_step`` names.

    Excluded, so each row has one writer: a held row whose money attributes
    are all loaded (rounded in memory, written by this flush), and a held row
    whose loaded foreign key names another parent (this flush moves it; it is
    not on this parent's grid). A held row with any money attribute expired or
    deferred is included: memory cannot round what it does not hold."""
    state = sa_inspect(parent)
    if not state.identity:
        return
    code = _code(parent, "currency")
    if code is _UNKNOWN:
        return
    places = input_places(code)
    parent_pk = state.identity[0]
    for child_mapper, fk_key, fk_column, keys, columns in _child_specs(state.mapper):
        held = []
        for obj in session.identity_map.values():
            obj_state = sa_inspect(obj)
            if not (obj_state.mapper.isa(child_mapper) and obj_state.identity):
                continue
            moving = fk_key in obj_state.dict and obj_state.dict[fk_key] != parent_pk
            loaded = fk_key in obj_state.dict and all(k in obj_state.dict for k in keys)
            if moving or loaded:
                held.append(obj_state.identity[0])
        table = child_mapper.local_table
        pk_column = child_mapper.primary_key[0]
        stmt = (
            update(table)
            .where(fk_column == parent_pk)
            .where(or_(*(col != func.round(col, places) for col in columns)))
            .values({col.name: func.round(col, places) for col in columns})
        )
        if held:
            stmt = stmt.where(pk_column.not_in(held))
        with session.no_autoflush:
            session.execute(stmt)


def _runs_joined(session, obj):
    """The in-session payment run ``obj`` (a payment) joins in this flush.

    A run is written before its payments exist (they need its id), so its
    currency is not known when its total is first flushed; the flush that adds
    a payment to it is where that total gets its grid."""
    state = sa_inspect(obj)
    if getattr(state.mapper.local_table, "name", None) != "payments":
        return None
    if not (state.pending or state.transient or _changed(state, "payment_run_id")):
        return None
    run_id = state.dict.get("payment_run_id")
    if run_id is None:
        return None
    from app.models.payment import PaymentRun

    return _session_instance(session, sa_inspect(PaymentRun), run_id)


@event.listens_for(Session, "before_flush")
def _round_money(session, flush_context, instances) -> None:  # noqa: ARG001
    session.info.pop(_LOOKUP_CACHE, None)
    try:
        dirty = list(session.dirty)
        new_and_dirty = list(session.new) + dirty
        for obj in new_and_dirty:
            round_money_on(obj)
        for obj in dirty:
            if _changed(sa_inspect(obj), "currency"):
                for child in _children_in_session(session, obj):
                    round_money_on(child, all_money=True)
                _re_round_stored_children(session, obj)
        runs = {}
        for obj in new_and_dirty:
            run = _runs_joined(session, obj)
            if run is not None:
                runs[id(run)] = run
        for run in runs.values():
            round_money_on(run, all_money=True)
    finally:
        session.info.pop(_LOOKUP_CACHE, None)

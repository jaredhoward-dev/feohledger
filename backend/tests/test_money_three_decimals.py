"""Three-decimal currencies keep their third decimal end to end (decisions §823).

Pins the pure halves: the exponent helpers, the invoice schema's per-currency
place limit, and the flush hook that rounds each money value to its
currency's grid now that the columns no longer round to cents for everyone.
The migration's realdb half is `test_migration_0183_money_three_decimals.py`.
"""

from __future__ import annotations

from decimal import ROUND_HALF_UP, Decimal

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


#: Money columns a later migration added, already `Numeric(18, 3)` when created,
#: so 0183 (which widened the ones that existed then) does not list them. A new
#: money column is named here with its migration.
MONEY_COLUMNS_SINCE_0183: dict[str, set[str]] = {
    "payments": {"usd_reported_amount"},  # 0192 (decisions §901)
    "tax_1099_filed_forms": {"amount"},  # 0210 (decisions §984)
}


def test_every_money_column_is_eighteen_three():
    """No `Numeric(15, 2)` money column survives: a new one would round a fils
    amount away again. Migration 0183 lists the columns it widened, and
    `MONEY_COLUMNS_SINCE_0183` the ones created since."""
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
    expected = {t: set(cols) for t, cols in mig.MONEY_COLUMNS.items()}
    for table, cols in MONEY_COLUMNS_SINCE_0183.items():
        expected.setdefault(table, set()).update(cols)
    assert found == expected


def test_every_statement_money_column_is_twenty_one_three():
    """No `Numeric(18, 2)` statement column survives either: a KWD bank line
    or statement figure would be rounded to the cent again. Migration 0184
    lists exactly these columns, all read through `Money` (decisions §826)."""
    import importlib.util
    from pathlib import Path

    from app.models.money_grid import STATEMENT_MONEY_NUMERIC, Money

    path = (
        Path(__file__).resolve().parents[1] / "alembic/versions/0184_bank_money_three_decimals.py"
    )
    spec = importlib.util.spec_from_file_location("_mig_0184_shape", path)
    mig = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mig)

    found: dict[str, set[str]] = {}
    for table in Base.metadata.tables.values():
        for col in table.columns:
            if not isinstance(col.type, Numeric):
                continue
            assert (col.type.precision, col.type.scale) != (18, 2), f"{table.name}.{col.name}"
            if (col.type.precision, col.type.scale) == STATEMENT_MONEY_NUMERIC:
                assert isinstance(col.type, Money), f"{table.name}.{col.name}"
                found.setdefault(table.name, set()).add(col.name)
    assert found == {t: set(cols) for t, cols in mig.MONEY_COLUMNS.items()}
    assert mig.NEW == STATEMENT_MONEY_NUMERIC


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


def test_a_patch_without_its_currency_is_left_to_the_handler():
    """The body alone cannot know the invoice's code: three places pass the
    schema and `refuse_places_beyond_currency` judges them against the code
    the invoice will have (decisions §823). Four never pass."""
    assert InvoiceUpdate(amount="1.23").amount == Decimal("1.23")
    assert InvoiceUpdate(amount="1.234").amount == Decimal("1.234")
    with pytest.raises(ValidationError):
        InvoiceUpdate(amount="1.2345")
    assert InvoiceUpdate(amount="1.234", currency="OMR").amount == Decimal("1.234")
    with pytest.raises(ValidationError, match="more decimal places"):
        InvoiceUpdate(amount="1.234", currency="USD")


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
    """A payment's code is its invoice's: with the invoice not in memory,
    rounding it to cents would drop a dinar payment's fils, so it is left to
    the column."""
    p = Payment(amount=Decimal("1.234"))
    round_money_on(p)
    assert p.amount == Decimal("1.234")


# --- parents found in the session, never by a query --------------------------


def _persistent(session, obj):
    """Attach ``obj`` as if loaded from the database (identity map), no IO."""
    from sqlalchemy.orm import make_transient_to_detached

    make_transient_to_detached(obj)
    session.add(obj)
    return obj


def _flush_hook(session):
    from app.models.money_grid import _round_money

    _round_money(session, None, None)


def _session():
    """A session with no database: it records the statements the hook would
    send (the stored-children re-round, decisions §849) instead of running
    them. A parent lookup would fail here, so these tests hold every parent."""
    from sqlalchemy.orm import Session

    class _Recording(Session):
        def __init__(self):
            super().__init__()
            self.sent = []

        def execute(self, statement, *args, **kwargs):
            self.sent.append(statement)

    return _Recording()


def _re_rounds(session):
    """``(table, rounded columns, compiled SQL)`` per UPDATE the hook sent."""
    import re

    from sqlalchemy.dialects import postgresql

    out = []
    for stmt in session.sent:
        if getattr(stmt, "is_update", False):
            sql = str(stmt.compile(dialect=postgresql.dialect()))
            set_clause = sql.split(" SET ", 1)[1].split(" WHERE ", 1)[0]
            cols = sorted(re.findall(r"(\w+)=round\(", set_clause))
            out.append((stmt.table.name, cols, sql))
    return out


def test_a_line_built_with_the_foreign_key_only_rounds_on_its_loaded_invoice():
    """Production builds lines as `InvoiceLineItem(invoice_id=...)` (extraction,
    PUT line-items, the portal): the parent is found in the identity map."""
    import uuid

    s = _session()
    usd = _persistent(s, Invoice(id=uuid.uuid4(), amount=Decimal("1"), currency="USD"))
    kwd = _persistent(s, Invoice(id=uuid.uuid4(), amount=Decimal("1"), currency="KWD"))
    a = InvoiceLineItem(invoice_id=usd.id, total=Decimal("9.876"), unit_price=Decimal("1.005"))
    b = InvoiceLineItem(invoice_id=kwd.id, total=Decimal("9.876"), unit_price=Decimal("1.0005"))
    s.add_all([a, b])
    _flush_hook(s)
    assert (a.total, a.unit_price) == (Decimal("9.88"), Decimal("1.01"))
    assert (b.total, b.unit_price) == (Decimal("9.876"), Decimal("1.001"))


def test_a_line_whose_invoice_is_pending_in_the_same_flush_rounds_on_it():
    import uuid

    s = _session()
    inv = Invoice(id=uuid.uuid4(), amount=Decimal("1"), currency="USD")
    line = InvoiceLineItem(invoice_id=inv.id, total=Decimal("2.345"))
    s.add_all([inv, line])
    _flush_hook(s)
    assert line.total == Decimal("2.35")


def test_a_row_outside_any_session_keeps_three_places():
    """With no session there is nothing to ask for the parent's code, so the
    figure is never put on a guessed grid. In a flush the parent is looked up
    (`test_*_not_in_the_session_*` below, against Postgres)."""
    import uuid

    line = InvoiceLineItem(invoice_id=uuid.uuid4(), total=Decimal("2.345"))
    round_money_on(line)
    assert line.total == Decimal("2.345")


def test_a_po_line_built_with_the_foreign_key_only_rounds_on_its_po():
    import uuid

    from app.models.procurement import POLineItem, PurchaseOrder

    s = _session()
    po = _persistent(s, PurchaseOrder(id=uuid.uuid4(), total=Decimal("1"), currency="EUR"))
    dinar = _persistent(s, PurchaseOrder(id=uuid.uuid4(), total=Decimal("1"), currency="BHD"))
    a = POLineItem(po_id=po.id, unit_price=Decimal("3.335"), total=Decimal("6.675"))
    b = POLineItem(po_id=dinar.id, unit_price=Decimal("3.335"))
    s.add_all([a, b])
    _flush_hook(s)
    assert (a.unit_price, a.total) == (Decimal("3.34"), Decimal("6.68"))
    assert b.unit_price == Decimal("3.335")


def test_a_currency_change_re_rounds_the_figures_it_governs():
    """Re-coding a KWD 1234.567 invoice to USD in a flush (any writer but the
    PATCH door, which refuses it) puts the untouched figures on the cent grid,
    its lines included, never a USD amount with a third place."""
    import uuid

    s = _session()
    inv = _persistent(
        s,
        Invoice(
            id=uuid.uuid4(),
            amount=Decimal("1234.567"),
            tax_amount=Decimal("12.345"),
            currency="KWD",
            reporting_amount=Decimal("4016.123"),
            reporting_currency="KWD",
        ),
    )
    line = _persistent(
        s, InvoiceLineItem(id=uuid.uuid4(), invoice_id=inv.id, total=Decimal("9.876"))
    )
    other = _persistent(
        s, InvoiceLineItem(id=uuid.uuid4(), invoice_id=uuid.uuid4(), total=Decimal("9.876"))
    )
    inv.currency = "USD"
    _flush_hook(s)
    assert inv.amount == Decimal("1234.57")
    assert inv.tax_amount == Decimal("12.35")
    # Governed by its own code, which did not change.
    assert inv.reporting_amount == Decimal("4016.123")
    assert line.total == Decimal("9.88")
    assert other.total == Decimal("9.876")
    # The lines and payments the session does not hold are re-rounded in the
    # database, sparing the rows the session holds (decisions §849).
    # A payment is a record of what was sent and is never re-graded.
    sent = {table: (cols, sql) for table, cols, sql in _re_rounds(s)}
    assert set(sent) == {"invoice_line_items"}
    assert {"total", "unit_price"} <= set(sent["invoice_line_items"][0])
    assert "NOT IN" in sent["invoice_line_items"][1]


def test_a_currency_change_on_a_pending_or_code_less_parent_sends_nothing():
    """A parent not yet in the database has no stored children, and a code
    going to NULL is no grid: neither re-rounds anything in the database."""
    import uuid

    s = _session()
    s.add(Invoice(id=uuid.uuid4(), amount=Decimal("1"), currency="USD"))
    gone = _persistent(s, Invoice(id=uuid.uuid4(), amount=Decimal("1"), currency="USD"))
    gone.currency = None
    _flush_hook(s)
    assert _re_rounds(s) == []


def test_an_untouched_row_is_not_re_rounded():
    import uuid

    s = _session()
    inv = _persistent(s, Invoice(id=uuid.uuid4(), amount=Decimal("1.234"), currency="USD"))
    inv.notes = "edited"
    _flush_hook(s)
    assert inv.amount == Decimal("1.234")


def test_a_payment_rounds_on_its_invoice_in_the_session():
    import uuid

    s = _session()
    usd = _persistent(s, Invoice(id=uuid.uuid4(), amount=Decimal("1"), currency="USD"))
    kwd = _persistent(s, Invoice(id=uuid.uuid4(), amount=Decimal("1"), currency="KWD"))
    a = Payment(invoice_id=usd.id, amount=Decimal("12.345"))
    b = Payment(invoice_id=kwd.id, amount=Decimal("12.345"))
    s.add_all([a, b])
    _flush_hook(s)
    assert a.amount == Decimal("12.35")
    assert b.amount == Decimal("12.345")


def test_a_settlement_with_no_reported_currency_rounds_on_the_leg_the_verifier_used():
    """The verifier compared a currency-less settlement on the invoice's grid;
    the hook used to round it to cents, so a KWD 1.234 settled read 1.23."""
    import uuid

    s = _session()
    kwd = _persistent(s, Invoice(id=uuid.uuid4(), amount=Decimal("1.234"), currency="KWD"))
    usd = _persistent(s, Invoice(id=uuid.uuid4(), amount=Decimal("1"), currency="USD"))
    p = _persistent(
        s, Payment(id=uuid.uuid4(), invoice_id=kwd.id, amount=Decimal("1.234"), source_amount=None)
    )
    q = _persistent(
        s, Payment(id=uuid.uuid4(), invoice_id=usd.id, amount=Decimal("12.35"), source_amount=None)
    )
    # A USD invoice paid from a KWD source: the settlement could be either leg.
    r = _persistent(
        s,
        Payment(
            id=uuid.uuid4(),
            invoice_id=usd.id,
            amount=Decimal("12.35"),
            source_amount=Decimal("3.789"),
            source_currency="KWD",
        ),
    )
    p.settled_amount, p.settled_currency = Decimal("1.234"), None
    q.settled_amount, q.settled_currency = Decimal("12.345"), None
    r.settled_amount, r.settled_currency = Decimal("3.789"), None
    _flush_hook(s)
    assert p.settled_amount == Decimal("1.234")
    assert q.settled_amount == Decimal("12.35")
    assert r.settled_amount == Decimal("3.789")
    assert r.source_amount == Decimal("3.789")


def test_a_core_insert_rounds_its_values_onto_the_row_currency():
    """`insert_card_txn_once` writes through `pg_insert(...).values(...)`,
    which no flush hook sees: a USD feed row of 12.345 was stored as such."""
    from app.models.expense import CorporateCardTransaction
    from app.models.money_grid import round_money_values

    usd = round_money_values(
        CorporateCardTransaction, {"amount": Decimal("12.345"), "currency": "USD"}
    )
    kwd = round_money_values(
        CorporateCardTransaction, {"amount": Decimal("12.3456"), "currency": "KWD"}
    )
    none = round_money_values(CorporateCardTransaction, {"amount": Decimal("12.345")})
    assert usd["amount"] == Decimal("12.35")
    assert kwd["amount"] == Decimal("12.346")
    assert none["amount"] == Decimal("12.35")  # the column default, USD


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


# --- a NULL code is no grid (intake before the currency is known) -------------


def test_a_null_code_keeps_three_places_until_a_real_code_arrives():
    """Email / portal intake creates an invoice with no currency; extraction
    then writes 1234.567. Rounding that to cents at the NULL flush, then
    learning it is KWD, stored a payable 7 fils short. A NULL code is no grid:
    the figure keeps its places, and the flush that sets the code rounds it."""
    import uuid

    s = _session()
    inv = _persistent(s, Invoice(id=uuid.uuid4(), amount=Decimal("1"), currency=None))
    line = _persistent(s, InvoiceLineItem(id=uuid.uuid4(), invoice_id=inv.id))
    inv.amount = Decimal("1234.567")
    line.total = Decimal("10.005")
    fk_only = InvoiceLineItem(invoice_id=inv.id, unit_price=Decimal("2.345"))
    s.add(fk_only)
    _flush_hook(s)
    assert (inv.amount, line.total, fk_only.unit_price) == (
        Decimal("1234.567"),
        Decimal("10.005"),
        Decimal("2.345"),
    )
    inv.currency = "KWD"
    _flush_hook(s)
    assert (inv.amount, line.total) == (Decimal("1234.567"), Decimal("10.005"))
    # A two-decimal code, when it arrives, is the backstop's to round.
    inv.currency = "USD"
    _flush_hook(s)
    assert (inv.amount, line.total) == (Decimal("1234.57"), Decimal("10.01"))


def test_a_blank_code_is_no_grid_either():
    inv = Invoice(amount=Decimal("1.234"), currency="")
    round_money_on(inv)
    assert inv.amount == Decimal("1.234")


def test_a_payment_on_a_code_less_invoice_keeps_three_places():
    import uuid

    s = _session()
    inv = _persistent(s, Invoice(id=uuid.uuid4(), amount=Decimal("1"), currency=None))
    p = Payment(invoice_id=inv.id, amount=Decimal("12.345"))
    s.add(p)
    _flush_hook(s)
    assert p.amount == Decimal("12.345")


def test_a_card_row_with_a_null_code_keeps_three_places_but_an_unset_one_takes_the_default():
    from app.models.expense import CorporateCardTransaction
    from app.models.money_grid import round_money_values

    explicit_null = CorporateCardTransaction(amount=Decimal("12.345"), currency=None)
    unset = CorporateCardTransaction(amount=Decimal("12.345"))
    round_money_on(explicit_null)
    round_money_on(unset)
    assert explicit_null.amount == Decimal("12.345")
    assert unset.amount == Decimal("12.35")  # inserted as the column default, USD
    core_null = round_money_values(
        CorporateCardTransaction, {"amount": Decimal("12.345"), "currency": None}
    )
    assert core_null["amount"] == Decimal("12.345")


@pytest.mark.asyncio
async def test_a_null_coded_invoice_keeps_its_fils_across_two_real_flushes(realdb):
    """The same scenario through Postgres: a NULL-coded write flushed, then KWD."""
    from sqlalchemy import select

    mk = realdb.sessionmaker("a")
    async with realdb.client(key="a", role="admin") as c:
        created = await c.post(
            "/api/invoices",
            json={
                "invoice_number": "NULL-FILS-1",
                "vendor": "Intake",
                "amount": "1.00",
                "currency": "USD",
            },
        )
        assert created.status_code == 201, created.text
        inv_id = created.json()["id"]
    async with mk() as s:
        inv = (await s.execute(select(Invoice).where(Invoice.id == inv_id))).scalar_one()
        inv.currency = None
        inv.amount = Decimal("1234.567")
        await s.flush()
        inv.currency = "KWD"
        await s.commit()
    async with mk() as s:
        stored = (await s.execute(select(Invoice.amount).where(Invoice.id == inv_id))).scalar_one()
    assert stored == Decimal("1234.567")


@pytest.mark.asyncio
async def test_a_patch_that_codes_a_null_invoice_refuses_a_figure_off_the_new_grid(realdb):
    """NULL → USD over a 1234.567 nobody re-entered is a 422 naming the field,
    never a silent round of a figure the user can see; the same PATCH stating
    the amount on the cent grid goes through (decisions §823)."""
    from sqlalchemy import select, update

    mk = realdb.sessionmaker("a")
    async with realdb.client(key="a", role="admin") as c:
        created = await c.post(
            "/api/invoices",
            json={
                "invoice_number": "NULL-FILS-2",
                "vendor": "Intake",
                "amount": "1.00",
                "currency": "USD",
            },
        )
        assert created.status_code == 201, created.text
        inv_id = created.json()["id"]
        async with mk() as s:
            await s.execute(
                update(Invoice)
                .where(Invoice.id == inv_id)
                .values(currency=None, amount=Decimal("1234.567"))
            )
            await s.commit()
        refused = await c.patch(f"/api/invoices/{inv_id}", json={"currency": "USD"})
        assert refused.status_code == 422, refused.text
        assert refused.json()["detail"][0]["loc"] == ["body", "amount"]
        async with mk() as s:
            kept = (await s.execute(select(Invoice).where(Invoice.id == inv_id))).scalar_one()
        assert (kept.currency, kept.amount) == (None, Decimal("1234.567"))
        restated = await c.patch(
            f"/api/invoices/{inv_id}", json={"currency": "USD", "amount": "1234.57"}
        )
        assert restated.status_code == 200, restated.text
    async with mk() as s:
        done = (await s.execute(select(Invoice).where(Invoice.id == inv_id))).scalar_one()
    assert (done.currency, done.amount) == ("USD", Decimal("1234.57"))


# --- parents not in the session, and the rows with no code (decisions §846) ---


async def _default_entity_id(s):
    from sqlalchemy import select

    from app.models.entity import Entity

    return (await s.execute(select(Entity.id).where(Entity.is_default))).scalar_one()


async def _seed_invoices(mk, org_id, *codes):
    """One approved invoice per code, committed; returns their ids in order."""
    import uuid

    from app.models.invoice import InvoiceStatus

    async with mk() as s:
        ent = await _default_entity_id(s)
        rows = [
            Invoice(
                organization_id=org_id,
                entity_id=ent,
                invoice_number=f"GRID-{uuid.uuid4().hex[:8]}",
                vendor_name="Grid Vendor",
                amount=Decimal("100"),
                currency=code,
                status=InvoiceStatus.approved,
            )
            for code in codes
        ]
        s.add_all(rows)
        await s.commit()
        return [r.id for r in rows], ent


async def _stored(mk, column, pk_column, pk):
    from sqlalchemy import select

    async with mk() as s:
        return (await s.execute(select(column).where(pk_column == pk))).scalar_one()


@pytest.mark.asyncio
async def test_a_line_item_whose_invoice_is_not_in_the_session_rounds_on_it(realdb):
    """Built with only `invoice_id=` in a session that never loaded the
    invoice: the hook looks the invoice's code up inside the flush."""
    mk = realdb.sessionmaker("a")
    (usd, kwd), _ent = await _seed_invoices(mk, realdb.info("a").org_id, "USD", "KWD")
    async with mk() as s:
        a = InvoiceLineItem(invoice_id=usd, total=Decimal("9.87654"))
        b = InvoiceLineItem(invoice_id=kwd, total=Decimal("9.87654"))
        s.add_all([a, b])
        await s.commit()
    assert await _stored(mk, InvoiceLineItem.total, InvoiceLineItem.id, a.id) == Decimal("9.88")
    assert await _stored(mk, InvoiceLineItem.total, InvoiceLineItem.id, b.id) == Decimal("9.877")


@pytest.mark.asyncio
async def test_a_payment_whose_invoice_is_not_in_the_session_rounds_on_it(realdb):
    mk = realdb.sessionmaker("a")
    org_id = realdb.info("a").org_id
    (usd, kwd), ent = await _seed_invoices(mk, org_id, "USD", "KWD")
    async with mk() as s:
        a = Payment(invoice_id=usd, entity_id=ent, amount=Decimal("12.34567"), status="pending")
        b = Payment(invoice_id=kwd, entity_id=ent, amount=Decimal("12.34567"), status="pending")
        s.add_all([a, b])
        await s.commit()
    assert await _stored(mk, Payment.amount, Payment.id, a.id) == Decimal("12.35")
    assert await _stored(mk, Payment.amount, Payment.id, b.id) == Decimal("12.346")


@pytest.mark.asyncio
async def test_a_card_rebate_rounds_on_its_cards_currency(realdb):
    """A rebate has no code: it is in its card's currency, read from the
    session's card or looked up when the card is not in the session."""
    import uuid

    from app.models.virtual_card import CardRebate, VirtualCard

    mk = realdb.sessionmaker("a")
    org_id = realdb.info("a").org_id
    (usd, kwd, kwd2), ent = await _seed_invoices(mk, org_id, "USD", "KWD", "KWD")

    def card(inv, code):
        return VirtualCard(
            invoice_id=inv,
            organization_id=org_id,
            entity_id=ent,
            card_provider="mock",
            provider_card_id=f"card_{uuid.uuid4().hex[:10]}",
            amount_limit=Decimal("100"),
            currency=code,
            status="charged",
        )

    def rebate(card_id):
        return CardRebate(
            virtual_card_id=card_id,
            amount=Decimal("1.23456"),
            rate=Decimal("0.0100"),
            status="pending",
            organization_id=org_id,
        )

    async with mk() as s:
        usd_card, kwd_card = card(usd, "USD"), card(kwd, "KWD")
        s.add_all([usd_card, kwd_card])
        await s.commit()
    async with mk() as s:  # neither card in this session
        r_usd, r_kwd = rebate(usd_card.id), rebate(kwd_card.id)
        s.add_all([r_usd, r_kwd])
        await s.commit()
    async with mk() as s:  # the card held by this session (no relationship
        # orders the INSERTs, so the card is flushed first, as production does)
        held_card = card(kwd2, "KWD")
        s.add(held_card)
        await s.flush()
        r_held = rebate(held_card.id)
        s.add(r_held)
        await s.commit()
    assert await _stored(mk, CardRebate.amount, CardRebate.id, r_usd.id) == Decimal("1.23")
    assert await _stored(mk, CardRebate.amount, CardRebate.id, r_kwd.id) == Decimal("1.235")
    assert await _stored(mk, CardRebate.amount, CardRebate.id, r_held.id) == Decimal("1.235")


@pytest.mark.asyncio
async def test_a_payment_run_total_rounds_on_its_payments_currency(realdb):
    """`payment_runs` has no code: its total is on the one currency its
    payments' invoices share. Run creation flushes the run before its payments
    exist, so the flush that adds the first payment rounds the total; a later
    write of the total looks its legs up in the database."""
    from app.models.payment import PaymentRun

    mk = realdb.sessionmaker("a")
    org_id = realdb.info("a").org_id
    (usd, kwd), ent = await _seed_invoices(mk, org_id, "USD", "KWD")
    run_ids = {}
    for code, inv in (("USD", usd), ("KWD", kwd)):
        async with mk() as s:
            run = PaymentRun(
                organization_id=org_id,
                entity_id=ent,
                status="draft",
                total_amount=Decimal("10.23456"),
            )
            s.add(run)
            await s.flush()
            s.add(
                Payment(
                    invoice_id=inv,
                    entity_id=ent,
                    payment_run_id=run.id,
                    amount=Decimal("10.23456"),
                    status="pending",
                )
            )
            await s.commit()
            run_ids[code] = run.id
    assert await _stored(mk, PaymentRun.total_amount, PaymentRun.id, run_ids["USD"]) == Decimal(
        "10.23"
    )
    assert await _stored(mk, PaymentRun.total_amount, PaymentRun.id, run_ids["KWD"]) == Decimal(
        "10.235"
    )
    # A later write, with none of the run's payments in the session.
    async with mk() as s:
        from sqlalchemy import select

        run = (
            await s.execute(select(PaymentRun).where(PaymentRun.id == run_ids["KWD"]))
        ).scalar_one()
        run.total_amount = Decimal("7.65432")
        await s.commit()
    assert await _stored(mk, PaymentRun.total_amount, PaymentRun.id, run_ids["KWD"]) == Decimal(
        "7.654"
    )


@pytest.mark.asyncio
async def test_a_payment_run_with_no_known_currency_keeps_three_places(realdb):
    """No legs, or legs that disagree (a legacy run predating the
    single-currency guard): no grid, so the total is never rounded to a
    guessed one."""
    from app.models.payment import PaymentRun

    mk = realdb.sessionmaker("a")
    org_id = realdb.info("a").org_id
    (usd, kwd), ent = await _seed_invoices(mk, org_id, "USD", "KWD")
    async with mk() as s:
        empty = PaymentRun(organization_id=org_id, entity_id=ent, total_amount=Decimal("1.2345"))
        mixed = PaymentRun(organization_id=org_id, entity_id=ent, total_amount=Decimal("1.2345"))
        s.add_all([empty, mixed])
        await s.flush()
        s.add_all(
            [
                Payment(
                    invoice_id=inv,
                    entity_id=ent,
                    payment_run_id=mixed.id,
                    amount=Decimal("1"),
                    status="pending",
                )
                for inv in (usd, kwd)
            ]
        )
        await s.commit()
    # Postgres rounds the fourth place into the column's three.
    assert await _stored(mk, PaymentRun.total_amount, PaymentRun.id, empty.id) == Decimal("1.235")
    assert await _stored(mk, PaymentRun.total_amount, PaymentRun.id, mixed.id) == Decimal("1.235")


@pytest.mark.asyncio
async def test_a_currency_set_later_re_rounds_the_lines_the_session_never_loaded(realdb):
    """An intake invoice with no code gets a line at 12.345 (no grid yet, so it
    keeps three places). A later session loads only the invoice and sets USD:
    the stored line is put on the cent grid in that flush, not left for the ERP
    to refuse (decisions §849). A payment row is a record of what was sent and
    keeps its figure. A
    line the session holds and edits is written by the flush, once; another
    invoice's line is untouched; and a KWD code keeps the fils."""
    from sqlalchemy import select

    mk = realdb.sessionmaker("a")
    org_id = realdb.info("a").org_id
    (blank, other, dinar), ent = await _seed_invoices(mk, org_id, None, None, None)
    async with mk() as s:
        unloaded = InvoiceLineItem(invoice_id=blank, total=Decimal("12.345"))
        edited = InvoiceLineItem(invoice_id=blank, total=Decimal("1.111"))
        bystander = InvoiceLineItem(invoice_id=other, total=Decimal("12.345"))
        fils = InvoiceLineItem(invoice_id=dinar, total=Decimal("12.3456"))
        pay = Payment(invoice_id=blank, entity_id=ent, amount=Decimal("7.005"), status="pending")
        s.add_all([unloaded, edited, bystander, fils, pay])
        await s.commit()
    assert await _stored(mk, InvoiceLineItem.total, InvoiceLineItem.id, unloaded.id) == Decimal(
        "12.345"
    )
    assert await _stored(mk, Payment.amount, Payment.id, pay.id) == Decimal("7.005")
    async with mk() as s:
        inv = (await s.execute(select(Invoice).where(Invoice.id == blank))).scalar_one()
        held = (
            await s.execute(select(InvoiceLineItem).where(InvoiceLineItem.id == edited.id))
        ).scalar_one()
        held.total = Decimal("2.225")
        inv.currency = "USD"
        dinar_inv = (await s.execute(select(Invoice).where(Invoice.id == dinar))).scalar_one()
        dinar_inv.currency = "KWD"
        await s.commit()
    line = InvoiceLineItem.total
    assert await _stored(mk, line, InvoiceLineItem.id, unloaded.id) == Decimal("12.35")
    assert await _stored(mk, line, InvoiceLineItem.id, edited.id) == Decimal("2.23")
    assert await _stored(mk, Payment.amount, Payment.id, pay.id) == Decimal("7.005")
    assert await _stored(mk, line, InvoiceLineItem.id, bystander.id) == Decimal("12.345")
    assert await _stored(mk, line, InvoiceLineItem.id, fils.id) == Decimal("12.346")


@pytest.mark.asyncio
async def test_a_negative_stored_line_rounds_away_from_zero_like_the_hook(realdb):
    """Postgres ``round(numeric, n)`` and the hook's ``ROUND_HALF_UP`` agree on
    both signs: a credit line at -2.345 becomes -2.35 either way."""
    from sqlalchemy import select

    mk = realdb.sessionmaker("a")
    (blank,), _ent = await _seed_invoices(mk, realdb.info("a").org_id, None)
    async with mk() as s:
        credit = InvoiceLineItem(invoice_id=blank, total=Decimal("-2.345"))
        s.add(credit)
        await s.commit()
    async with mk() as s:
        inv = (await s.execute(select(Invoice).where(Invoice.id == blank))).scalar_one()
        inv.currency = "EUR"
        await s.commit()
    assert Decimal("-2.345").quantize(Decimal("0.01"), rounding=ROUND_HALF_UP) == Decimal("-2.35")
    assert await _stored(mk, InvoiceLineItem.total, InvoiceLineItem.id, credit.id) == Decimal(
        "-2.35"
    )


@pytest.mark.asyncio
async def test_a_held_line_with_its_money_expired_is_rounded_in_the_database(realdb):
    """A line the session holds with its foreign key loaded but its money
    expired cannot be rounded in memory, so the UPDATE must not skip it."""
    from sqlalchemy import select

    mk = realdb.sessionmaker("a")
    (blank,), _ent = await _seed_invoices(mk, realdb.info("a").org_id, None)
    async with mk() as s:
        line = InvoiceLineItem(invoice_id=blank, total=Decimal("4.445"))
        s.add(line)
        await s.commit()
    async with mk() as s:
        held = (
            await s.execute(select(InvoiceLineItem).where(InvoiceLineItem.id == line.id))
        ).scalar_one()
        s.expire(held, ["total", "unit_price"])
        assert "invoice_id" in held.__dict__
        inv = (await s.execute(select(Invoice).where(Invoice.id == blank))).scalar_one()
        inv.currency = "USD"
        await s.commit()
    assert await _stored(mk, InvoiceLineItem.total, InvoiceLineItem.id, line.id) == Decimal("4.45")


@pytest.mark.asyncio
async def test_a_voided_payment_keeps_its_amount_and_its_invoice_cannot_be_re_coded(realdb):
    """A completed KWD payment voided (row kept) and its invoice recalled: a
    currency PATCH is a coded 409, and no writer that re-codes the invoice
    anyway restates what left the bank (decisions §849)."""
    from sqlalchemy import select, update

    from app.models.invoice import InvoiceStatus

    mk = realdb.sessionmaker("a")
    org_id = realdb.info("a").org_id
    (kwd,), ent = await _seed_invoices(mk, org_id, "KWD")
    async with mk() as s:
        pay = Payment(invoice_id=kwd, entity_id=ent, amount=Decimal("113.275"), status="voided")
        s.add(pay)
        await s.execute(
            update(Invoice)
            .where(Invoice.id == kwd)
            .values(status=InvoiceStatus.ready_for_review, amount=Decimal("113.28"))
        )
        await s.commit()
    async with realdb.client(key="a", role="admin") as c:
        refused = await c.patch(f"/api/invoices/{kwd}", json={"currency": "USD"})
        assert refused.status_code == 409, refused.text
        assert refused.json()["detail"]["code"] == "invoice_currency_has_payments"
    async with mk() as s:
        assert (
            await s.execute(select(Invoice.currency).where(Invoice.id == kwd))
        ).scalar_one() == "KWD"
        # Any other writer that re-codes it: the payment is still not re-graded.
        inv = (await s.execute(select(Invoice).where(Invoice.id == kwd))).scalar_one()
        held = (await s.execute(select(Payment).where(Payment.id == pay.id))).scalar_one()
        inv.currency = "USD"
        await s.commit()
        assert held.amount == Decimal("113.275")
    assert await _stored(mk, Payment.amount, Payment.id, pay.id) == Decimal("113.275")

"""Unit tests for the pure vendor-statement reconciliation engine.

The engine (`app.services.vendor_statement_recon`) is pure — no DB, no I/O — so
these are plain pytest functions with no fixtures. They cover:

  * `normalize_invoice_number` canonicalisation
  * `parse_statement_csv` happy path, each `StatementParseError` trigger,
    amount/date format variants, latin-1 fallback, and row-skip rules
  * `reconcile` for every classification, the amount-date fallback, tolerance
    boundary, and the no-double-consume guarantee
  * `ReconSummary` counts + totals
  * `line_unreconciled_amount` per classification incl. None inputs
"""

from __future__ import annotations

import uuid
from datetime import date
from decimal import Decimal

import pytest

from app.models.vendor_statement_recon import (
    CLASS_AMOUNT_MISMATCH,
    CLASS_MATCHED,
    CLASS_MISSING_OUR_SIDE,
    CLASS_MISSING_THEIR_SIDE,
)
from app.services.vendor_statement_recon import (
    _AMOUNT_HEADERS,
    _DATE_HEADERS,
    _INVOICE_HEADERS,
    AMOUNT_CONVENTION_EU,
    AMOUNT_CONVENTION_US,
    LedgerInvoice,
    StatementLine,
    StatementParseError,
    _find_col,
    contradicts_currency,
    detect_amount_convention,
    line_unreconciled_amount,
    normalize_invoice_number,
    parse_amount,
    parse_statement_csv,
    reconcile,
)

# ---------------------------------------------------------------------------
# normalize_invoice_number
# ---------------------------------------------------------------------------


def test_normalize_invoice_number_basic():
    assert normalize_invoice_number("INV-001") == "INV001"
    assert normalize_invoice_number("inv 001") == "INV001"
    assert normalize_invoice_number("#INV001") == "INV001"
    # All three collapse to the same canonical form.
    assert (
        normalize_invoice_number("INV-001")
        == normalize_invoice_number("inv 001")
        == normalize_invoice_number("#INV001")
    )


def test_normalize_invoice_number_blank_and_none():
    assert normalize_invoice_number(None) == ""
    assert normalize_invoice_number("") == ""
    assert normalize_invoice_number("   ") == ""
    assert normalize_invoice_number("---") == ""


# ---------------------------------------------------------------------------
# parse_statement_csv — happy path
# ---------------------------------------------------------------------------


def test_parse_csv_happy_path():
    csv = (
        b"Invoice Number,Invoice Date,Amount,Status\n"
        b"INV-001,2026-01-15,1000.00,open\n"
        b"INV-002,2026-02-20,2500.50,open\n"
    )
    lines = parse_statement_csv(csv, currency="USD")
    assert len(lines) == 2
    assert lines[0].invoice_number == "INV-001"
    assert lines[0].invoice_date == date(2026, 1, 15)
    assert lines[0].amount == Decimal("1000.00")
    assert lines[0].status == "open"
    assert lines[0].raw["Amount"] == "1000.00"
    assert lines[1].invoice_number == "INV-002"
    assert lines[1].amount == Decimal("2500.50")


def test_parse_csv_header_synonyms():
    # 'Ref' + 'Open Balance' + 'Document Date' + 'State' synonyms.
    csv = b"Ref,Document Date,Open Balance,State\nA-1,03/04/2026,500.00,outstanding\n"
    lines = parse_statement_csv(csv, currency="USD")
    assert len(lines) == 1
    assert lines[0].invoice_number == "A-1"
    assert lines[0].invoice_date == date(2026, 3, 4)
    assert lines[0].amount == Decimal("500.00")
    assert lines[0].status == "outstanding"


def test_parse_csv_only_amount_column_ok():
    # No invoice column but an amount column is enough to parse.
    csv = b"Amount\n1000.00\n2000.00\n"
    lines = parse_statement_csv(csv, currency="USD")
    assert len(lines) == 2
    assert lines[0].invoice_number is None
    assert lines[0].amount == Decimal("1000.00")


def test_parse_csv_only_invoice_column_ok():
    # No amount column but an invoice column is enough.
    csv = b"Invoice\nINV-1\nINV-2\n"
    lines = parse_statement_csv(csv, currency="USD")
    assert len(lines) == 2
    assert lines[0].invoice_number == "INV-1"
    assert lines[0].amount is None


# ---------------------------------------------------------------------------
# parse_statement_csv — StatementParseError triggers
# ---------------------------------------------------------------------------


def test_parse_csv_empty_raises():
    with pytest.raises(StatementParseError):
        parse_statement_csv(b"", currency="USD")


def test_parse_csv_header_only_raises():
    with pytest.raises(StatementParseError):
        parse_statement_csv(b"Invoice Number,Amount\n", currency="USD")


def test_parse_csv_missing_required_columns_raises():
    # Neither an invoice-number nor an amount column.
    with pytest.raises(StatementParseError):
        parse_statement_csv(b"Foo,Bar\nbaz,qux\n", currency="USD")


# ---------------------------------------------------------------------------
# parse_statement_csv — format variants + fallback + skip rules
# ---------------------------------------------------------------------------


def test_parse_csv_amount_format_variants():
    csv = b'Invoice,Amount\nA,"1,234.56"\nB,(2.50)\nC,$3000.00\nD,-4.00\n'
    lines = parse_statement_csv(csv, currency="USD")
    amounts = {ln.invoice_number: ln.amount for ln in lines}
    assert amounts["A"] == Decimal("1234.56")
    assert amounts["B"] == Decimal("-2.50")
    assert amounts["C"] == Decimal("3000.00")
    assert amounts["D"] == Decimal("-4.00")


def test_parse_csv_date_format_variants():
    csv = b"Invoice,Date,Amount\nA,2026-01-15,1\nB,01/20/2026,2\nC,2026/03/01,3\n"
    lines = parse_statement_csv(csv, currency="USD")
    by_num = {ln.invoice_number: ln for ln in lines}
    assert by_num["A"].invoice_date == date(2026, 1, 15)
    assert by_num["B"].invoice_date == date(2026, 1, 20)
    assert by_num["C"].invoice_date == date(2026, 3, 1)


def test_parse_csv_dotted_european_date_variants():
    """A dotted date is European-first (``15.01.2026`` = 15 January), while a
    slashed one stays US-first — the separator carries the convention. An
    impossible first reading (month 15) falls through to the other ordering, so
    both still parse."""
    csv = b"Invoice,Date,Amount\nA,15.01.2026,1\nB,01.15.2026,2\nC,2026.03.01,3\nD,03.04.2026,4\n"
    by_num = {ln.invoice_number: ln for ln in parse_statement_csv(csv, currency="USD")}
    assert by_num["A"].invoice_date == date(2026, 1, 15)
    assert by_num["B"].invoice_date == date(2026, 1, 15)
    assert by_num["C"].invoice_date == date(2026, 3, 1)
    # Ambiguous either way; the dotted convention makes it 3 April, not 4 March.
    assert by_num["D"].invoice_date == date(2026, 4, 3)


def test_parse_csv_slashed_date_still_reads_us_first():
    """Guard against the dotted formats disturbing the existing slash order."""
    by_num = {
        ln.invoice_number: ln
        for ln in parse_statement_csv(b"Invoice,Date,Amount\nA,03/04/2026,1\n", currency="USD")
    }
    assert by_num["A"].invoice_date == date(2026, 3, 4)


def test_parse_csv_unparseable_amount_with_number_kept():
    # Bad amount ('-') but a real invoice number → keep, amount None.
    csv = b"Invoice,Amount\nINV-1,-\n"
    lines = parse_statement_csv(csv, currency="USD")
    assert len(lines) == 1
    assert lines[0].invoice_number == "INV-1"
    assert lines[0].amount is None


def test_parse_csv_unparseable_amount_no_number_skipped():
    # Bad amount AND no invoice number → skipped.
    csv = b"Invoice,Amount\n,-\nINV-2,5.00\n"
    lines = parse_statement_csv(csv, currency="USD")
    assert len(lines) == 1
    assert lines[0].invoice_number == "INV-2"


def test_parse_csv_blank_rows_skipped():
    csv = b"Invoice,Amount\nINV-1,1.00\n\n,\nINV-2,2.00\n"
    lines = parse_statement_csv(csv, currency="USD")
    assert [ln.invoice_number for ln in lines] == ["INV-1", "INV-2"]


def test_parse_csv_latin1_fallback():
    # 0xE9 is 'é' in latin-1 but invalid as a lone utf-8 byte.
    csv = "Invoice,Amount\nFACTURÉ-1,10.00\n".encode("latin-1")
    lines = parse_statement_csv(csv, currency="USD")
    assert len(lines) == 1
    assert lines[0].amount == Decimal("10.00")
    assert "FACTUR" in lines[0].invoice_number


def test_parse_csv_utf8_bom():
    csv = b"\xef\xbb\xbfInvoice,Amount\nINV-1,10.00\n"
    lines = parse_statement_csv(csv, currency="USD")
    assert len(lines) == 1
    # The BOM must not contaminate the first header.
    assert lines[0].invoice_number == "INV-1"


# ---------------------------------------------------------------------------
# Column selection — deterministic, leftmost-wins
# ---------------------------------------------------------------------------
#
# `_find_col` used to iterate the CANDIDATE SET, and Python randomises string
# hashing per process, so a statement carrying two columns that both match
# (`Amount` and `Balance`) picked whichever candidate the set happened to yield
# first — a different money column on a different worker, for the same file.
# The pair of assertions below is hash-seed independent: a candidate-order scan
# returns the same header name for BOTH column orderings, so one of the two
# must fail whatever `PYTHONHASHSEED` is.


def test_find_col_is_deterministic_leftmost_header_wins():
    assert _find_col(["Invoice", "Amount", "Balance"], _AMOUNT_HEADERS) == "Amount"
    assert _find_col(["Invoice", "Balance", "Amount"], _AMOUNT_HEADERS) == "Balance"


def test_find_col_date_and_invoice_synonyms_also_take_the_leftmost():
    assert _find_col(["Invoice Date", "Due Date"], _DATE_HEADERS) == "Invoice Date"
    assert _find_col(["Due Date", "Invoice Date"], _DATE_HEADERS) == "Due Date"
    assert _find_col(["Reference", "Invoice Number"], _INVOICE_HEADERS) == "Reference"
    assert _find_col(["Invoice Number", "Reference"], _INVOICE_HEADERS) == "Invoice Number"


def test_parse_csv_amount_column_beats_a_later_balance_column():
    """A statement carrying both an `Amount` and a `Balance` column must always
    read the leftmost one — never a hash-seed lottery between the two."""
    csv = b"Invoice,Amount,Balance\nINV-1,100.00,900.00\n"
    lines = parse_statement_csv(csv, currency="USD")
    assert len(lines) == 1
    assert lines[0].amount == Decimal("100.00")


# ---------------------------------------------------------------------------
# Decimal convention — detection
# ---------------------------------------------------------------------------


def test_detect_convention_us_from_both_separators():
    assert detect_amount_convention(["1,234.56", "850.00"]) == AMOUNT_CONVENTION_US


def test_detect_convention_eu_from_both_separators():
    assert detect_amount_convention(["1.234,56", "850,00"]) == AMOUNT_CONVENTION_EU


def test_detect_convention_eu_from_a_lone_two_digit_comma_tail():
    """``850,00`` is not valid US formatting — a US thousands group is three
    digits — so a comma with a two-digit tail proves the comma is the decimal
    point, with no other row needed."""
    assert detect_amount_convention(["850,00"]) == AMOUNT_CONVENTION_EU


def test_detect_convention_none_without_separators():
    assert detect_amount_convention(["1200", "850", ""]) is None


def test_detect_convention_none_from_only_ambiguous_three_digit_tails():
    """``1,234`` / ``1.234`` are a thousands group under one convention and a
    three-decimal value under the other. They must not vote, or the resolution
    would be circular."""
    assert detect_amount_convention(["1,234"]) is None
    assert detect_amount_convention(["1.234"]) is None


def test_detect_convention_none_when_document_contradicts_itself():
    assert detect_amount_convention(["1,234.56", "1.234,56"]) is None


def test_detect_convention_ignores_unparseable_values():
    assert detect_amount_convention([None, "", "-", "n/a", "850,00"]) == AMOUNT_CONVENTION_EU


# ---------------------------------------------------------------------------
# Decimal convention — parsing
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "raw,expected",
    [
        # US, unchanged.
        ("1234.56", "1234.56"),
        ("1,234.56", "1234.56"),
        ("$3000.00", "3000.00"),
        ("(2.50)", "-2.50"),
        ("-4.00", "-4.00"),
        ("1,234,567.89", "1234567.89"),
        # European. `850,00` is the regression: the old unconditional
        # `replace(",", "")` read it as 85000, a hundredfold overstatement.
        ("850,00", "850.00"),
        ("1.234,56", "1234.56"),
        ("1.234.567,89", "1234567.89"),
        ("(1.234,56)", "-1234.56"),
        ("-1.234,56", "-1234.56"),
        ("€1.234,56", "1234.56"),
        # French grouping uses a space (and often a non-breaking one).
        ("1 234,56", "1234.56"),
        ("1\xa0234,56", "1234.56"),
        # No separator at all — identical under either convention.
        ("1200", "1200"),
    ],
)
def test_parse_amount_reads_both_conventions_without_a_document_hint(raw, expected):
    assert parse_amount(raw, credit_negative=True, currency=None) == Decimal(expected)


@pytest.mark.parametrize("raw", [None, "", "   ", "-", "n/a", "abc"])
def test_parse_amount_returns_none_for_unparseable(raw):
    assert parse_amount(raw, credit_negative=True, currency=None) is None


def test_parse_amount_three_digit_tail_follows_the_document_convention():
    """The one genuinely ambiguous shape, and the only thing `convention` moves."""
    assert parse_amount(
        "1.200", convention=AMOUNT_CONVENTION_EU, credit_negative=True, currency=None
    ) == Decimal("1200")
    assert parse_amount(
        "1,200", convention=AMOUNT_CONVENTION_EU, credit_negative=True, currency=None
    ) == Decimal("1.200")
    assert parse_amount(
        "1,200", convention=AMOUNT_CONVENTION_US, credit_negative=True, currency=None
    ) == Decimal("1200")
    assert parse_amount(
        "1.200", convention=AMOUNT_CONVENTION_US, credit_negative=True, currency=None
    ) == Decimal("1.200")


def test_parse_amount_three_digit_tail_defaults_to_us_without_a_convention():
    """Back-compat: this is exactly what the function did before."""
    assert parse_amount("1,200", credit_negative=True, currency=None) == Decimal("1200")
    assert parse_amount("1.200", credit_negative=True, currency=None) == Decimal("1.200")


def test_parse_amount_self_describing_token_beats_a_contradicting_convention():
    """A document-level vote must not drag a token that says what it is onto
    the wrong reading — otherwise one odd row poisons the whole statement."""
    assert parse_amount(
        "850,00", convention=AMOUNT_CONVENTION_US, credit_negative=True, currency=None
    ) == Decimal("850.00")
    assert parse_amount(
        "850.00", convention=AMOUNT_CONVENTION_EU, credit_negative=True, currency=None
    ) == Decimal("850.00")
    assert parse_amount(
        "1.234,56", convention=AMOUNT_CONVENTION_US, credit_negative=True, currency=None
    ) == Decimal("1234.56")


# ---------------------------------------------------------------------------
# Decimal convention — end to end through the CSV parser
# ---------------------------------------------------------------------------


def test_parse_csv_european_statement():
    csv = b'Invoice,Amount\nA,"1.234,56"\nB,"850,00"\nC,"1.200"\n'
    amounts = {ln.invoice_number: ln.amount for ln in parse_statement_csv(csv, currency="USD")}
    assert amounts["A"] == Decimal("1234.56")
    assert amounts["B"] == Decimal("850.00")
    # Ambiguous on its own; the sibling rows prove the document is European.
    assert amounts["C"] == Decimal("1200")


def test_parse_csv_lone_european_amount_is_not_inflated_hundredfold():
    """The reported defect, end to end: `850,00` reconciled as 85000."""
    lines = parse_statement_csv(b'Invoice,Amount\nINV-1,"850,00"\n', currency="USD")
    assert lines[0].amount == Decimal("850.00")


def test_parse_csv_us_statement_unaffected_by_the_convention_pass():
    csv = b'Invoice,Amount\nA,"1,234.56"\nB,"1,200"\nC,850.00\n'
    amounts = {ln.invoice_number: ln.amount for ln in parse_statement_csv(csv, currency="USD")}
    assert amounts["A"] == Decimal("1234.56")
    assert amounts["B"] == Decimal("1200")
    assert amounts["C"] == Decimal("850.00")


def test_parse_csv_short_rows_do_not_break_convention_detection():
    """A ragged row (fewer cells than headers) must not raise while the amount
    column is being scanned ahead of the main loop."""
    csv = b'Invoice,Amount\nA,"850,00"\nB\n'
    amounts = {ln.invoice_number: ln.amount for ln in parse_statement_csv(csv, currency="USD")}
    assert amounts["A"] == Decimal("850.00")


# ---------------------------------------------------------------------------
# reconcile — helpers
# ---------------------------------------------------------------------------


def _ledger(num, amount, inv_date=None, currency="USD", status="approved"):
    return LedgerInvoice(
        id=uuid.uuid4(),
        invoice_number=num,
        amount=Decimal(amount),
        invoice_date=inv_date,
        currency=currency,
        status=status,
    )


def _stmt(num, amount, inv_date=None, status="open"):
    return StatementLine(
        invoice_number=num,
        invoice_date=inv_date,
        amount=Decimal(amount) if amount is not None else None,
        status=status,
        raw={},
    )


# ---------------------------------------------------------------------------
# reconcile — classifications
# ---------------------------------------------------------------------------


def test_reconcile_exact_match():
    ledger = [_ledger("INV-001", "1000.00")]
    stmt = [_stmt("INV-001", "1000.00")]
    results, summary = reconcile(stmt, ledger)
    assert len(results) == 1
    r = results[0]
    assert r.classification == CLASS_MATCHED
    assert r.match_method == "invoice_number"
    assert r.matched_invoice_id == ledger[0].id
    assert r.ledger_amount == Decimal("1000.00")
    assert r.amount_difference == Decimal("0.00")
    assert summary.matched_count == 1


def test_reconcile_within_tolerance_match():
    # 1 cent difference is within the default 0.01 tolerance.
    ledger = [_ledger("INV-001", "1000.00")]
    stmt = [_stmt("INV-001", "1000.01")]
    results, _ = reconcile(stmt, ledger)
    assert results[0].classification == CLASS_MATCHED
    assert results[0].amount_difference == Decimal("0.01")


def test_reconcile_amount_mismatch_beyond_tolerance():
    ledger = [_ledger("INV-001", "1000.00")]
    stmt = [_stmt("INV-001", "1050.00")]
    results, summary = reconcile(stmt, ledger)
    r = results[0]
    assert r.classification == CLASS_AMOUNT_MISMATCH
    assert r.amount_difference == Decimal("50.00")
    assert r.matched_invoice_id == ledger[0].id
    assert summary.amount_mismatch_count == 1


def test_reconcile_negative_amount_difference():
    # Statement claims less than our ledger.
    ledger = [_ledger("INV-001", "1000.00")]
    stmt = [_stmt("INV-001", "900.00")]
    results, _ = reconcile(stmt, ledger)
    assert results[0].classification == CLASS_AMOUNT_MISMATCH
    assert results[0].amount_difference == Decimal("-100.00")


def test_reconcile_missing_our_side():
    # Supplier billed it, we have no invoice.
    results, summary = reconcile([_stmt("INV-999", "500.00")], [])
    r = results[0]
    assert r.classification == CLASS_MISSING_OUR_SIDE
    assert r.matched_invoice_id is None
    assert r.ledger_amount is None
    assert r.amount_difference is None
    assert r.match_method is None
    assert r.statement_amount == Decimal("500.00")
    assert summary.missing_our_side_count == 1


def test_reconcile_missing_their_side():
    # We have an open invoice the statement omitted.
    ledger = [_ledger("INV-001", "1000.00")]
    results, summary = reconcile([], ledger)
    r = results[0]
    assert r.classification == CLASS_MISSING_THEIR_SIDE
    assert r.matched_invoice_id == ledger[0].id
    assert r.ledger_amount == Decimal("1000.00")
    assert r.statement_invoice_number is None
    assert r.statement_amount is None
    assert r.amount_difference is None
    assert r.match_method is None
    assert r.raw is None
    assert summary.missing_their_side_count == 1


def test_reconcile_amount_date_fallback_match():
    # Numbers don't line up, but amount is equal and dates are close.
    ledger = [_ledger("OUR-REF-A", "750.00", date(2026, 1, 10))]
    stmt = [_stmt("SUPPLIER-REF-X", "750.00", date(2026, 1, 12))]
    results, _ = reconcile(stmt, ledger)
    r = results[0]
    assert r.classification == CLASS_MATCHED
    assert r.match_method == "amount_date"
    assert r.matched_invoice_id == ledger[0].id


def test_reconcile_amount_date_fallback_out_of_window():
    # Equal amount but dates too far apart → no match.
    ledger = [_ledger("OUR-REF-A", "750.00", date(2026, 1, 1))]
    stmt = [_stmt("SUPPLIER-REF-X", "750.00", date(2026, 2, 1))]
    results, _ = reconcile(stmt, ledger)
    assert results[0].classification == CLASS_MISSING_OUR_SIDE


def test_reconcile_amount_date_fallback_missing_date_qualifies():
    # Amount-equality alone qualifies when a date is missing.
    ledger = [_ledger("OUR-REF-A", "750.00", None)]
    stmt = [_stmt("SUPPLIER-REF-X", "750.00", date(2026, 1, 12))]
    results, _ = reconcile(stmt, ledger)
    assert results[0].classification == CLASS_MATCHED
    assert results[0].match_method == "amount_date"


def test_reconcile_number_match_beats_amount_date():
    # An exact number match wins over an amount-date candidate: the statement
    # amount equals OTHER (1000.00) but differs from INV-001 (900.00), so a
    # number-first engine produces an amount_mismatch against INV-001, NOT a
    # clean match against the equal-amount OTHER.
    ledger = [
        _ledger("INV-001", "900.00", date(2026, 1, 1)),
        _ledger("OTHER", "1000.00", date(2026, 1, 1)),
    ]
    stmt = [_stmt("INV-001", "1000.00", date(2026, 1, 1))]
    results, _ = reconcile(stmt, ledger)
    matched = [r for r in results if r.classification == CLASS_AMOUNT_MISMATCH]
    assert len(matched) == 1
    # Matched the number, NOT the equal-amount OTHER invoice.
    assert matched[0].matched_invoice_id == ledger[0].id
    assert matched[0].match_method == "invoice_number"
    assert matched[0].amount_difference == Decimal("100.00")
    # OTHER stays unconsumed → missing_on_their_side.
    their = [r for r in results if r.classification == CLASS_MISSING_THEIR_SIDE]
    assert len(their) == 1
    assert their[0].matched_invoice_id == ledger[1].id


def test_reconcile_ledger_invoice_not_double_consumed():
    # Two statement lines with the same number; only the first consumes the
    # single ledger invoice, the second is missing_our_side.
    ledger = [_ledger("INV-001", "1000.00")]
    stmt = [_stmt("INV-001", "1000.00"), _stmt("INV-001", "1000.00")]
    results, summary = reconcile(stmt, ledger)
    assert results[0].classification == CLASS_MATCHED
    assert results[1].classification == CLASS_MISSING_OUR_SIDE
    assert summary.matched_count == 1
    assert summary.missing_our_side_count == 1


def test_reconcile_amount_date_does_not_double_consume():
    # First statement line takes the ledger invoice by number; second can't
    # claim it again even via amount-date.
    ledger = [_ledger("INV-001", "500.00", date(2026, 1, 1))]
    stmt = [
        _stmt("INV-001", "500.00", date(2026, 1, 1)),
        _stmt("DIFFERENT", "500.00", date(2026, 1, 1)),
    ]
    results, _ = reconcile(stmt, ledger)
    assert results[0].classification == CLASS_MATCHED
    assert results[1].classification == CLASS_MISSING_OUR_SIDE


def test_reconcile_amount_date_cannot_steal_an_invoice_a_later_line_names():
    """The reverse order of the test above. A line whose number we don't have
    (`INV-999`) comes FIRST; a later line names `INV-100` exactly. Processed
    line by line, the first line's amount + date coincidence consumed INV-100,
    so the statement reported the unknown INV-999 as `matched` and the invoice
    we DO hold as `missing_on_our_side`: the line the reviewer has to chase was
    hidden and the wrong one flagged. Every exact number now claims its invoice
    before any amount fallback runs, whatever the line order."""
    ledger = [_ledger("INV-100", "500.00", date(2026, 1, 1))]
    stmt = [
        _stmt("INV-999", "500.00", date(2026, 1, 1)),
        _stmt("INV-100", "500.00", date(2026, 1, 1)),
    ]
    results, summary = reconcile(stmt, ledger)
    # Results stay in statement-line order.
    assert [r.statement_invoice_number for r in results] == ["INV-999", "INV-100"]
    assert results[0].classification == CLASS_MISSING_OUR_SIDE
    assert results[0].matched_invoice_id is None
    assert results[1].classification == CLASS_MATCHED
    assert results[1].match_method == "invoice_number"
    assert results[1].matched_invoice_id == ledger[0].id
    assert summary.matched_count == 1
    assert summary.missing_our_side_count == 1


def test_reconcile_statement_amount_none_has_no_difference():
    # A line matched by number with no statement amount has an unknown gap:
    # an amount_mismatch with no difference, never -ledger_amount (decisions §647).
    ledger = [_ledger("INV-001", "300.00")]
    stmt = [_stmt("INV-001", None)]
    results, _ = reconcile(stmt, ledger)
    r = results[0]
    assert r.classification == CLASS_AMOUNT_MISMATCH
    assert r.amount_difference is None


def test_reconcile_custom_tolerance():
    ledger = [_ledger("INV-001", "1000.00")]
    stmt = [_stmt("INV-001", "1005.00")]
    # Default tolerance → mismatch; a $5 tolerance → matched.
    assert reconcile(stmt, ledger)[0][0].classification == CLASS_AMOUNT_MISMATCH
    results, _ = reconcile(stmt, ledger, amount_tolerance=Decimal("5.00"))
    assert results[0].classification == CLASS_MATCHED


def test_reconcile_custom_date_window():
    ledger = [_ledger("OUR", "750.00", date(2026, 1, 1))]
    stmt = [_stmt("THEIRS", "750.00", date(2026, 1, 20))]
    # 19 days apart — beyond default 5, within a 30-day window.
    assert reconcile(stmt, ledger)[0][0].classification == CLASS_MISSING_OUR_SIDE
    results, _ = reconcile(stmt, ledger, date_window_days=30)
    assert results[0].classification == CLASS_MATCHED


# ---------------------------------------------------------------------------
# reconcile — summary
# ---------------------------------------------------------------------------


def test_reconcile_summary_counts_and_totals():
    ledger = [
        _ledger("INV-001", "1000.00"),  # exact match
        _ledger("INV-002", "2000.00"),  # amount mismatch
        _ledger("INV-003", "3000.00"),  # missing their side (not on statement)
    ]
    stmt = [
        _stmt("INV-001", "1000.00"),  # matched
        _stmt("INV-002", "2100.00"),  # mismatch (+100)
        _stmt("INV-999", "500.00"),  # missing our side
    ]
    results, summary = reconcile(stmt, ledger)

    assert summary.line_count == 4  # 3 statement lines + 1 orphan ledger
    assert summary.matched_count == 1
    assert summary.amount_mismatch_count == 1
    assert summary.missing_our_side_count == 1
    assert summary.missing_their_side_count == 1

    # statement_total = sum over the 3 statement-origin lines.
    assert summary.statement_total == Decimal("3600.00")
    # ledger_total = sum over matched + mismatch ledger amounts (1000 + 2000).
    assert summary.ledger_total == Decimal("3000.00")


def test_reconcile_summary_empty_inputs():
    results, summary = reconcile([], [])
    assert results == []
    assert summary.line_count == 0
    assert summary.statement_total == Decimal("0")
    assert summary.ledger_total == Decimal("0")


# ---------------------------------------------------------------------------
# line_unreconciled_amount
# ---------------------------------------------------------------------------


def test_line_unreconciled_amount_missing_our_side():
    assert line_unreconciled_amount(CLASS_MISSING_OUR_SIDE, Decimal("500.00"), None) == Decimal(
        "500.00"
    )
    # Negative statement amount → absolute value.
    assert line_unreconciled_amount(CLASS_MISSING_OUR_SIDE, Decimal("-500.00"), None) == Decimal(
        "500.00"
    )


def test_line_unreconciled_amount_amount_mismatch():
    assert line_unreconciled_amount(
        CLASS_AMOUNT_MISMATCH, Decimal("2100.00"), Decimal("100.00")
    ) == Decimal("100.00")
    # Negative difference → absolute value.
    assert line_unreconciled_amount(
        CLASS_AMOUNT_MISMATCH, Decimal("900.00"), Decimal("-100.00")
    ) == Decimal("100.00")


def test_line_unreconciled_amount_matched_and_their_side_zero():
    assert line_unreconciled_amount(CLASS_MATCHED, Decimal("1000.00"), Decimal("0")) == Decimal("0")
    assert line_unreconciled_amount(CLASS_MISSING_THEIR_SIDE, None, None) == Decimal("0")


def test_line_unreconciled_amount_none_inputs_never_raise():
    # Missing-our-side with no readable statement amount → None (unknown size,
    # which the close gate treats as blocking), not 0 and not an exception.
    assert line_unreconciled_amount(CLASS_MISSING_OUR_SIDE, None, None) is None
    # Amount-mismatch with no difference: a line matched by number whose amount
    # could not be read. Its gap is unknown, so None too (blocks close).
    assert line_unreconciled_amount(CLASS_AMOUNT_MISMATCH, None, None) is None


# ---------------------------------------------------------------------------
# Currency symbols — a symbol states the figure's currency (decisions §160)
# ---------------------------------------------------------------------------


def test_parse_csv_symbol_naming_another_currency_is_not_read_as_the_statements():
    """`£1,000.00` on a EUR statement is a GBP figure. Read as EUR 1,000 it
    would amount-match, or show as matched against, a EUR invoice of the same
    digits. It reads as no amount, and the line is kept either way (number or
    not) with its raw cell, so it reaches a reviewer."""
    csv = (
        'Invoice,Amount\nINV-1,"£1,000.00"\n,"£2,000.00"\nINV-3,€500.00\nINV-4,750.00\n'
    ).encode()
    lines = parse_statement_csv(csv, currency="EUR")
    assert [(ln.invoice_number, ln.amount) for ln in lines] == [
        ("INV-1", None),
        (None, None),
        ("INV-3", Decimal("500.00")),
        ("INV-4", Decimal("750.00")),
    ]
    assert lines[0].raw["Amount"] == "£1,000.00"

    ledger = [_ledger("INV-1", Decimal("1000.00"), currency="EUR")]
    results, _ = reconcile(lines[:1], ledger)
    assert results[0].classification == CLASS_AMOUNT_MISMATCH
    assert results[0].statement_amount is None


@pytest.mark.parametrize(
    "raw,currency,expected",
    [
        ("€850.00", "EUR", Decimal("850.00")),
        ("850,00 €", "EUR", Decimal("850.00")),
        ("$850.00", "USD", Decimal("850.00")),
        ("$850.00", "CAD", Decimal("850.00")),
        ("¥8500", "JPY", Decimal("8500")),
        ("(£12.50)", "GBP", Decimal("-12.50")),
        ("850.00", "EUR", Decimal("850.00")),
        ("£850.00", "EUR", None),
        ("$850.00", "EUR", None),
        ("€850.00", "USD", None),
        ("¥850", "USD", None),
        ("$€850", "USD", None),
    ],
)
def test_parse_amount_holds_a_symbol_to_the_statement_currency(raw, currency, expected):
    assert parse_amount(raw, credit_negative=True, currency=currency) == expected


# ---------------------------------------------------------------------------
# A line matched by number whose amount can't be read (decisions §647)
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("tolerance", [Decimal("0.01"), Decimal("500")])
def test_number_matched_line_with_an_unreadable_amount_has_no_difference(tolerance):
    """`INV-1,"£5,000.00"` on a EUR statement names our EUR 200 invoice. Read
    as 0 its "difference" was -200, our own total shown as the gap in EUR, and
    under a 500 tolerance the line was `matched`. Its gap is unknown: an
    `amount_mismatch` with no difference, never `matched`."""
    lines = parse_statement_csv('Invoice,Amount\nINV-1,"£5,000.00"\n'.encode(), currency="EUR")
    ledger = [_ledger("INV-1", Decimal("200.00"), currency="EUR")]
    results, summary = reconcile(lines, ledger, amount_tolerance=tolerance)
    (line,) = results
    assert line.classification == CLASS_AMOUNT_MISMATCH
    assert line.matched_invoice_id == ledger[0].id
    assert line.statement_amount is None
    assert line.amount_difference is None
    assert summary.matched_count == 0
    assert line_unreconciled_amount(line.classification, line.statement_amount, None) is None


# ---------------------------------------------------------------------------
# A three-letter code beside the figure is currency evidence too
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "raw,currency,expected",
    [
        ("EUR 1,250.00", "EUR", Decimal("1250.00")),
        ("1.250,00 EUR", "EUR", Decimal("1250.00")),
        ("1.250,00EUR", "EUR", Decimal("1250.00")),
        ("eur 1,250.00", "EUR", Decimal("1250.00")),
        ("-EUR 40.00", "EUR", Decimal("-40.00")),
        ("EUR -40.00", "EUR", Decimal("-40.00")),
        ("(EUR 40.00)", "EUR", Decimal("-40.00")),
        ("R$ 1.000,00", "BRL", Decimal("1000.00")),
        ("GBP 1,250.00", "EUR", None),
        ("1,250.00 GBP", "EUR", None),
        ("CHF 1,000.00", "EUR", None),
        ("R$ 1.000,00", "EUR", None),
        ("R$ 1.000,00", "USD", None),
        ("USD €40", "EUR", None),
    ],
)
def test_parse_amount_holds_a_code_to_the_statement_currency(raw, currency, expected):
    assert parse_amount(raw, credit_negative=True, currency=currency) == expected
    assert contradicts_currency(raw, currency) is (expected is None)


def test_parse_csv_keeps_a_line_whose_code_names_another_currency():
    """`GBP 1,250.00` with no invoice number on a EUR statement used to read as
    unparseable and be dropped: money the supplier says is open, gone without a
    trace. It is kept, with no amount and its raw cell."""
    csv = b'Invoice,Amount\n,"GBP 1,250.00"\n,"CHF 1,000.00"\n,"EUR 75.00"\n'
    lines = parse_statement_csv(csv, currency="EUR")
    assert [(ln.invoice_number, ln.amount) for ln in lines] == [
        (None, None),
        (None, None),
        (None, Decimal("75.00")),
    ]
    assert lines[0].raw["Amount"] == "GBP 1,250.00"


def test_parse_csv_keeps_a_line_whose_amount_cannot_be_read():
    """A cell carrying a figure nobody can read (`12 34 kr`, an over-range
    value) is an open item of unknown size, not noise: kept with no amount.
    A blank or dash placeholder with no invoice number is still dropped."""
    csv = b'Invoice,Amount\n,"1.234,56 kr"\n,9999999999999999999.99\n,-\n,\n'
    lines = parse_statement_csv(csv, currency="EUR")
    assert [(ln.invoice_number, ln.amount) for ln in lines] == [(None, None), (None, None)]


def test_line_unreconciled_amount_reads_a_legacy_number_matched_line_as_unknown():
    """Runs saved before the §647 amendment stored a number-matched line with no
    readable amount as `amount_mismatch` with `-ledger` as its difference, or as
    `matched` under the tolerance. Read here, both are of unknown size."""
    assert line_unreconciled_amount(CLASS_AMOUNT_MISMATCH, None, Decimal("-200")) is None
    assert line_unreconciled_amount(CLASS_MATCHED, None, Decimal("-0.01")) is None
    assert line_unreconciled_amount(CLASS_MATCHED, Decimal("5"), Decimal("0")) == Decimal("0")


@pytest.mark.parametrize(
    "raw,expected",
    [
        ("-(-100)", None),
        ("-(100)", None),
        ("--100", None),
        ("+-100", None),
        ("+100", Decimal("100")),
        ("(100)", Decimal("-100")),
        ("1.23457E+11", None),
        ("1e5", None),
        ("1_000", None),
        ("１２３", None),
        ("XYZ 100", None),
        ("INV 100", None),
    ],
)
def test_parse_amount_refuses_what_it_would_have_to_guess(raw, expected):
    """A double sign has no single meaning; scientific notation (an Excel
    export's lossy `1.23457E+11`), underscores and non-ASCII digits are not a
    statement figure; a three-letter word ISO 4217 does not list is not a
    code. Each is unreadable rather than guessed."""
    assert parse_amount(raw, credit_negative=True, currency="USD") == expected


@pytest.mark.parametrize(
    "raw,currency,expected",
    [
        ("RMB 1,000.00", "CNY", Decimal("1000.00")),
        ("250.00 CNH", "CNY", Decimal("250.00")),
        ("NIS 40", "ILS", Decimal("40")),
        ("RMB 1,000.00", "USD", None),
        ("250.00 RMB", "USD", None),
        ("NIS 40", "EUR", None),
    ],
)
def test_parse_amount_reads_a_currency_alias_as_the_code_it_means(raw, currency, expected):
    assert parse_amount(raw, credit_negative=True, currency=currency) == expected
    assert contradicts_currency(raw, currency) is (expected is None)


# ---------------------------------------------------------------------------
# CR / DR markers state the sign (decisions §647)
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "raw,expected",
    [
        # Vendor statement: a positive figure is what we owe; CR is a credit
        # to our account (negative), DR a debit (what we owe, positive).
        ("250.00 CR", Decimal("-250.00")),
        ("250.00CR", Decimal("-250.00")),
        ("250.00 cr", Decimal("-250.00")),
        ("CR 250.00", Decimal("-250.00")),
        ("250.00 DR", Decimal("250.00")),
        ("€250.00 Cr", Decimal("-250.00")),
        ("EUR 250.00 CR", Decimal("-250.00")),  # a code one side, the marker the other
        ("250.00 EURCR", None),  # code and marker run together: unreadable
        # An explicit sign beside a marker is two sign markers: unreadable.
        ("-250.00 CR", None),
        ("(250.00) CR", None),
        ("-250.00 DR", None),
        ("250.00 CR DR", None),
    ],
)
def test_parse_amount_reads_a_cr_dr_marker_as_the_sign(raw, expected):
    """`250.00 CR` on a supplier statement is a credit of 250 to us. Read
    before as 250 owed (CSV: unreadable; PDF: the bare `250.00`)."""
    assert parse_amount(raw, credit_negative=True, currency="EUR") == expected


def test_parse_csv_reads_a_cr_line_as_a_credit():
    lines = parse_statement_csv(b"Invoice,Amount\nCN-1,250.00 CR\nINV-2,99.00 DR\n", currency="USD")
    assert [ln.amount for ln in lines] == [Decimal("-250.00"), Decimal("99.00")]


# ---------------------------------------------------------------------------
# reconcile — three-decimal currencies (decisions §826)
# ---------------------------------------------------------------------------


def test_a_kwd_statement_matches_within_one_fils_not_one_cent():
    """A dinar statement line ten fils off our invoice is an amount mismatch;
    one fils off still matches. USD keeps its one-cent band."""
    ledger = [_ledger("A", "100.000", currency="KWD"), _ledger("B", "100.000", currency="KWD")]
    results, _ = reconcile([_stmt("A", "100.001"), _stmt("B", "100.010")], ledger, currency="KWD")
    by_num = {r.statement_invoice_number: r for r in results}
    assert by_num["A"].classification == CLASS_MATCHED
    assert by_num["B"].classification == CLASS_AMOUNT_MISMATCH
    assert by_num["B"].amount_difference == Decimal("0.010")

    results, _ = reconcile([_stmt("A", "100.01")], [_ledger("A", "100.00")], currency="USD")
    assert results[0].classification == CLASS_MATCHED


def test_a_kwd_line_keeps_its_fils_on_the_create_body():
    from pydantic import ValidationError

    from app.schemas.vendor_statement_recon import ReconciliationCreate

    body = ReconciliationCreate(
        vendor_id=str(uuid.uuid4()),
        statement_date=date(2026, 12, 1),
        currency="KWD",
        lines=[{"invoice_number": "A", "amount": "1.234"}],
    )
    assert body.lines[0].amount == Decimal("1.234")
    with pytest.raises(ValidationError, match="more decimal places"):
        ReconciliationCreate(
            vendor_id=str(uuid.uuid4()),
            statement_date=date(2026, 12, 1),
            currency="USD",
            lines=[{"invoice_number": "A", "amount": "1.234"}],
        )

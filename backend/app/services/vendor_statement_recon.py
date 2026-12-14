"""Vendor statement reconciliation — the pure matching engine.

A supplier periodically sends a **statement of open items**: every invoice it
believes we still owe, as of a `statement_date`. Reconciling that statement
against our own AP ledger is a core month-end-close task. This module is the
pure engine: it parses the supplier's CSV into :class:`StatementLine`s and
matches those against our :class:`LedgerInvoice`s, classifying each line into
one of the four reconciliation outcomes the ORM models define
(``app.models.vendor_statement_recon``):

  * ``matched``               — statement line ↔ our invoice, amounts agree
  * ``amount_mismatch``       — same invoice, amounts differ beyond tolerance
  * ``missing_on_our_side``   — supplier billed it, we have no invoice
  * ``missing_on_their_side`` — we have an open invoice the statement omitted

The module is **pure**: no DB session, no I/O, no network, no ``async``. It
operates on dataclasses only, and every money value is :class:`~decimal.Decimal`
(never float). The local CSV-parsing helpers (`_find_col`, `parse_date`,
`parse_amount`) mirror the forgiving idioms in
``app.services.bank_reconciliation`` but are reimplemented here so the engine
stays self-contained. The one shared import is ``services.numeric_bounds`` —
itself pure — because "does this Decimal fit that column?" must be answered the
same way in every bulk-intake parser or the three drift apart.

See ``backend/docs/vendor-statement-reconciliation.md``.
"""

from __future__ import annotations

import csv
import io
import re
import uuid
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal, InvalidOperation

from app.models.vendor_statement_recon import (
    CLASS_AMOUNT_MISMATCH,
    CLASS_MATCHED,
    CLASS_MISSING_OUR_SIDE,
    CLASS_MISSING_THEIR_SIDE,
)

# Which separator is the decimal point. A statement is written in exactly one
# convention throughout, which is the fact this module leans on — a single token
# often cannot say which one it is in. The RULES live in
# `services/decimal_convention` and are re-exported here (every existing caller
# and test imports them from this module), because AI invoice extraction reads
# model-produced money strings and must reach the same answer by the same rules
# rather than re-deriving them — see `decisions.md` §27.
from app.services.decimal_convention import (  # noqa: F401 — re-exported
    AMOUNT_CONVENTION_EU,
    AMOUNT_CONVENTION_US,
    AmountConvention,
    apply_convention,
    convention_proved_by,
    detect_convention,
)
from app.services.numeric_bounds import STATEMENT_NUMERIC, fits_numeric
from app.utils.currency_code import iso_currency_or_none, known_iso_currency_or_none
from app.utils.dates import parse_ambiguous_date
from app.utils.minor_units import input_step

# Matching tolerances — overridable per call. One cent; a three-decimal
# currency (KWD, BHD, …) matches within one fils instead (`reconcile`'s
# ``currency``, ``minor_units.input_step``; decisions §826).
DEFAULT_AMOUNT_TOLERANCE = Decimal("0.01")
DEFAULT_DATE_WINDOW_DAYS = 5

_ZERO = Decimal("0")


class StatementParseError(ValueError):
    """Raised when a statement CSV can't be parsed at the structural level —
    no header, no data rows, or neither an invoice-number nor an amount column.
    The caller (`/api/vendor-statements`) turns this into a 422 with the
    message attached."""


# ---------------------------------------------------------------------------
# Dataclasses
# ---------------------------------------------------------------------------


@dataclass
class StatementLine:
    """One parsed supplier-statement line (the supplier's view)."""

    invoice_number: str | None
    invoice_date: date | None
    amount: Decimal | None
    status: str | None
    raw: dict = field(default_factory=dict)


@dataclass
class LedgerInvoice:
    """One of OUR open invoices, projected into a minimal shape the engine
    needs — built by the router from `Invoice` rows.

    ``currency`` is carried for reporting only: the engine never converts and
    never compares across currencies, so **the caller must hand in a
    single-currency candidate set** (the router filters the ledger query to the
    statement's own currency). A mixed set would let a EUR 1 000 invoice
    amount-match a USD 1 000 statement line and displace the real one.
    """

    id: uuid.UUID
    invoice_number: str
    amount: Decimal
    invoice_date: date | None
    currency: str
    status: str


@dataclass
class ReconLineResult:
    """The engine's per-line verdict — maps onto `VendorStatementReconLine`."""

    classification: str
    statement_invoice_number: str | None
    statement_date: date | None
    statement_amount: Decimal | None
    statement_status: str | None
    matched_invoice_id: uuid.UUID | None
    ledger_amount: Decimal | None
    amount_difference: Decimal | None
    match_method: str | None
    raw: dict | None


@dataclass
class ReconSummary:
    """The denormalised outcome rollup — maps onto the run's count/total
    columns."""

    line_count: int
    matched_count: int
    amount_mismatch_count: int
    missing_our_side_count: int
    missing_their_side_count: int
    statement_total: Decimal
    ledger_total: Decimal


# ---------------------------------------------------------------------------
# Normalisation
# ---------------------------------------------------------------------------


def normalize_invoice_number(value: str | None) -> str:
    """Canonicalise an invoice number for matching: strip, upper-case, and
    drop every non-alphanumeric character. ``None`` / blank → ``""``.

    So ``"INV-001"``, ``"inv 001"`` and ``"#INV001"`` all collapse to
    ``"INV001"`` and match each other.
    """
    if not value:
        return ""
    return "".join(c for c in value.upper() if c.isalnum())


# ---------------------------------------------------------------------------
# CSV parsing helpers (local copies of bank_reconciliation idioms)
# ---------------------------------------------------------------------------

# Column-header synonyms — case + whitespace insensitive.
_INVOICE_HEADERS = {
    "invoice",
    "invoice number",
    "invoice_number",
    "invoice no",
    "invoice #",
    "number",
    "ref",
    "reference",
    "document",
    "document number",
}
_DATE_HEADERS = {
    "date",
    "invoice date",
    "invoice_date",
    "document date",
    "due date",
}
_AMOUNT_HEADERS = {
    "amount",
    "balance",
    "open balance",
    "outstanding",
    "amount due",
    "total",
}
_STATUS_HEADERS = {"status", "state"}


def _find_col(headers: list[str], candidates: set[str]) -> str | None:
    """Return the first header **in ``headers`` order** that matches any
    candidate (case + whitespace insensitive), else ``None``.

    Scanning the headers rather than the candidate set is load-bearing.
    ``candidates`` is a ``set`` and CPython randomises string hashing per
    process, so iterating it made the choice between two columns that BOTH
    match — a statement carrying ``Amount`` *and* ``Balance``, or ``Invoice
    Date`` *and* ``Due Date`` — depend on ``PYTHONHASHSEED``. The same file
    could then reconcile off a different money column on a different worker.
    Header order is deterministic and is what this docstring always claimed:
    the leftmost matching column wins.
    """
    for header in headers:
        if header.strip().lower() in candidates:
            return header
    return None


def parse_date(raw: str | None, *, day_first: bool = False) -> date | None:
    """Accept ISO, YYYY/MM/DD, the genuinely ambiguous M/D/Y-or-D/M/Y slash
    form, and a dotted D.M.Y/M.D.Y form. Returns ``None`` on a blank or
    unrecognised value (never raises).

    Public because the PDF intake path (``vendor_statement_extraction``)
    normalises an extraction adapter's raw date STRING with the same parser the
    CSV path uses — one statement date format story, not two.

    The SLASHED numeric case (``01/02/2026``) can't be read from the string
    alone, so it's resolved by the caller-supplied ``day_first`` (the org's
    own configured locale signal — see
    ``app.utils.dates.resolve_day_first_preference``) via the shared
    ``parse_ambiguous_date`` helper — never a hardcoded US-first order. A
    DOTTED date stays hardcoded day-first (``15.01.2026`` = 15 January) — that
    convention is a property of the SEPARATOR, not the org's locale, so it
    isn't threaded through ``day_first``.
    """
    if not raw:
        return None
    raw = raw.strip()
    if not raw:
        return None
    for fmt in ("%Y-%m-%d", "%Y/%m/%d"):
        try:
            return datetime.strptime(raw, fmt).date()
        except ValueError:
            continue
    ambiguous = parse_ambiguous_date(raw, day_first=day_first)
    if ambiguous is not None:
        return ambiguous
    for fmt in ("%d.%m.%Y", "%m.%d.%Y", "%Y.%m.%d"):
        try:
            return datetime.strptime(raw, fmt).date()
        except ValueError:
            continue
    return None


# Whitespace stripped from inside a number: a space or non-breaking space is
# itself a thousands separator in French convention (``1 234,56``).
_AMOUNT_WHITESPACE = " \t\xa0\u202f"

# The currency symbols a statement cell may carry, either side of the number
# (``$850.00`` / ``850,00 €``), each with the ISO codes it is consistent with.
# A symbol is not decoration: it states the figure's currency, so a cell whose
# symbol no code here allows for the statement's currency is refused rather than
# read as that currency (decisions §160, §647). ``$`` and ``¥`` are shared by
# several currencies and prove only the family; ``€`` and ``£`` name one (the
# pound's pegged territories print ``£`` too).
_SYMBOL_CURRENCIES: dict[str, frozenset[str]] = {
    "€": frozenset({"EUR"}),
    "£": frozenset({"GBP", "GIP", "FKP", "SHP"}),
    "¥": frozenset({"JPY", "CNY"}),
    "$": frozenset(
        {
            "USD", "CAD", "AUD", "NZD", "SGD", "HKD", "TWD", "BSD", "BBD", "BZD",
            "BMD", "BND", "KYD", "FJD", "GYD", "JMD", "LRD", "NAD", "SBD", "SRD",
            "TTD", "XCD", "MXN", "ARS", "CLP", "COP", "CUP", "DOP", "UYU", "BRL",
        }
    ),
}  # fmt: skip

# A dollar sign with a letter prefix names one currency, not the family:
# ``R$ 1.000,00`` is reais, ``US$`` US dollars. Matched before the bare ``$``,
# and only uppercase, the way they are printed.
_PREFIXED_DOLLARS: dict[str, str] = {
    "R$": "BRL", "US$": "USD", "CA$": "CAD", "C$": "CAD", "AU$": "AUD", "A$": "AUD",
    "NZ$": "NZD", "HK$": "HKD", "S$": "SGD", "NT$": "TWD", "MX$": "MXN",
}  # fmt: skip
_PREFIXED_DOLLAR = re.compile(
    r"(?<![A-Za-z])(?:"
    + "|".join(re.escape(p) for p in sorted(_PREFIXED_DOLLARS, key=len, reverse=True))
    + r")"
)

# A run of letters in an amount cell. Three letters at the start or end of the
# figure (sign and parentheses aside) that ISO 4217 lists are a code
# (``GBP 1,250.00``, ``1.250,00 EUR``) and state its currency as a symbol does.
# Any other letters are left in place, so the cell does not parse.
_LETTER_RUN = re.compile(r"[A-Za-z]+")

# `CR` / `DR` beside a figure (either side, any case, with or without a space)
# states its sign. Which sign is the caller's convention: on a supplier
# statement a positive figure is what we owe, so CR (a credit to our account)
# is negative; on a bank statement a positive figure is money in, so CR is
# positive (`parse_amount(credit_negative=...)`).
_SIGN_MARKERS = frozenset({"CR", "DR"})
_BARE_FIGURE = re.compile(r"[0-9.,]*[0-9][0-9.,]*")
_AFFIX_PUNCTUATION = "-+()"


@dataclass(frozen=True)
class _AmountCore:
    """A raw amount cell reduced by :func:`_amount_core`."""

    core: str  # bare digits and separators
    negative: bool  # an explicit sign: leading `-`, or wrapping parentheses
    signed: bool  # any explicit sign marker (`-`, `+`, parentheses)
    stated: tuple[frozenset[str], ...]  # per symbol or code, the ISO codes it allows
    marker: str | None  # "CR" / "DR" printed beside the figure, or None


def _amount_core(raw: str | None) -> _AmountCore | None:
    """Reduce a raw amount token to bare digits-and-separators, its sign, the
    currency evidence it carried (one set of consistent ISO codes per symbol
    or code printed beside the figure) and any ``CR`` / ``DR`` marker.

    Returns ``None`` when nothing numeric is left (a blank cell, a ``"-"``
    placeholder), or when two ``CR`` / ``DR`` markers are printed. Accounting
    parentheses and a leading minus both mean negative.
    """
    if raw is None:
        return None
    s = str(raw).strip()
    if not s:
        return None
    stated: list[frozenset[str]] = []
    for prefixed in _PREFIXED_DOLLAR.findall(s):
        stated.append(frozenset({_PREFIXED_DOLLARS[prefixed]}))
    s = _PREFIXED_DOLLAR.sub("", s)
    for ch, codes in _SYMBOL_CURRENCIES.items():
        if ch in s:
            stated.append(codes)
            s = s.replace(ch, "")
    for ch in _AMOUNT_WHITESPACE:
        s = s.replace(ch, "")
    affixes = []
    markers: list[str] = []
    for m in _LETTER_RUN.finditer(s):
        at_edge = not s[: m.start()].strip(_AFFIX_PUNCTUATION) or not s[m.end() :].strip(
            _AFFIX_PUNCTUATION
        )
        if not at_edge:
            continue
        word = m.group().upper()
        if word in _SIGN_MARKERS:
            markers.append(word)
            affixes.append(m.span())
            continue
        code = known_iso_currency_or_none(word) if len(word) == 3 else None
        if code is not None:
            stated.append(frozenset({code}))
            affixes.append(m.span())
    if len(markers) > 1:
        return None
    for start, end in reversed(affixes):
        s = s[:start] + s[end:]
    # At most ONE sign marker: a leading `-` or `+`, or wrapping parentheses.
    # `-(100)` or `--100` has no single meaning, so it is left unparseable
    # rather than guessed (a CR / DR beside an explicit sign: `parse_amount`).
    negative = signed = False
    if s.startswith("(") and s.endswith(")"):
        negative = signed = True
        s = s[1:-1]
    elif s[:1] in ("-", "+"):
        negative = s[0] == "-"
        signed = True
        s = s[1:]
    if not s or not any(ch.isdigit() for ch in s):
        return None
    return _AmountCore(
        core=s,
        negative=negative,
        signed=signed,
        stated=tuple(stated),
        marker=markers[0] if markers else None,
    )


def sign_marker(raw: str | None) -> str | None:
    """The ``CR`` / ``DR`` marker printed beside a figure, or ``None``."""
    parsed = _amount_core(raw)
    return parsed.marker if parsed is not None else None


def contradicts_currency(raw: str | None, currency: str) -> bool:
    """True when ``raw`` carries a currency symbol or code ``currency`` cannot
    wear.

    ``-£1,000.00`` and ``GBP 1,000.00`` on a EUR statement are GBP figures;
    read as EUR either would clear a EUR payment or invoice of the same digits.
    A bare number, or a symbol or code consistent with ``currency`` (``€`` or
    ``EUR`` on EUR, ``$`` on USD or CAD, ``R$`` only on BRL), does not
    contradict it.
    """
    parsed = _amount_core(raw)
    if parsed is None:
        return False
    code = iso_currency_or_none(currency) or ""
    return any(code not in allowed for allowed in parsed.stated)


def amount_unreadable(
    raw: str | None, *, currency: str, convention: AmountConvention | None = None
) -> bool:
    """True when ``raw`` carries a figure (any digit) that :func:`parse_amount`
    cannot read as a ``currency`` amount: another currency's symbol or code,
    a figure wrapped in text it cannot parse (``1.234,56 kr``), or a value too
    wide for the column.

    Such a cell is money of unknown size, never "no amount": a vendor-statement
    line carrying one is kept even without an invoice number, and blocks close.
    A cell with no digit at all (blank, ``-``, ``n/a``) states no figure.
    """
    if raw is None or not any(ch.isdigit() for ch in str(raw)):
        return False
    return parse_amount(raw, credit_negative=True, currency=currency, convention=convention) is None


def detect_amount_convention(raw_values: Iterable[str | None]) -> AmountConvention | None:
    """Resolve the decimal convention a whole statement is written in.

    A statement is internally consistent, so the full token set answers what a
    single token cannot — one unambiguous ``1.234,56`` anywhere in the document
    settles every bare ``1.200`` in it. Thin wrapper over the shared
    :func:`~app.services.decimal_convention.detect_convention`: this one knows
    how to reduce a statement CELL to a core, that one owns the rules.
    """
    cores = []
    for raw in raw_values:
        parsed = _amount_core(raw)
        if parsed is not None:
            cores.append(parsed.core)
    return detect_convention(cores)


def parse_amount(
    raw: str | None,
    *,
    currency: str | None,
    convention: AmountConvention | None = None,
    credit_negative: bool,
) -> Decimal | None:
    """Accept ``1234.56``, ``1,234.56``, ``(1,234.56)`` (negative), ``$``,
    ``-1234.56`` — and their European equivalents ``1.234,56`` / ``850,00``.
    Returns the signed Decimal, or ``None`` on a blank / unparseable value
    (e.g. ``"-"``).

    ``convention`` is the document-level answer from
    :func:`detect_amount_convention`. It is consulted **only** for the one
    genuinely ambiguous shape (a single separator with a three-digit tail);
    every self-describing token is read on its own terms, so a token cannot be
    mis-read just because the rest of the document voted otherwise. Without it
    that ambiguous shape reads as US.

    Public for the same reason as :func:`parse_date`: the PDF intake path turns
    an adapter's raw amount STRING into money here, so a model's output and a
    CSV cell become a ``Decimal`` by exactly the same rules — and neither ever
    passes through a float.

    An amount too wide for ``vendor_statement_recon_lines.statement_amount``
    ``Numeric(21, 3)`` is ``None``, which both callers already treat as "this
    row carries no amount" (kept if it has an invoice number to match on,
    skipped if it has neither) rather than one cell failing the whole run on the
    flush. Being the shared parser, this one bound covers the CSV upload AND the
    PDF/extraction path. Scale is deliberately not enforced: the flush rounds
    it onto the statement currency's grid (the cent, or a dinar's fils), and a
    supplier's own statement is not ours to refuse over an extra decimal (see
    ``services/numeric_bounds``).

    ``currency`` is the statement's currency. A cell whose symbol contradicts
    it (:func:`contradicts_currency`: a symbol or three-letter code naming
    another currency) is ``None``, never that currency's figure; a code equal
    to ``currency`` is read and dropped like a matching symbol. Required, so a
    caller states it: ``None`` reads the magnitude only, for a caller with no
    currency to hold the cell to (none in ``app/``).

    A ``CR`` / ``DR`` marker beside the figure states its sign.
    ``credit_negative`` is the statement's convention: ``True`` (a supplier
    statement, where a positive figure is what we owe) reads CR as negative
    and DR as positive; ``False`` (a bank statement, where a positive figure is
    money in) the reverse. Required, like ``currency``, so no caller inherits
    the wrong statement's sign. A marker beside an explicit sign
    (``-250.00 CR``), or two markers, is unreadable."""
    if currency is not None and contradicts_currency(raw, currency):
        return None
    parsed = _amount_core(raw)
    if parsed is None:
        return None
    core, negative = parsed.core, parsed.negative
    if parsed.marker is not None:
        # A CR / DR marker beside an explicit sign is two sign markers.
        if parsed.signed:
            return None
        negative = (parsed.marker == "CR") == credit_negative
    # ASCII digits and separators only. `Decimal` also reads `1E+2` (an Excel
    # export's lossy `1.23457E+11`), `1_000`, full-width and other-script
    # digits; none is a statement figure, so each is unreadable, not guessed.
    if not _BARE_FIGURE.fullmatch(core):
        return None
    core = apply_convention(core, convention)
    try:
        amount = Decimal(core)
    except (InvalidOperation, ValueError):
        return None
    if not fits_numeric(amount, *STATEMENT_NUMERIC):
        return None
    return -amount if negative else amount


def parse_statement_csv(
    raw_csv: bytes, *, currency: str, day_first: bool = False
) -> list[StatementLine]:
    """Parse a supplier-statement CSV into a list of :class:`StatementLine`.

    Forgiving: decodes ``utf-8-sig`` (BOM-tolerant) and falls back to
    ``latin-1``; sniffs the header row and accepts common column synonyms for
    the invoice-number / date / amount / status fields.

    Structural failures raise :class:`StatementParseError`:
      * empty body or fewer than two rows (header + ≥1 data row);
      * header carrying neither an invoice-number column nor an amount column.

    A data row with an unparseable amount **and** no invoice number is skipped
    (it carries nothing to match on); otherwise the row is kept with whatever
    parsed (``amount`` may be ``None``). ``currency`` is the statement's: an
    amount whose symbol or code contradicts it is never read as that currency.
    Such a line, like one whose amount cell holds anything else unreadable
    (:func:`amount_unreadable`), is kept with no amount, even without an
    invoice number, and its raw cell stays on the line.

    ``day_first`` resolves the ambiguous slashed statement-date column (see
    ``app.utils.dates.resolve_day_first_preference``).
    """
    try:
        text = raw_csv.decode("utf-8-sig")
    except UnicodeDecodeError:
        text = raw_csv.decode("latin-1", errors="replace")

    rows = list(csv.reader(io.StringIO(text)))
    if not rows or len(rows) < 2:
        raise StatementParseError("CSV is empty or has no data rows")

    headers = [h.strip() for h in rows[0]]
    invoice_col = _find_col(headers, _INVOICE_HEADERS)
    date_col = _find_col(headers, _DATE_HEADERS)
    amount_col = _find_col(headers, _AMOUNT_HEADERS)
    status_col = _find_col(headers, _STATUS_HEADERS)

    if not invoice_col and not amount_col:
        raise StatementParseError(
            "CSV header is missing both an invoice-number column "
            f"(expected one of {sorted(_INVOICE_HEADERS)}) and an amount column "
            f"(expected one of {sorted(_AMOUNT_HEADERS)})"
        )

    idx = {h: i for i, h in enumerate(headers)}
    lines: list[StatementLine] = []

    # Resolve the decimal convention across the WHOLE amount column before
    # parsing any of it: a supplier writing ``850,00`` means 850.00, and only
    # the other rows can prove that. See :func:`detect_amount_convention`.
    convention: AmountConvention | None = None
    if amount_col:
        amount_idx = idx[amount_col]
        convention = detect_amount_convention(
            row[amount_idx] for row in rows[1:] if len(row) > amount_idx
        )

    for row in rows[1:]:
        if not any(cell.strip() for cell in row):
            continue  # blank line
        if len(row) < len(headers):
            row = row + [""] * (len(headers) - len(row))

        invoice_number = row[idx[invoice_col]].strip() if invoice_col else ""
        invoice_number = invoice_number or None
        statement_date = parse_date(row[idx[date_col]], day_first=day_first) if date_col else None
        amount = (
            parse_amount(
                row[idx[amount_col]], convention=convention, credit_negative=True, currency=currency
            )
            if amount_col
            else None
        )
        status = row[idx[status_col]].strip() if status_col else None
        status = status or None

        # A row that carries nothing to match on (no number AND no usable
        # amount) is noise — skip it. One whose amount cell holds a figure we
        # cannot read as the statement's currency (another currency's symbol or
        # code, text, an over-range value) is not: it is money the supplier
        # says is open, kept with no amount (its raw cell on the line) so it
        # reaches a reviewer and blocks close.
        unreadable = amount_col is not None and amount_unreadable(
            row[idx[amount_col]], currency=currency, convention=convention
        )
        if amount is None and not invoice_number and not unreadable:
            continue

        raw = {headers[i]: (row[i] if i < len(row) else "") for i in range(len(headers))}
        lines.append(
            StatementLine(
                invoice_number=invoice_number,
                invoice_date=statement_date,
                amount=amount,
                status=status,
                raw=raw,
            )
        )

    return lines


# ---------------------------------------------------------------------------
# Reconciliation engine
# ---------------------------------------------------------------------------


def _dates_within_window(a: date | None, b: date | None, window_days: int) -> bool:
    """Amount-equality already qualifies the candidate; the date window only
    narrows it WHEN both dates are present. A missing date passes (we don't
    have the signal to reject on)."""
    if a is None or b is None:
        return True
    return abs((a - b).days) <= window_days


def reconcile(
    statement_lines: list[StatementLine],
    ledger_invoices: list[LedgerInvoice],
    *,
    currency: str | None = None,
    amount_tolerance: Decimal | None = None,
    date_window_days: int = DEFAULT_DATE_WINDOW_DAYS,
) -> tuple[list[ReconLineResult], ReconSummary]:
    """Reconcile a supplier statement against our ledger.

    ``currency`` is the statement's: a matched line's amounts agree when they
    differ by no more than ``amount_tolerance``, by default one unit of that
    currency's grid (one cent, or one fils; ``minor_units.input_step``).

    Deterministic and stable-ordered: results come back in statement-line
    order; each ledger invoice is consumed by at most one statement line.
    Every line's exact normalised invoice number is matched first, across the
    whole statement, and only then does the amount-equal / date-window
    fallback run (in input order) over the lines still unmatched. After the
    statement lines, every unconsumed ledger invoice yields one
    ``missing_on_their_side`` result.

    Returns ``(results, summary)``.
    """
    band = amount_tolerance if amount_tolerance is not None else input_step(currency)
    consumed: set[uuid.UUID] = set()
    results: list[ReconLineResult] = []

    # Pre-index ledger invoices by normalised number for the exact-number leg.
    # First-wins on a number collision, mirroring the linear scan below.
    by_number: dict[str, list[LedgerInvoice]] = {}
    for inv in ledger_invoices:
        by_number.setdefault(normalize_invoice_number(inv.invoice_number), []).append(inv)

    # Leg 1, over EVERY line before any Leg 2: exact normalised invoice-number
    # match against an unconsumed ledger invoice. Run as its own pass so a line
    # whose number we don't hold can't take, by amount + date coincidence, an
    # invoice a LATER line names exactly (which would report the unknown line
    # `matched` and the invoice we do hold as missing).
    number_matches: dict[int, LedgerInvoice] = {}
    for i, line in enumerate(statement_lines):
        key = normalize_invoice_number(line.invoice_number)
        if not key:
            continue
        for inv in by_number.get(key, []):
            if inv.id not in consumed:
                number_matches[i] = inv
                consumed.add(inv.id)
                break

    # Leg 2 then runs in input order over the lines Leg 1 left unmatched.
    for i, line in enumerate(statement_lines):
        match: LedgerInvoice | None = number_matches.get(i)
        method: str | None = "invoice_number" if match is not None else None

        # Leg 2: amount-equal + date-window fallback.
        if match is None and line.amount is not None:
            for inv in ledger_invoices:
                if inv.id in consumed:
                    continue
                if inv.amount == line.amount and _dates_within_window(
                    line.invoice_date, inv.invoice_date, date_window_days
                ):
                    match = inv
                    method = "amount_date"
                    break

        if match is None:
            results.append(
                ReconLineResult(
                    classification=CLASS_MISSING_OUR_SIDE,
                    statement_invoice_number=line.invoice_number,
                    statement_date=line.invoice_date,
                    statement_amount=line.amount,
                    statement_status=line.status,
                    matched_invoice_id=None,
                    ledger_amount=None,
                    amount_difference=None,
                    match_method=None,
                    raw=line.raw,
                )
            )
            continue

        consumed.add(match.id)
        # A line matched by number whose amount could not be read (blank, in
        # another currency, unparseable) has an unknown gap. Read as 0, its
        # "difference" was our own invoice total presented as the gap in the
        # statement's currency, and a small invoice under the tolerance read
        # `matched`. It is an `amount_mismatch` with no difference: never
        # matched, and of unknown size to the close gate (decisions §647).
        amount_difference: Decimal | None = None
        classification = CLASS_AMOUNT_MISMATCH
        if line.amount is not None:
            amount_difference = line.amount - match.amount
            if abs(amount_difference) <= band:
                classification = CLASS_MATCHED
        results.append(
            ReconLineResult(
                classification=classification,
                statement_invoice_number=line.invoice_number,
                statement_date=line.invoice_date,
                statement_amount=line.amount,
                statement_status=line.status,
                matched_invoice_id=match.id,
                ledger_amount=match.amount,
                amount_difference=amount_difference,
                match_method=method,
                raw=line.raw,
            )
        )

    # Every unconsumed ledger invoice → one missing_on_their_side row.
    for inv in ledger_invoices:
        if inv.id in consumed:
            continue
        results.append(
            ReconLineResult(
                classification=CLASS_MISSING_THEIR_SIDE,
                statement_invoice_number=None,
                statement_date=None,
                statement_amount=None,
                statement_status=None,
                matched_invoice_id=inv.id,
                ledger_amount=inv.amount,
                amount_difference=None,
                match_method=None,
                raw=None,
            )
        )

    summary = _build_summary(results)
    return results, summary


def _build_summary(results: list[ReconLineResult]) -> ReconSummary:
    matched = amount_mismatch = missing_our = missing_their = 0
    statement_total = _ZERO
    ledger_total = _ZERO
    for r in results:
        if r.classification == CLASS_MATCHED:
            matched += 1
        elif r.classification == CLASS_AMOUNT_MISMATCH:
            amount_mismatch += 1
        elif r.classification == CLASS_MISSING_OUR_SIDE:
            missing_our += 1
        elif r.classification == CLASS_MISSING_THEIR_SIDE:
            missing_their += 1

        # statement_total: every statement-origin line (i.e. not the
        # their-side orphans, which have no statement amount).
        if r.classification != CLASS_MISSING_THEIR_SIDE and r.statement_amount is not None:
            statement_total += r.statement_amount

        # ledger_total: the ledger amount of every invoice we matched.
        if (
            r.classification in (CLASS_MATCHED, CLASS_AMOUNT_MISMATCH)
            and r.ledger_amount is not None
        ):
            ledger_total += r.ledger_amount

    return ReconSummary(
        line_count=len(results),
        matched_count=matched,
        amount_mismatch_count=amount_mismatch,
        missing_our_side_count=missing_our,
        missing_their_side_count=missing_their,
        statement_total=statement_total,
        ledger_total=ledger_total,
    )


def line_unreconciled_amount(
    classification: str,
    statement_amount: Decimal | None,
    amount_difference: Decimal | None,
) -> Decimal | None:
    """The materiality contribution of one reconciliation line — the unresolved
    money it represents toward a close-readiness threshold:

      * ``missing_on_our_side``  → ``abs(statement_amount)`` (we owe it, untracked)
      * ``amount_mismatch``      → ``abs(amount_difference)`` (the gap to resolve)
      * everything else          → ``0``

    ``None`` for a ``missing_on_our_side`` line with no readable amount, and for
    an ``amount_mismatch`` with no difference (a line matched by number whose
    amount could not be read): blank, in another currency, or unparseable. Its
    size is unknown, so the caller treats it as over any threshold rather than
    as zero. Never raises on ``None`` inputs.
    """
    if classification == CLASS_MISSING_OUR_SIDE:
        return abs(statement_amount) if statement_amount is not None else None
    if classification in (CLASS_AMOUNT_MISMATCH, CLASS_MATCHED) and statement_amount is None:
        # Matched by number with no readable amount. Runs saved before §647's
        # amendment stored such a line with `amount_difference = -ledger` (or as
        # `matched` under the tolerance); read here, not backfilled, so they
        # block close too.
        return None
    if classification == CLASS_AMOUNT_MISMATCH:
        return abs(amount_difference) if amount_difference is not None else None
    return _ZERO

"""Shared building blocks for the ``extract_statement`` adapter capability.

Three pieces, all pure and free of adapter imports (so the vision adapters can
import this without a cycle — ``ollama`` already imports ``claude_vision``):

* :data:`STATEMENT_EXTRACTION_PROMPT` (a local Ollama model) and
  :data:`CLAUDE_STATEMENT_EXTRACTION_PROMPT` (Claude) — one wording built from
  one function, so a fix to the rules lands in both. They differ only in the
  answer shape: Ollama answers each field as a ``{value, confidence}`` object;
  Claude answers each field as a plain string with the confidences in a
  sibling ``confidence`` object, the shape its JSON Schema can hold
  (``claude_vision.STATEMENT_OUTPUT_SCHEMA``, decisions §696).
* :func:`parse_statement_payload` — the model's JSON, in either shape → a
  :class:`StatementExtractionResult`, tolerant of a missing / malformed field
  and never raising.
* :func:`scan_statement_text` — a deterministic, offline reader for a
  statement's text layer. This is the ``mock`` adapter's stand-in for a model
  (same role the mock payment adapter's synthetic settlement plays), which is
  what makes the whole PDF-statement path exercisable on a dev laptop with no
  cloud credential. It is NOT a production statement parser: it reads the
  common ``number  date  amount`` row and deliberately gives up on anything
  else rather than guessing.

See ``backend/docs/vendor-statement-reconciliation.md`` § PDF intake.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from app.services.extraction_adapters.base import (
    STATEMENT_REASON_NO_LINES,
    STATEMENT_REASON_UNREADABLE,
    StatementExtractionResult,
    StatementLineExtraction,
    coerce_confidence,
)
from app.utils.currency_code import known_iso_currency_or_none

_FIELD_OBJECT_ROW = """\
    {
      "invoice_number": {"value": "string", "confidence": 0.95},
      "invoice_date": {"value": "YYYY-MM-DD or \\"\\" when absent", "confidence": 0.9},
      "amount": {"value": "decimal string", "confidence": 0.95},
      "status": {"value": "string or \\"\\" when absent", "confidence": 0.5}
    }"""

_CONFIDENCE_MAP_ROW = """\
    {
      "invoice_number": "string",
      "invoice_date": "YYYY-MM-DD or \\"\\" when absent",
      "amount": "decimal string",
      "status": "string or \\"\\" when absent",
      "confidence": {"invoice_number": 0.95, "invoice_date": 0.9, "amount": 0.95, "status": 0.5}
    }"""


def _statement_prompt(row_example: str, confidence_rule: str) -> str:
    return f"""You are reading a SUPPLIER STATEMENT OF OPEN \
ITEMS — the list of invoices one supplier believes are still unpaid, as of a \
statement date. This is NOT a single invoice: extract every open-item ROW.

Return a JSON object with exactly this structure:

```json
{{
  "lines": [
{row_example}
  ]
}}
```

Rules:
- One entry per open-item row. Skip column headers, page furniture, subtotals,
  the statement total, and any "balance forward" line.
- "amount" is the OPEN balance for that row exactly as printed, including
  any currency symbol or code beside it (for example "£1,250.00",
  "1.250,00 €" or "GBP 1,250.00"), and any CR or DR marker beside it
  ("250.00 CR"). Do not convert it or drop the symbol, code or marker. A
  credit is negative — a parenthesised figure such as (250.00) means
  -250.00 — unless it is printed with a CR marker, which already says so.
- {confidence_rule} Be honest about uncertainty:
  0.95-1.0 clearly printed, 0.8-0.94 legible, 0.5-0.79 partially obscured or
  guessed, an empty string "" with 0.0 when the field is not present.
- NEVER invent a row that is not printed on the document. Return an empty
  "lines" array if this document is not a statement of open items.

Return ONLY the JSON object, no other text."""


#: The free-text prompt (``ollama``): each field a ``{value, confidence}`` object.
STATEMENT_EXTRACTION_PROMPT = _statement_prompt(
    _FIELD_OBJECT_ROW, "Confidence is per field, between 0.0 and 1.0."
)

#: Claude's prompt: the answer shape of ``claude_vision.STATEMENT_OUTPUT_SCHEMA``.
CLAUDE_STATEMENT_EXTRACTION_PROMPT = _statement_prompt(
    _CONFIDENCE_MAP_ROW,
    "Each field's value is a string; its confidence, between 0.0 and 1.0, goes "
    'under the same name in the row\'s "confidence" object.',
)


def _field(item: dict, name: str) -> tuple[str | None, float]:
    """Read one field of a row, in either answer shape.

    Claude's: a plain value, its confidence under the same name in the row's
    ``confidence`` object (missing → 0.0). Ollama's: a ``{"value": ...,
    "confidence": ...}`` object. A bare scalar with no ``confidence`` object
    beside it (some models drop the wrapper) is read at 0.5; any junk shape is
    tolerated."""
    if name not in item:
        return None, 0.0
    raw = item[name]
    confidences = item.get("confidence")
    # Same 0.0-1.0 contract the invoice path enforces: a model answering on a
    # 0-100 scale would otherwise put "9500% confident" on the run's
    # provenance panel, and a junk shape would raise.
    if isinstance(raw, dict):
        value = raw.get("value")
        confidence = coerce_confidence(raw.get("confidence"))
    elif isinstance(confidences, dict):
        value, confidence = raw, coerce_confidence(confidences.get(name))
    else:
        value, confidence = raw, 0.5
    if value is None:
        return None, 0.0
    text = str(value).strip()
    if not text:
        return None, 0.0
    return text, confidence


def parse_statement_payload(data: object, provider: str) -> StatementExtractionResult:
    """Turn a model's JSON payload into a :class:`StatementExtractionResult`.

    A row carrying neither an invoice number nor an amount has nothing to match
    on and is dropped (the same rule the CSV parser applies). A payload that
    isn't a ``{"lines": [...]}`` object at all is ``unreadable_response``; a
    well-formed payload with no usable row is ``no_lines_found`` — the caller
    surfaces those differently, because one is a provider problem and the other
    is "this document isn't a statement".
    """
    if not isinstance(data, dict) or not isinstance(data.get("lines"), list):
        return StatementExtractionResult(
            available=True,
            provider=provider,
            reason=STATEMENT_REASON_UNREADABLE,
            raw_response=data if isinstance(data, dict) else None,
        )

    lines: list[StatementLineExtraction] = []
    confidences: list[float] = []
    for item in data["lines"]:
        if not isinstance(item, dict):
            continue
        number, number_conf = _field(item, "invoice_number")
        line_date, _ = _field(item, "invoice_date")
        amount, amount_conf = _field(item, "amount")
        line_status, _ = _field(item, "status")
        if number is None and amount is None:
            continue
        row_conf = [c for c in (number_conf, amount_conf) if c > 0]
        confidence = sum(row_conf) / len(row_conf) if row_conf else 0.0
        confidences.append(confidence)
        lines.append(
            StatementLineExtraction(
                invoice_number=number,
                invoice_date=line_date,
                amount=amount,
                status=line_status,
                confidence=confidence,
                raw=item,
            )
        )

    if not lines:
        return StatementExtractionResult(
            available=True,
            provider=provider,
            reason=STATEMENT_REASON_NO_LINES,
            raw_response=data,
        )

    return StatementExtractionResult(
        available=True,
        success=True,
        lines=lines,
        overall_confidence=(sum(confidences) / len(confidences)) if confidences else 0.0,
        provider=provider,
        raw_response=data,
    )


# --------------------------------------------------------------------------- #
# Deterministic offline reader (the `mock` adapter's stand-in for a model)
# --------------------------------------------------------------------------- #

# A date column: 2026-01-15 / 01/20/2026 / 20-01-2026 / 15.01.2026. Deliberately
# loose on ordering — the caller re-parses the token with the reconciliation
# engine's own forgiving date parser, so this only has to *recognise* a date,
# not read it.
#
# The dot is what lets a European statement parse at all: unrecognised,
# `15.01.2026` reads as a second IDENTIFIER-shaped token, and the row is then
# refused by the exactly-one-identifier rule — so every dotted-date row was
# skipped. It cannot swallow a European amount, because a date needs three
# numeric components and the middle one at most two digits, while a European
# grouped amount (`1.234.567`) has three-digit groups throughout.
_DATE_TOKEN = re.compile(r"^\d{1,4}[-./]\d{1,2}[-./]\d{1,4}$")

# A money column, in EITHER decimal convention:
#   US  1200 / 1,200.00 / $1,200.00 / -1200.00 / (250.00)
#   EU  1.200 / 1.234,56 / €1.234,56 / 850,00 / 1.234,56 € / 1.234,56€
# The two alternatives are "grouped" (at least one three-digit run behind a
# separator, optional decimal tail) and "plain" (digits, optional decimal tail).
# Groups are pinned to exactly three digits on purpose: it is what keeps a
# European dotted DATE (``15.01.2026``) from reading as an amount, which a
# looser ``[\d.,]*`` would happily match. Which separator is the decimal point
# is NOT decided here — `vendor_statement_recon.parse_amount` resolves that
# against the whole document's convention.
#
# A currency symbol may sit on either side (``R$`` and the other lettered
# dollars included), and so may a three-letter code (``GBP 1,250.00``,
# ``1.250,00 EUR``). The token is handed on as printed, symbol or code
# included: it states the figure's currency, and the importer holds it to the
# statement's (decisions §647). A symbol or code printed as its own word is
# glued to the figure beside it first (:func:`_glue_currency_marks`).
_SYMBOL = r"(?:(?:R|US|CA|C|AU|A|NZ|HK|S|NT|MX)?\$|[€£¥])"
_NUMBER = r"(?:\d{1,3}(?:[.,]\d{3})+(?:[.,]\d{1,2})?|\d+(?:[.,]\d{1,2})?)"
_AMOUNT_TOKEN = re.compile(rf"^\(?[-+]?(?:{_SYMBOL} ?)?[-+]?{_NUMBER}(?: ?{_SYMBOL})?\)?$")
# The same figure with a code on one side. Glued without a space, the figure
# must carry a separator, so an identifier such as ``INV1001`` never reads as
# money in some currency ``INV``.
_CODED_AMOUNT = re.compile(
    rf"^\(?[-+]?(?:(?P<lead>[A-Z]{{3}})(?P<lsp> ?))?(?P<num>[-+]?{_SYMBOL}?{_NUMBER}{_SYMBOL}?)"
    rf"(?:(?P<tsp> ?)(?P<trail>[A-Z]{{3}}))?\)?$"
)
# A ``CR`` / ``DR`` sign marker on either side of a figure, any case, with or
# without a space after it (``250.00 CR``, ``250.00cr``), with one before it
# (``DR 99.00``; glued, ``CR123`` / ``CR-123`` are credit-note numbers). Only
# beside a MONEY-shaped figure: ``5001CR`` and ``DR 30`` are a reference and a
# terms column. Kept on the token: the importer reads it as the sign
# (`vendor_statement_recon.parse_amount`), and refuses one beside an explicit
# sign (``CR -250.00``) as unreadable, which keeps the row.
_SIGN_MARKER_AFFIX = re.compile(
    r"^(?:(?:[cC][rR]|[dD][rR]) (?P<lead>.+)|(?P<trail>.+?) ?(?:[cC][rR]|[dD][rR]))$"
)
_SIGN_MARKER_WORD = re.compile(r"^(?:[cC][rR]|[dD][rR])$")

# A symbol or code printed as its own word: ``GBP 1,250.00``, ``1.250,00 €``.
_CURRENCY_MARK = re.compile(rf"^(?:{_SYMBOL}|[A-Z]{{3}})$")

# Confidence a heuristic text read is worth. Below every model's clearly-printed
# band on purpose: this reader recognises a shape, it does not read a document.
_SCAN_CONFIDENCE = 0.6


def _without_sign_marker(token: str) -> str:
    """``token`` with one ``CR`` / ``DR`` marker taken off either side."""
    m = _SIGN_MARKER_AFFIX.match(token)
    return (m["lead"] or m["trail"]) if m is not None else token


def _is_amount(token: str) -> bool:
    bare = _without_sign_marker(token)
    if bare != token:
        # A marker printed as its own word AFTER the figure (`250 CR`) is a
        # sign even on a statement with no cents; before it (`DR 30`, `CR
        # 1234`) or glued on (`5001CR`), only beside money.
        if re.search(r" [cCdD][rR]$", token):
            return _is_amount(bare)
        return _is_money(bare)
    if _AMOUNT_TOKEN.match(token):
        return True
    m = _CODED_AMOUNT.match(token)
    if m is None or (m["lead"] is None) == (m["trail"] is None):
        return False  # no code, or one on each side
    if known_iso_currency_or_none(m["lead"] or m["trail"]) is None:
        return False  # `250.00 DUE`: a word, not a currency
    spaced = m["lsp"] if m["lead"] else m["tsp"]
    return bool(spaced) or any(sep in m["num"] for sep in ".,")


def _is_currency_mark(token: str) -> bool:
    """A symbol, or a code ISO 4217 lists: ``INV``, ``REF`` and ``DUE`` are the
    same shape as ``GBP`` and must not be glued to the figure beside them."""
    if not _CURRENCY_MARK.match(token):
        return False
    if any(sym in token for sym in "$€£¥"):
        return True
    return known_iso_currency_or_none(token) is not None


def _glue_currency_marks(tokens: list[str]) -> list[str]:
    """Join a symbol or code printed as its own word to the figure beside it.

    ``GBP 1,250.00`` and ``1.250,00 €`` split into two tokens, and the figure
    read alone lost the currency it was printed in: on a USD statement
    ``1.250,00 €`` read as USD. The mark joins the figure on its right, else the
    one on its left, with one space, as printed. A row's first token is never a
    mark (it is the reference's prefix, ``INV 1001``), and a date never takes
    one.
    """
    out: list[str] = []
    i = 0
    while i < len(tokens):
        token = tokens[i]
        if i > 0 and _SIGN_MARKER_WORD.match(token):
            # A CR / DR word joins only a money-shaped figure: `DR 30` beside a
            # terms column, or `CR 1234` as a document-type column, is not one.
            right = tokens[i + 1] if i + 1 < len(tokens) else None
            if right is not None and _is_money(right) and not _DATE_TOKEN.match(right):
                out.append(f"{token} {right}")
                i += 2
                continue
            if out and _is_amount(out[-1]) and not _DATE_TOKEN.match(out[-1]):
                out[-1] = f"{out[-1]} {token}"
                i += 1
                continue
        elif i > 0 and _is_currency_mark(token):
            right = tokens[i + 1] if i + 1 < len(tokens) else None
            if right is not None and _AMOUNT_TOKEN.match(right) and not _DATE_TOKEN.match(right):
                out.append(f"{token} {right}")
                i += 2
                continue
            if out and _is_amount(out[-1]) and not _DATE_TOKEN.match(out[-1]):
                out[-1] = f"{out[-1]} {token}"
                i += 1
                continue
        out.append(token)
        i += 1
    return out


def _is_identifier_candidate(token: str) -> bool:
    """Could this token be the row's invoice reference?

    Digit-bearing (a reference always carries digits) but not a bare short run
    — a leading row counter (``1``, ``2``) or a terms figure (``Net 30``) is
    digits without being an identifier. Deliberately shape-only: an all-digit
    invoice number is real, so this cannot demand a letter. Telling a real
    reference from a PO number is what the caller's exactly-one rule does.
    """
    if not any(ch.isdigit() for ch in token):
        return False
    return not (token.isdigit() and len(token) < 4)


def _is_money(token: str) -> bool:
    """Is this token unambiguously MONEY, rather than merely a number?

    Money on a statement carries a decimal fraction, a thousands separator, or a
    currency symbol. A bare integer does not: on a real statement row the bare
    integers are the payment-terms column (``Net 30``) and the aging-days column
    (``45``), both of which sit *before* the balance. Taking the first
    amount-shaped token without this distinction reads ``INV-1 2026-01-15 Net 30
    1,200.00`` as a 30.00 open item — silently wrong money, which is worse on
    this feature than no line at all.
    """
    if not _is_amount(token):
        return False
    # Either separator counts, in either convention: ``1.200`` is a European
    # thousands group and ``850,00`` a European decimal, and both are money for
    # exactly the same reason ``1,200`` and ``850.00`` are. So does a symbol or
    # a currency code (only an amount-shaped token reaches here, so letters are
    # one).
    return any(sym in token for sym in ".,$€£¥") or any(ch.isalpha() for ch in token)


@dataclass(frozen=True)
class StatementScan:
    """What the offline reader made of a statement's text layer.

    Two numbers, not one, because "how many rows did you skip?" has no honest
    single answer here. The reader walks every physical line — blank lines,
    the vendor block, column headers, ``Page 1 of 2``, the statement total —
    through the same loop as a real open item, and a count of everything it
    declined would report dozens of skips on a clean statement. That number
    would train a reviewer to ignore it, which is worse than not showing one.

    So the skip is CLASSIFIED where it happens, and only one class is reported:

    * **Not a row** (silent) — the line never looked like an open item. It had
      no identifier-shaped token, or nothing money-shaped followed one, or its
      "reference" was a money figure trailed by four more (a totals footer).
      Column headers, page furniture, totals and ``balance forward`` land here.
    * **Ambiguous** (:attr:`ambiguous_skips`) — the line DID look like an open
      item, and the reader refused to pick between two readings of it: two
      money columns (which one is the open balance?), a second
      reference-shaped column left of the amount (which one is the invoice
      number?), or a reference that is itself a figure with exactly one figure
      after it (a real ``5001.01`` reference, or a summary block's first
      column?). This is the class a clerk needs to know about, because the run
      below is short by exactly this many supplier rows and our own invoices
      for them will surface as ``missing_on_their_side``.

    A clean ``number date amount`` statement therefore reports **zero**; an
    aging-bucket statement reports one per data row. The split IS the feature —
    a bare total would be noise.
    """

    lines: list[StatementLineExtraction] = field(default_factory=list)
    ambiguous_skips: int = 0


def scan_statement_text(text: str) -> StatementScan:
    """Read ``number [date] amount`` rows out of a statement's text layer.

    Deterministic and conservative. A row is kept only when an identifier token
    is followed by a money token — read strictly left to right:

    1. the identifier is the first digit-bearing token that isn't the date and
       isn't a bare run of fewer than four digits (that's a row counter or a
       page number, never an invoice reference — while ``1001`` legitimately
       is one);
    2. the amount is the row's one unambiguous MONEY token after it (see
       :func:`_is_money`). **Exactly one, or the row is skipped.** Falling back
       to a lone amount-shaped integer covers a statement that prints no cents.
    3. nothing amount-shaped may sit to the RIGHT of that amount, or the row is
       skipped — a terms (``Net 30``) or aging-days column prints BEFORE the
       balance, a second money column AFTER it, and the two are identical in
       shape, so position is what tells them apart.

    Ordering is what does the filtering. ``Total 1,800.50`` and
    ``Balance forward 500.00`` take the money token as their identifier and
    then find nothing after it; ``Page 1 of 2``'s only digits are bare short
    runs; the column header has no digits at all.

    **Why "exactly one" and not "the first".** A row with two money columns is
    ``number date invoice-amount balance-due`` or ``number date balance
    aging-bucket`` — and nothing on the row says which. Picking either produces
    a plausible figure that may be the wrong one, and a wrong open balance is
    exactly the failure this reader must not have. Skipping is loud instead:
    our own invoice for that row surfaces as ``missing_on_their_side``, a
    difference the clerk sees and chases. Every ambiguity here resolves to
    skipping. A multi-column or aging-bucket statement is the case this reader
    cannot resolve honestly, and the answer there is a vision provider
    (``ollama`` locally, ``claude_vision`` deployed), not a smarter guess.

    Every skip is classified as it happens — see :class:`StatementScan` for why
    only the ambiguous class is counted and reported.
    """
    lines: list[StatementLineExtraction] = []
    ambiguous_skips = 0
    for physical in text.splitlines():
        row = physical.strip()
        if not row:
            continue  # not a row
        tokens = _glue_currency_marks(row.split())
        if len(tokens) < 2:
            continue  # not a row

        date_idx = next((i for i, t in enumerate(tokens) if _DATE_TOKEN.match(t)), None)

        number_idx = next(
            (
                i
                for i, token in enumerate(tokens)
                if i != date_idx and _is_identifier_candidate(token)
            ),
            None,
        )
        if number_idx is None:
            # Not a row: no identifier-shaped token at all. The column header
            # and `Page 1 of 2` land here.
            continue

        # Is the token we took as the row's REFERENCE itself unambiguous money?
        # Three row shapes make this true, and they are not the same case:
        #
        #   Total                              1,800.50   <- nothing follows
        #   Total  1,200.00  850.50  410.00    2,460.50   <- aging footer
        #   Current: 1,200.00   Past due:        850.00   <- summary block
        #
        # None may be ACCEPTED. The third used to be: exactly one figure follows,
        # so it booked a fabricated open item keyed on "1,200.00" for 850.00 —
        # the invented money this whole reader exists to avoid.
        #
        # But it must not become a SILENT drop either, because a bare numeric
        # reference carrying cents (`5001.01`, a revision/split suffix; `2026.01`,
        # a year.sequence) is a real supplier format and is indistinguishable
        # from the summary block's first column. Refusing it is right — every
        # ambiguity here resolves to skipping — and refusing it quietly is not:
        # the clerk would lose a genuine open item with nothing to chase.
        #
        # So the verdict is deferred to where the row's shape is known: the
        # `exactly one figure follows` case is reported as an ambiguous skip (see
        # below), and the other two stay silent, because nothing on this planet
        # prints a real open item as `Total  a  b  c  d`. Money needs cents, a
        # thousands separator, or a currency symbol on a bare numeric token, so
        # `INV-1001`, `100234`, `2026-001`, `2026.001` (three decimals),
        # `SI-2026.01` and `1.234,56` never reach any of this.
        reference_is_money = _is_money(tokens[number_idx])

        trailing = [i for i in range(number_idx + 1, len(tokens)) if i != date_idx]
        # Unambiguous money first; a lone amount-shaped integer only when the
        # row printed no cents at all. Either way: exactly one, or skip.
        candidates = [i for i in trailing if _is_money(tokens[i])] or [
            i for i in trailing if _is_amount(tokens[i])
        ]
        if not candidates:
            # Not a row: nothing money-shaped follows the identifier. `Total
            # 1,800.50` and `Balance forward 500.00` take the money token AS
            # their identifier and then find nothing after it.
            continue
        if len(candidates) > 1:
            # Ambiguous: two money columns and nothing on the row says which is
            # the open balance. The aging-bucket layout is this case.
            #
            # ...unless the reference is money too, in which case this is a
            # totals row (`Total  1,200.00  850.50  410.00  2,460.50`) and not a
            # supplier row at all. No real open item prints one reference and
            # four figures, so counting it would inflate every aging statement's
            # figure by one — the footer masquerading as a lost row.
            if not reference_is_money:
                ambiguous_skips += 1
            continue
        amount_idx = candidates[0]

        # ...and exactly ONE identifier-shaped token may sit to its LEFT, or the
        # row is skipped. Same reasoning as the money rule above, applied to the
        # match key instead of the figure: a PO/reference column or an aging
        # label prints left of the invoice number and is identical in shape to
        # it, so taking the FIRST one silently books the wrong key —
        #
        #   PO 4502  INV-1  2026-01-15  500.00   -> booked as invoice "4502"
        #   0-30     INV-1  2026-01-15  500.00   -> booked as invoice "0-30"
        #
        # Neither misreads the AMOUNT, which is why the two earlier column fixes
        # didn't catch them; both misroute the reconciliation. A wrong key is
        # softer than a wrong balance only while the amount+date fallback
        # happens to land — outside the date window, or on an amount collision,
        # it produces exactly the false discrepancy this reader exists to avoid.
        # Ambiguity resolves to skipping here too.
        identifiers = [
            i for i in range(amount_idx) if i != date_idx and _is_identifier_candidate(tokens[i])
        ]
        if len(identifiers) != 1:
            # Always MORE than one here, never zero — `number_idx` is itself an
            # identifier candidate left of the amount, so it is always in this
            # list. `!= 1` is written rather than `> 1` so the guard survives a
            # future change to how the identifier is chosen. Either way the row
            # looked like an open item, so it is the ambiguous class.
            ambiguous_skips += 1
            continue

        # ...and nothing numeric may sit to the RIGHT of it. Position is the
        # only shape-independent signal separating the two mixed layouts:
        #
        #   INV-1  2026-01-15  Net 30    1,200.00   <- terms/aging, LEFT: fine
        #   INV-1  2026-01-15  1200.00   800        <- second column, RIGHT: skip
        #
        # The bare integer in both is identical in shape ("30" vs "800"), so
        # "not money" alone can't tell them apart. But a terms or aging-days
        # column is printed BEFORE the balance and a second money column AFTER
        # it, and only the second one makes which figure is open ambiguous.
        if any(_is_amount(tokens[i]) for i in trailing if i > amount_idx):
            # Ambiguous for the same reason as the two-money-column case: this
            # only fires when a money token was chosen and something
            # amount-shaped still sits to its right, i.e. a second column.
            ambiguous_skips += 1
            continue

        if reference_is_money:
            # Everything about this row says "open item" except its reference,
            # which is a figure. `5001.01  2026-01-15  500.00` (a real revision
            # suffix) and `Current: 1,200.00  Past due: 850.00` (a summary block)
            # are the same shape, and nothing here can tell them apart — so it is
            # refused, and REPORTED. This is the one skip that would otherwise
            # cost a clerk a genuine supplier row with no signal; counted, it
            # says "N rows were skipped as ambiguous" and points at the CSV /
            # vision alternative that can read them.
            ambiguous_skips += 1
            continue

        lines.append(
            StatementLineExtraction(
                invoice_number=tokens[number_idx],
                invoice_date=tokens[date_idx] if date_idx is not None else None,
                amount=tokens[amount_idx],
                status=None,
                confidence=_SCAN_CONFIDENCE,
                raw={"text": row},
            )
        )
    return StatementScan(lines=lines, ambiguous_skips=ambiguous_skips)

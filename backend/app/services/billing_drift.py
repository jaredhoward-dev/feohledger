"""Vendor billing drift: a new charge line, and a recurring fee that went up.

Two invoice warnings (issue #803 B), both computed against the SAME vendor's
own history, so a reviewer sees what no single invoice shows on its own:

* ``new_charge_line`` — a line this vendor has never billed on an earlier
  approved invoice (a programme or "protection" fee switched on after a free
  trial is the case this exists for). Silent until the vendor has
  ``min_prior_invoices`` approved invoices with lines, so a vendor's first few
  bills do not all flag.
* ``fee_increase`` — a fee-like line (``FEE_KEYWORDS``) whose amount is higher
  than the same charge on the vendor's most recent earlier approved invoice
  in the SAME currency, by more than ``fee_increase_tolerance_pct``.

Both are warnings and block nothing (decisions §686). A ``warning`` finding
also opens one non-blocking ``billing_drift`` queue row per invoice
(``invoice_warnings._refresh_billing_drift_exception``, decisions §833). A
person reads them at approval or from the queue.

The module is split as the price-variance check is: pure functions over
already-shaped rows (unit-testable, deterministic, ``Decimal`` only), plus one
async loader, :func:`billing_drift_warnings`, which reads this invoice's lines
and the vendor's history in exactly two statements however long the history
is. ``invoice_warnings.refresh_warnings`` calls it.

Matching is on a normalised description (:func:`normalize_charge`): lowercase,
digits, month names and punctuation stripped, whitespace collapsed, so "Admin
fee - March 2026" and "Admin Fee (April 2026)" are one charge. Two normalised
descriptions that differ only a little ("admin fee" / "admin fees") still match
through :func:`difflib.SequenceMatcher` at ``charge_match_similarity``. An
``item_code`` both sides carry matches exactly as well.
"""

from __future__ import annotations

import difflib
import logging
import re
from collections import Counter
from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.invoice import Invoice, InvoiceLineItem
from app.models.invoice_status import APPROVED_OR_BEYOND_STATUSES
from app.services.invoice_warning_catalog import warning

logger = logging.getLogger(__name__)

__all__ = [
    "BILLING_DRIFT_HISTORY_LIMIT",
    "DEFAULT_BILLING_DRIFT_SETTINGS",
    "FEE_KEYWORDS",
    "FeeIncrease",
    "NewChargeLine",
    "BILLING_DRIFT_THRESHOLD_BOUNDS",
    "billing_drift_settings",
    "billing_drift_threshold_problem",
    "billing_drift_warnings",
    "detect_fee_increases",
    "detect_new_charge_lines",
    "is_fee_like",
    "normalize_charge",
]

#: Newest history line rows read per check. A charge last billed further back
#: than this reads as new: the limit is stated in the substantiation row.
BILLING_DRIFT_HISTORY_LIMIT = 500

#: Per-tenant knobs, overridable under ``Organization.settings.enrichment`` (the
#: block the price-variance thresholds already live in). The on/off switches are
#: ``fraud_rules.new_charge_line_enabled`` / ``fee_increase_enabled``.
DEFAULT_BILLING_DRIFT_SETTINGS: dict = {
    "new_charge_min_prior_invoices": 3,
    "charge_match_similarity": Decimal("0.85"),
    "fee_increase_tolerance_pct": Decimal("5.0"),
}

#: Words (and two-word phrases) that make a line a FEE for ``fee_increase``.
#: Whole-word match on the normalised description.
FEE_KEYWORDS: frozenset[str] = frozenset(
    {
        "fee",
        "fees",
        "surcharge",
        "surcharges",
        "program",
        "programme",
        "protection",
        "admin",
        "administration",
        "administrative",
        "processing",
        "handling",
        "convenience",
        "levy",
        "service charge",
        "finance charge",
        "late charge",
    }
)

_HUNDRED = Decimal("100")
_TENTH = Decimal("0.1")
_CENTS = Decimal("0.01")

_MONTHS = (
    "january february march april may june july august september october "
    "november december jan feb mar apr jun jul aug sep sept oct nov dec"
).split()
_MONTH_WORD = re.compile(r"\b(?:" + "|".join(_MONTHS) + r")\b")
_NON_LETTER = re.compile(r"[\W\d_]+")


def normalize_charge(description: str | None) -> str | None:
    """Lowercase, strip digits / dates / month names / punctuation, collapse
    whitespace. ``None`` when nothing is left (an unmatchable line)."""
    if description is None:
        return None
    s = _NON_LETTER.sub(" ", str(description).lower())
    s = _MONTH_WORD.sub(" ", s)
    s = " ".join(s.split())
    return s or None


def is_fee_like(normalized: str | None) -> bool:
    """True when a normalised description names a fee (``FEE_KEYWORDS``)."""
    if not normalized:
        return False
    words = normalized.split()
    if any(w in FEE_KEYWORDS for w in words):
        return True
    pairs = {f"{a} {b}" for a, b in zip(words, words[1:], strict=False)}
    return bool(pairs & FEE_KEYWORDS)


def _code(row: dict) -> str | None:
    code = row.get("item_code")
    if code is None or not str(code).strip():
        return None
    return str(code).strip().lower()


def _currency(value) -> str | None:
    """Upper-case ISO code, or ``None`` — and ``None`` never compares."""
    if value is None or not str(value).strip():
        return None
    return str(value).strip().upper()


def _positive(row: dict, key: str) -> Decimal | None:
    """``row[key]`` as an exact, positive ``Decimal``, else ``None``. Never float."""
    v = row.get(key)
    if v is None:
        return None
    try:
        d = Decimal(str(v))
    except (InvalidOperation, ValueError):
        return None
    return d if d.is_finite() and d > 0 else None


def _comparable(draft: dict, previous: dict) -> tuple[Decimal, Decimal] | None:
    """The like-for-like pair to compare: unit prices when BOTH lines carry one
    (the price creep #803 is about, and a quantity change cannot move it), else
    both totals, else ``None``. Never a total against a unit price."""
    for key in ("unit_price", "total"):
        now, before = _positive(draft, key), _positive(previous, key)
        if now is not None and before is not None:
            return now, before
    return None


#: Letters at each end of a word the fuzzy-match pre-filter buckets on.
_PREFIX = 3


def _prefixes(norm: str) -> set[str]:
    """Each word's first AND last ``_PREFIX`` letters, so a one-letter slip at
    either end of a word still leaves it a shared key."""
    return {f"<{w[:_PREFIX]}" for w in norm.split()} | {f">{w[-_PREFIX:]}" for w in norm.split()}


class _CandidateIndex:
    """Normalised history descriptions, for :meth:`closest`.

    Exact hits are a set lookup. ``difflib`` then runs only over candidates
    that share at least half the query's word-end keys (``_prefixes``):
    two descriptions at 0.85 similarity share almost every word, so the bucket
    keeps the real matches ("admin fees" / "admin fee", "programme" /
    "program") while a 500-line history stops costing 500 ratio computations
    per draft line. Results are memoised per query."""

    def __init__(self, norms) -> None:
        self._all = set(norms)
        self._by_prefix: dict[str, list[str]] = {}
        for n in sorted(self._all):
            for pre in _prefixes(n):
                self._by_prefix.setdefault(pre, []).append(n)
        self._memo: dict[str, str | None] = {}

    def closest(self, norm: str, similarity: Decimal) -> str | None:
        """Exact match, else the closest candidate at or above ``similarity``."""
        if norm in self._all:
            return norm
        if norm not in self._memo:
            mine = _prefixes(norm)
            shared = Counter(c for pre in mine for c in self._by_prefix.get(pre, ()))
            need = (len(mine) + 1) // 2
            pool = sorted(c for c, k in shared.items() if k >= need)
            hit = difflib.get_close_matches(norm, pool, n=1, cutoff=float(similarity))
            self._memo[norm] = hit[0] if hit else None
        return self._memo[norm]


@dataclass(frozen=True)
class NewChargeLine:
    line_index: int
    description: str
    fee_like: bool


@dataclass(frozen=True)
class FeeIncrease:
    line_index: int
    description: str
    amount: Decimal
    previous_amount: Decimal
    delta_pct: Decimal  # quantized to 0.1, always positive


def detect_new_charge_lines(
    draft_lines: list[dict],
    history_lines: list[dict],
    *,
    min_prior_invoices: int,
    similarity: Decimal,
) -> list[NewChargeLine]:
    """Draft lines that match no line on the vendor's earlier invoices.

    ``history_lines`` rows carry ``invoice_id``; the check is silent until they
    span at least ``min_prior_invoices`` distinct invoices. A draft line with
    no usable description is skipped (nothing to call new)."""
    prior = {r.get("invoice_id") for r in history_lines if r.get("invoice_id") is not None}
    if len(prior) < max(1, int(min_prior_invoices)):
        return []
    seen_codes = {c for c in (_code(r) for r in history_lines) if c}
    seen = _CandidateIndex(
        n for n in (normalize_charge(r.get("description")) for r in history_lines) if n
    )

    out: list[NewChargeLine] = []
    flagged: set[str] = set()
    for idx, line in enumerate(draft_lines):
        code = _code(line)
        if code and code in seen_codes:
            continue
        norm = normalize_charge(line.get("description"))
        if norm is None or norm in flagged:
            continue
        if seen.closest(norm, similarity) is not None:
            continue
        flagged.add(norm)
        out.append(
            NewChargeLine(
                line_index=idx,
                description=str(line.get("description")).strip(),
                fee_like=is_fee_like(norm),
            )
        )
    return out


def detect_fee_increases(
    draft_lines: list[dict],
    history_lines: list[dict],
    *,
    currency: str | None,
    tolerance_pct: Decimal,
    similarity: Decimal,
) -> list[FeeIncrease]:
    """Fee-like draft lines charged more than the same charge last time.

    ``history_lines`` must be newest first, each carrying its invoice's
    ``currency``. Only history in the draft's own ``currency`` is read; with
    no valid draft currency nothing is compared (fail closed). "Last time" is
    the newest matching same-currency history row with a positive amount."""
    cur = _currency(currency)
    if cur is None:
        return []

    # Newest matching same-currency row per charge; the comparison basis is
    # chosen per pair in `_comparable`, never per side.
    by_code: dict[str, dict] = {}
    by_norm: dict[str, dict] = {}
    for row in history_lines:
        if _currency(row.get("currency")) != cur:
            continue
        if _positive(row, "unit_price") is None and _positive(row, "total") is None:
            continue
        code = _code(row)
        if code:
            by_code.setdefault(code, row)  # newest first: first wins
        norm = normalize_charge(row.get("description"))
        if norm:
            by_norm.setdefault(norm, row)
    index = _CandidateIndex(by_norm)

    out: list[FeeIncrease] = []
    for idx, line in enumerate(draft_lines):
        norm = normalize_charge(line.get("description"))
        if not is_fee_like(norm):
            continue
        code = _code(line)
        prev_row = by_code.get(code) if code else None
        if prev_row is None:
            hit = index.closest(norm, similarity)
            prev_row = by_norm.get(hit) if hit else None
        if prev_row is None:
            continue
        pair = _comparable(line, prev_row)
        if pair is None:
            continue
        amt, previous = pair
        if amt <= previous:
            continue
        exact_pct = (amt - previous) / previous * _HUNDRED
        if exact_pct <= tolerance_pct:  # judged unrounded; rounded only to print
            continue
        out.append(
            FeeIncrease(
                line_index=idx,
                description=str(line.get("description")).strip(),
                amount=amt.quantize(_CENTS, ROUND_HALF_UP),
                previous_amount=previous.quantize(_CENTS, ROUND_HALF_UP),
                delta_pct=exact_pct.quantize(_TENTH, ROUND_HALF_UP),
            )
        )
    return out


#: The range a SAVED ``settings.enrichment`` billing-drift threshold may take:
#: :func:`billing_drift_threshold_problem` refuses one outside it on save
#: (``PATCH /api/organization/billing-drift-thresholds``, decisions §798,
#: §804). The engine's reader, :func:`billing_drift_settings`, is wider on
#: purpose (its docstring). ``(low, low_inclusive, high)``; ``high`` is always
#: inclusive. None is an amount: a count of invoices, a ``difflib`` ratio and a
#: percent, so no currency.
BILLING_DRIFT_THRESHOLD_BOUNDS: dict[str, tuple[Decimal, bool, Decimal]] = {
    "new_charge_min_prior_invoices": (Decimal("0"), True, Decimal("100")),
    "charge_match_similarity": (Decimal("0"), False, Decimal("1")),
    "fee_increase_tolerance_pct": (Decimal("0"), True, Decimal("1000")),
}
#: The thresholds that are whole numbers.
_INTEGER_THRESHOLDS = frozenset({"new_charge_min_prior_invoices"})


def _coerce_threshold(key: str, raw: object) -> int | Decimal | None:
    """``raw`` as the typed value of threshold ``key``, or ``None`` when it is
    not a finite number inside :data:`BILLING_DRIFT_THRESHOLD_BOUNDS` (a
    ``bool`` is not a number here, nor is a fraction for a count)."""
    if isinstance(raw, bool) or not isinstance(raw, (int, float, str, Decimal)):
        return None
    try:
        value = Decimal(str(raw).strip())
    except (TypeError, ValueError, ArithmeticError):
        return None
    if not value.is_finite():
        return None  # NaN / Infinity would raise on the comparisons
    low, low_inclusive, high = BILLING_DRIFT_THRESHOLD_BOUNDS[key]
    if value > high or value < low or (value == low and not low_inclusive):
        return None
    if key in _INTEGER_THRESHOLDS:
        if value != value.to_integral_value():
            return None
        return int(value)
    return value


def billing_drift_settings(org_settings: dict | None) -> dict:
    """Merge ``settings.enrichment`` overrides over the defaults. A bad value
    falls back to its default; never raises.

    Deliberately MORE lenient than the save (:func:`billing_drift_threshold_problem`):
    a stored value is read as it always was (a count through ``int()``, so
    ``2.7`` reads as ``2``; no upper bound on the count or the percent), so a
    tenant whose value predates the save-side range keeps the warnings it had.
    The range applies to new saves only (decisions §798)."""
    overrides = (org_settings or {}).get("enrichment") or {}
    out = dict(DEFAULT_BILLING_DRIFT_SETTINGS)
    if not isinstance(overrides, dict):
        return out
    coerce = {
        "new_charge_min_prior_invoices": int,
        "charge_match_similarity": lambda v: Decimal(str(v)),
        "fee_increase_tolerance_pct": lambda v: Decimal(str(v)),
    }
    for key, fn in coerce.items():
        if key not in overrides:
            continue
        try:
            value = fn(overrides[key])
        except (TypeError, ValueError, ArithmeticError, OverflowError):
            continue
        if isinstance(value, Decimal) and not value.is_finite():
            continue  # NaN / Infinity would raise on the comparisons below
        if key == "charge_match_similarity" and not (Decimal("0") < value <= Decimal("1")):
            continue
        if key != "charge_match_similarity" and value < 0:
            continue
        out[key] = value
    return out


def billing_drift_threshold_problem(enrichment: dict) -> tuple[str, Decimal, Decimal] | None:
    """The first billing-drift threshold in an incoming ``settings.enrichment``
    block that :func:`billing_drift_settings` would ignore, as ``(key, low,
    high)``; ``None`` when every one present is valid. ``null`` clears an
    override (the default applies) and is valid. Normalises the valid ones in
    place: a count to ``int``, a ratio or percent to a JSON number."""
    for key in BILLING_DRIFT_THRESHOLD_BOUNDS:
        if key not in enrichment or enrichment[key] is None:
            continue
        value = _coerce_threshold(key, enrichment[key])
        if value is None:
            low, _inclusive, high = BILLING_DRIFT_THRESHOLD_BOUNDS[key]
            return key, low, high
        # JSONB has no decimal type; the reader re-reads ``str(v)`` exactly.
        enrichment[key] = value if isinstance(value, int) else float(value)
    return None


async def _lines_and_history(db: AsyncSession, invoice: Invoice) -> tuple[list[dict], list[dict]]:
    """This invoice's lines, and the vendor's history (see
    :func:`billing_drift_warnings`). No history read when there are no lines."""
    draft = [
        dict(r._mapping)
        for r in (
            await db.execute(
                select(
                    InvoiceLineItem.item_code,
                    InvoiceLineItem.description,
                    InvoiceLineItem.unit_price,
                    InvoiceLineItem.total,
                )
                .where(InvoiceLineItem.invoice_id == invoice.id)
                .order_by(
                    InvoiceLineItem.line_number.asc().nulls_last(),
                    InvoiceLineItem.id.asc(),
                )
            )
        ).all()
    ]
    if not draft:
        return [], []

    entity_id = getattr(invoice, "entity_id", None)
    hist_q = (
        select(
            InvoiceLineItem.invoice_id,
            InvoiceLineItem.item_code,
            InvoiceLineItem.description,
            InvoiceLineItem.unit_price,
            InvoiceLineItem.total,
            Invoice.currency,
        )
        .join(Invoice, Invoice.id == InvoiceLineItem.invoice_id)
        .where(
            Invoice.vendor_id == invoice.vendor_id,
            Invoice.id != invoice.id,
            Invoice.status.in_(APPROVED_OR_BEYOND_STATUSES),
            Invoice.entity_id == entity_id if entity_id else Invoice.entity_id.is_(None),
        )
        .order_by(
            Invoice.created_at.desc(),
            Invoice.id.desc(),
            InvoiceLineItem.line_number.asc().nulls_last(),
        )
        .limit(BILLING_DRIFT_HISTORY_LIMIT)
    )
    created_at = getattr(invoice, "created_at", None)
    if created_at is not None:
        hist_q = hist_q.where(Invoice.created_at < created_at)
    history = [dict(r._mapping) for r in (await db.execute(hist_q)).all()]
    return draft, history


async def billing_drift_warnings(
    db: AsyncSession,
    invoice: Invoice,
    org_settings: dict | None,
    *,
    new_charge_enabled: bool,
    fee_increase_enabled: bool,
    judged: set[str] | None = None,
) -> list[dict]:
    """The ``new_charge_line`` / ``fee_increase`` warnings for one invoice.

    Two statements whatever the history: this invoice's lines, then the
    vendor's earlier approved-or-beyond lines in the SAME entity (a vendor's
    charges to one subsidiary are not another's baseline), newest first,
    capped at ``BILLING_DRIFT_HISTORY_LIMIT``. Rejected, unapproved and later
    invoices are never history. Best-effort: a failure logs (PII-free) and
    returns no warnings.

    ``judged`` receives the code of each switched-on rule once the reads have
    succeeded (no lines counts as judged and empty). A switched-off rule, a
    vendor-less invoice or a failed read adds nothing, so an empty answer
    there withdraws no queue row (decisions §856)."""
    if not (new_charge_enabled or fee_increase_enabled) or not invoice.vendor_id:
        return []
    try:
        cfg = billing_drift_settings(org_settings)
        # The reads run in a SAVEPOINT: a failed statement is rolled back to it,
        # so skipping this advisory check never poisons the caller's
        # transaction (the invoice save it is part of).
        async with db.begin_nested():
            draft, history = await _lines_and_history(db, invoice)
        if judged is not None:
            if new_charge_enabled:
                judged.add("new_charge_line")
            if fee_increase_enabled:
                judged.add("fee_increase")
        if not draft:
            return []

        out: list[dict] = []
        if new_charge_enabled:
            for f in detect_new_charge_lines(
                draft,
                history,
                min_prior_invoices=cfg["new_charge_min_prior_invoices"],
                similarity=cfg["charge_match_similarity"],
            ):
                # A new FEE is the case this check exists for; any other new
                # line is context.
                out.append(
                    warning(
                        "new_charge_line",
                        "warning" if f.fee_like else "info",
                        item=f.description,
                    )
                )
        if fee_increase_enabled:
            for f in detect_fee_increases(
                draft,
                history,
                currency=invoice.currency,
                tolerance_pct=cfg["fee_increase_tolerance_pct"],
                similarity=cfg["charge_match_similarity"],
            ):
                out.append(
                    warning(
                        "fee_increase",
                        "warning",
                        item=f.description,
                        deltaPct=f"{f.delta_pct:+.1f}",
                        amount=f.amount,
                        previousAmount=f.previous_amount,
                        currency=invoice.currency,
                    )
                )
        return out
    except Exception as exc:  # noqa: BLE001 — best-effort; never break the save path
        # The class name only: an exception's message can quote row data.
        logger.warning(
            "billing-drift check failed for invoice; skipped (%s)", exc.__class__.__name__
        )
        return []

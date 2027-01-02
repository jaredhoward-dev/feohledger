"""CSV importers for pilot-customer data migration.

Lets a new tenant bring their existing vendor list + open AP without
re-entering everything by hand. Runs entirely in-process against the
tenant DB (no S3, no extraction pipeline, no ERP sync) so it's safe to
use on Day 0 before those integrations are wired up.

Public API:
    - ``import_vendors_csv(db, organization_id, csv_text)``
    - ``import_invoices_csv(db, organization_id, csv_text)``
    - ``import_corporate_card_csv(db, organization_id, csv_text)``

Both return :class:`ImportResult`. Each row is processed independently
— one bad row does not abort the import. Callers are expected to
commit the session themselves after inspecting the result.

**Every row these importers create writes an append-only audit row** —
``vendor.imported_csv`` per vendor, ``invoice.imported_csv`` per invoice — one
per created entity rather than one summary per batch, because a summary cannot
be tied back to the row it describes. The invoice row is keyed on the invoice's
own ``correlation_id``, which is the join key the per-invoice audit views use.

A CSV import bypasses the workflow engine entirely and can land an invoice
directly at ``paid``/``done``, so without this a hand-crafted historical payable
had a completely empty audit trail — precisely the row a SOX auditor most wants
attributed. Skipped and errored rows write nothing: nothing was created.

The audit rows are added to the caller's session and never committed here, so
they land atomically with the rows they describe and a caller that rolls back
discards both.

``import_invoices_csv`` may roll the caller's session back and start again, to
ask an outside service something with no transaction open (decisions §995).
Call it with nothing else pending on that session.
"""

from __future__ import annotations

import csv
import io
import uuid
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from decimal import Decimal, InvalidOperation
from itertools import batched

from sqlalchemy import and_, delete, func, not_, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.invoice import Invoice, InvoiceStatus
from app.models.invoice_status import SETTLED_STATUSES
from app.models.vendor import Vendor
from app.schemas.vendor import is_masked_tax_id
from app.services.audit_dispatch import AuditEvent, dispatch_audit_batch
from app.services.bulk_outside_answers import BatchAnswers
from app.services.gl_chart import load_invoice_chart
from app.services.invoice_warnings import (
    find_normalized_number_match,
    normalize_invoice_number,
    refresh_warnings,
)
from app.services.numeric_bounds import fits_money
from app.services.outside_answers import (
    INVOICE_CHECKS_UNSETTLED,
    OutsideAnswerNeeded,
    OutsideAnswers,
    OutsideQuestions,
)
from app.services.vendor_matching import scope_vendor_candidates
from app.services.vendor_tax_id import resolve_masked_tax_id
from app.services.workflow_engine import create_workflow_instances, definition_to_freeze
from app.utils.currency_code import normalize_iso_currency
from app.utils.dates import parse_ambiguous_date

# CSV imports are always small structured text (vendor lists, invoice batches,
# card-transaction feeds) — well under the general 25 MB file-upload cap in
# ``app/services/storage.py``. A tighter 10 MB limit still comfortably covers
# any realistic export while bounding memory use before ``file.read()``
# buffers the whole upload (the read happens in the API layer, ahead of the
# parsing this module does; see backend/docs/csv-import.md).
MAX_CSV_IMPORT_SIZE = 10 * 1024 * 1024  # 10 MB

# Supported headers. Column order does not matter; unknown columns are ignored
# so customers can hand us the raw export from their existing tool.
_VENDOR_COLUMNS = {
    "name",
    "code",
    "email",
    "phone",
    "address",
    "tax_id",
    "payment_terms",
    "accepts_virtual_cards",
}

_INVOICE_COLUMNS = {
    "invoice_number",
    "vendor_name",
    "vendor_code",
    "amount",
    "currency",
    "invoice_date",
    "due_date",
    "po_number",
    "description",
    "gl_account",
    "cost_center",
    "status",
}

# Statuses a CSV invoice import may land an invoice at *directly* (issue #174).
# Only initial (`new`), rejected (which re-enters the pipeline only through
# resubmission and a fresh approval) and terminal-historical (`done`/`paid`)
# states are safe: they don't drop a fabricated invoice into a live, actionable
# pipeline stage. The mid-pipeline states — `approved` (payable NOW, no second
# approver), `ready_for_review`, `pending`, the ERP-send + payment_scheduled
# states, and `failed` — are blocked because reaching them by-passes the workflow engine,
# so `dispatch_audit`, `check_segregation`, and the approval signature never run.
# Open AP that still needs paying must be imported as `new` and go through the
# normal approval controls. Those controls only bind because every imported row
# carries `uploaded_by_id` (the AP user who ran the import): segregation of
# duties is keyed on that column, so a row that landed without it was exempt
# from the very gate this status allowlist exists to force it through.
_IMPORTABLE_INVOICE_STATUSES = frozenset({"new", "rejected", *(s.value for s in SETTLED_STATUSES)})

# The importable statuses a row can never leave for a live stage again: `done`
# is terminal, and an imported `paid` row has no `Payment` for the void path to
# walk back to `approved`. Their GL codes are HISTORY — the account a payment
# was booked to years ago may be long retired, or never have been created in
# this chart — so they are held only to §194's "never another entity's" rule,
# not to §199's "an active account of the invoice's chart". `new` and
# `rejected` are NOT history: both reach approval (`rejected` via
# `POST /api/invoices/{id}/resubmit`), and an approved code is what the ERP push
# books to, so they take the full rule like any other write.
_HISTORICAL_INVOICE_STATUSES = frozenset(s.value for s in SETTLED_STATUSES)

# ---------------------------------------------------------------------------
# Import provenance
# ---------------------------------------------------------------------------
#
# An imported invoice is a HISTORICAL row copied in from whatever the tenant
# used before us. The workflow engine never ran on it, so it is evidence
# neither for nor against anything this platform did — and metrics that
# describe our own work (the touchless rate in `services/touchless`) have to
# be able to tell it apart from an invoice we actually processed.
#
# Status cannot answer that question: `done`, `paid` and `rejected` are all
# both importable AND reachable natively. So the importer records the fact
# directly, on the existing `Invoice.meta` JSONB bag (no migration).
#
# Shape — one reserved top-level key holding an object:
#
#     meta["imported"] = {"at": "<ISO-8601 UTC>", "source": "csv_import"}
#
# * A nested object, not a flat `imported_at`, so later provenance fields
#   (batch id, importing user) extend it without colonising more top-level
#   keys in a bag shared with `audit_summary` and `archived_at`.
# * PRESENCE of the key is the marker; nothing parses the value. A truncated
#   or hand-edited `at` still reads as "imported" rather than silently
#   flipping the row back to native.
# * `source` names the writer, so a future importer (an ERP backfill, a
#   migration tool) marks rows the same way and is distinguishable.
#
# This importer only ever writes the marker going forward, and nothing
# backfills it from the DATA: a row that predates it carries no key and is read
# as native, because absence means "we do not know", and inferring provenance
# for a historical row is exactly the guessing this exists to avoid.
#
# What a PERSON knows, the data cannot supply — so there is one other writer:
# `scripts/backfill_import_provenance.py`, where an operator ASSERTS the cutover
# date of a migration they ran. It stamps `source="operator_backfill"` with
# `asserted: true`, which is the `source`-names-the-writer rule above doing its
# job: a declared provenance stays distinguishable from a recorded one. It reads
# `_IMPORTABLE_INVOICE_STATUSES` from this module rather than restating it, and
# only ever REFUSES to mark — never marks a row this importer could not have
# created. See `backend/docs/analytics.md` § Imported rows are outside the
# metric.
IMPORT_PROVENANCE_KEY = "imported"
IMPORT_PROVENANCE_SOURCE = "csv_import"


def build_import_provenance(*, now: datetime | None = None) -> dict:
    """The marker stamped on every invoice row a CSV import creates."""
    stamped = now or datetime.now(UTC)
    return {"at": stamped.isoformat(), "source": IMPORT_PROVENANCE_SOURCE}


def imported_invoice_clause():
    """SQL predicate: this invoice PROVABLY came from an import.

    ``meta IS NOT NULL`` guards the ``?`` operator, which yields NULL (not
    false) on a NULL column — so the negation below stays usable.
    """
    return and_(Invoice.meta.isnot(None), Invoice.meta.has_key(IMPORT_PROVENANCE_KEY))


def native_invoice_clause():
    """SQL predicate: no import marker, so treat the row as this platform's own.

    Absence of the marker is NOT proof of native origin — every row imported
    before the marker shipped looks native. That is the deliberate direction
    to be wrong in: it keeps the metric's population stable rather than
    retroactively reclassifying rows on a guess.
    """
    return not_(imported_invoice_clause())


_CORPORATE_CARD_COLUMNS = {
    "external_txn_id",
    "date",
    "posted_date",
    "merchant",
    "amount",
    "currency",
    "card_last_four",
    "card_ref",
}


#: A row whose invoice number normalizes equal to an invoice already in the
#: ledger for the same vendor (`INV-1` vs `INV-001`) — reported, not imported.
#: Params: `invoice_number`, `existing_invoice_id`, `existing_invoice_number`.
CSV_INVOICE_NUMBER_MATCHES_EXISTING = "csv_invoice_number_matches_existing"
#: The same, against an invoice of ANOTHER entity (the vendor is shared): the
#: row is refused but the other entity's invoice is not named (decisions §40).
#: Params: `invoice_number`.
CSV_INVOICE_NUMBER_MATCHES_OTHER_ENTITY = "csv_invoice_number_matches_other_entity"
#: The same, against an earlier row of the same file that was imported.
#: Params: `invoice_number`, `other_row`, `other_invoice_number`.
CSV_INVOICE_NUMBER_MATCHES_ROW = "csv_invoice_number_matches_row"

# Every other row error the vendor and invoice importers report carries a code
# too, so the import modal states it in the reader's language
# (`frontend/src/lib/api/codedRefusals.ts`) and falls back to `message`
# (decisions §372). Params are the cell as written, where the sentence names it.
#: The file is not parseable CSV (reported as row 0). No params.
CSV_MALFORMED = "csv_malformed"
#: A vendor row with a blank `name`. No params.
CSV_VENDOR_NAME_REQUIRED = "csv_vendor_name_required"
#: A vendor row whose `tax_id` cell is a mask (`***<last4>`, as an export
#: shows it). A new vendor has no TIN on file to echo, so it names no TIN; the
#: row is refused rather than imported with the mask as its TIN or with the
#: cell silently dropped (decisions §655). No params — the cell is not echoed.
CSV_TAX_ID_MASKED = "csv_tax_id_masked"
#: An invoice row with a blank `invoice_number`. No params.
CSV_INVOICE_NUMBER_REQUIRED = "csv_invoice_number_required"
#: An invoice row naming neither `vendor_name` nor `vendor_code`. No params.
CSV_VENDOR_REQUIRED = "csv_vendor_required"
#: A `vendor_code` that does not name exactly one supplier in scope: two
#: vendors hold it as their code (one of them usually because an ERP sync wrote
#: its vendor number there), or it is the ERP record id another vendor is
#: linked by, or both. Which supplier the row means is a guess, and a wrong
#: vendor on a payable is a payee error, so the row is refused, never resolved
#: by precedence, by name, or minted as a stub sharing the code (decisions
#: §491). Params: `value`.
CSV_VENDOR_CODE_AMBIGUOUS = "csv_vendor_code_ambiguous"
#: A vendor-import row whose `code` one vendor claims only as the ERP record id
#: it is linked by (`Vendor.erp_vendor_id`), under a different name. The row is
#: not created — a new vendor would share that vendor's ERP identifier — and,
#: unlike a true duplicate (same name, or the code held as `Vendor.code`), it
#: is not skipped quietly: nothing says the row and that vendor are one
#: supplier (decisions §493). Params: `value` (the code), `name` (the row's
#: supplier), `vendor` (the linked vendor's name).
CSV_VENDOR_CODE_IS_ERP_LINK = "csv_vendor_code_is_erp_link"
#: An `amount` that is blank, unparseable, negative or wider than
#: 13 integer digits. Params: `value`.
CSV_AMOUNT_INVALID = "csv_amount_invalid"
#: A blank `currency` cell (or no `currency` column). A missing currency stays
#: missing (decisions §160/§196/§200), so the row is refused, never read as USD.
#: No params.
CSV_CURRENCY_REQUIRED = "csv_currency_required"
#: A `currency` cell that is not a three-letter ISO 4217 code. Params: `value`.
CSV_CURRENCY_INVALID = "csv_currency_invalid"
#: A corporate-card feed `amount` that is blank or not a number (refunds and
#: chargebacks are negative on a real feed, so a negative is NOT refused here,
#: unlike `csv_amount_invalid`). Params: `value`.
CSV_CARD_AMOUNT_INVALID = "csv_card_amount_invalid"
#: A corporate-card feed `date` that is blank or not a date. Params: `value`.
CSV_DATE_INVALID = "csv_date_invalid"
#: A `status` cell that is no invoice status at all. Params: `value`.
CSV_STATUS_INVALID = "csv_status_invalid"
#: A real status an import may not land at (a live pipeline stage, issue
#: #174). Params: `status`.
CSV_STATUS_NOT_IMPORTABLE = "csv_status_not_importable"
#: A `done` / `paid` row (a blank status means `done`) from a caller without a
#: `HISTORICAL_IMPORT_ROLES` role. Params: `status`.
CSV_STATUS_RECORDS_HISTORY = "csv_status_records_history"


@dataclass
class ImportRowError:
    row: int
    message: str
    #: A row refused for a reason the client localizes carries that refusal's
    #: structured body, merged into the serialized error beside ``row``:
    #: ``gl_chart.ChartRefusal.body`` (its own shape), or ``{code, params}`` in
    #: the coded-refusal shape for every other refusal (the ``CSV_*`` codes
    #: above; see :func:`_coded`). ``message`` stays the English fallback.
    structured: dict | None = None

    def to_dict(self) -> dict:
        return {**(self.structured or {}), "row": self.row, "message": self.message}


@dataclass
class ImportResult:
    imported: int = 0
    skipped: int = 0
    errors: list[ImportRowError] = field(default_factory=list)

    def to_dict(self) -> dict:
        return {
            "imported": self.imported,
            "skipped": self.skipped,
            "errors": [e.to_dict() for e in self.errors],
        }


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _coded(row: int, code: str, message: str, **params) -> ImportRowError:
    """A row error in the coded-refusal shape: ``{code, params}`` + the English."""
    return ImportRowError(row=row, message=message, structured={"code": code, "params": params})


def _parse_currency(raw: str | None) -> tuple[str | None, ImportRowError | None]:
    """Normalize a row's ``currency`` cell, or say why the row is refused.

    Returns ``(code, None)`` or ``(None, error)``; the error's ``row`` is 0 and
    the caller sets it. A blank cell is REFUSED, not defaulted: the importer
    cannot know a missing currency, and stamping ``USD`` labels a EUR payable in
    dollars all the way to the approval gates (decisions §160/§196/§200, §372).
    Neither the vendor nor the entity is evidence — a vendor record has no
    billing currency, and ``Entity.currency`` is what the entity *reports* in,
    not what a supplier bills it in. A malformed code is refused rather than
    truncated (``"EURO"`` used to become ``EUR`` and ``"US$"`` ``US$``), with the
    same shape check every other boundary uses (``normalize_iso_currency``).
    """
    value = (raw or "").strip()
    if not value:
        return None, _coded(
            0,
            CSV_CURRENCY_REQUIRED,
            "currency is required (a three-letter ISO 4217 code such as USD or EUR)",
        )
    try:
        return normalize_iso_currency(value), None
    except ValueError:
        return None, _coded(
            0,
            CSV_CURRENCY_INVALID,
            f"currency invalid: {value!r} (use a three-letter ISO 4217 code such as USD or EUR)",
            value=value,
        )


def _in_another_entity(found: uuid.UUID | None, importing: uuid.UUID | None) -> bool:
    """True when an existing invoice provably belongs to a different entity
    than the import. A NULL on either side is unstamped, not "another"."""
    return importing is not None and found is not None and found != importing


def _other_entity_match(row: int, invoice_number: str) -> ImportRowError:
    """The refusal for a number another entity already holds for this vendor
    (exactly or once formatting is ignored): existence only, never that
    entity's invoice id or number (decisions §40)."""
    return _coded(
        row,
        CSV_INVOICE_NUMBER_MATCHES_OTHER_ENTITY,
        (
            f"invoice_number {invoice_number!r} is the same invoice number as an "
            "invoice for this vendor in another entity once formatting is "
            "ignored; not imported"
        ),
        invoice_number=invoice_number,
    )


async def _find_vendor(
    db: AsyncSession,
    organization_id: uuid.UUID,
    entity_id: uuid.UUID | None,
    *criteria,
) -> Vendor | None:
    """The vendor a row of ``entity_id`` resolves to, by ``criteria``, or None.

    Scoped to that entity ∪ unstamped vendors by
    ``vendor_matching.scope_vendor_candidates`` — the rule the invoice matcher
    applies — so a row can never link (or dedup against) another subsidiary's
    supplier record (decisions §372). The entity's own row wins over an
    unstamped one, and ``first()`` over the ordered query means the same
    supplier present once per subsidiary is not a ``MultipleResultsFound``.
    """
    query = scope_vendor_candidates(
        select(Vendor).where(Vendor.organization_id == organization_id, *criteria), entity_id
    )
    return (await db.execute(query.limit(1))).scalars().first()


# How far a merge chain (A merged into B, B later merged into C) is followed
# before it is treated as broken. Real chains are one or two hops; the cap only
# guarantees termination on a corrupted record.
_MERGE_CHAIN_MAX_HOPS = 16


@dataclass
class _CodeClaimant:
    """One supplier a CSV ``code`` names, after merges are followed.

    ``vendor`` is the surviving record. ``by_code`` is True when it, or a
    duplicate merged into it, holds the value as ``Vendor.code`` rather than
    only as ``Vendor.erp_vendor_id``. ``names`` holds the case-folded names of
    the survivor and of every duplicate that claimed the value through it, so
    the vendor importer can tell a same-named duplicate from an unrelated
    supplier (decisions §493). ``unresolved`` marks a merged-away vendor
    whose survivor could not be reached (missing, another org, a cycle, or a
    chain past the cap): it is kept as its own claimant so nothing silently
    lands on it, and the invoice resolver refuses it.
    """

    vendor: Vendor
    by_code: bool
    unresolved: bool = False
    names: set[str] = field(default_factory=set)


async def _merge_survivor(
    db: AsyncSession, organization_id: uuid.UUID, vendor: Vendor
) -> Vendor | None:
    """The vendor ``vendor`` was finally merged into, or None if unreachable.

    Follows ``merged_into_vendor_id`` hop by hop, within the org, with a
    visited set and a hop cap, so a chain or a corrupted cycle terminates.
    """
    seen: set[uuid.UUID] = {vendor.id}
    current = vendor
    for _ in range(_MERGE_CHAIN_MAX_HOPS):
        target_id = current.merged_into_vendor_id
        if target_id is None:
            return current
        if target_id in seen:
            return None
        seen.add(target_id)
        current = (
            await db.execute(
                select(Vendor).where(
                    Vendor.id == target_id, Vendor.organization_id == organization_id
                )
            )
        ).scalar_one_or_none()
        if current is None:
            return None
    return None


async def _vendors_claiming_code(
    db: AsyncSession,
    organization_id: uuid.UUID,
    entity_id: uuid.UUID | None,
    code: str,
) -> list[_CodeClaimant]:
    """The distinct suppliers in scope that a CSV ``code`` could mean.

    A vendor claims ``code`` if it holds it as ``Vendor.code`` (typed by a
    person, written by an import, or the ERP's vendor number the sync writes
    there) or as ``Vendor.erp_vendor_id`` (the ERP's record id it is linked
    by). Both namespaces share one column today, so the importers never pick
    among claimants: one claimant is the answer, two is a refusal (decisions
    §491). Scoped like :func:`_find_vendor`, so another subsidiary's supplier
    is never a claimant.

    A merged-away duplicate (``merged_into_vendor_id`` set) keeps its code but
    is not a claimant in its own right: it stands for its survivor, so A plus
    B-merged-into-A holding the same code is ONE claimant, A — the refusal's
    own advice ("merge them") then actually clears it — and a code only a
    retired duplicate still holds resolves to the vendor it was merged into.
    """
    query = scope_vendor_candidates(
        select(Vendor).where(
            Vendor.organization_id == organization_id,
            or_(Vendor.code == code, Vendor.erp_vendor_id == code),
        ),
        entity_id,
    )
    claimants: dict[uuid.UUID, _CodeClaimant] = {}
    for vendor in (await db.execute(query)).scalars().all():
        by_code = vendor.code == code
        unresolved = False
        survivor: Vendor | None = vendor
        if vendor.merged_into_vendor_id is not None:
            survivor = await _merge_survivor(db, organization_id, vendor)
            if survivor is None:
                survivor, unresolved = vendor, True
        existing = claimants.get(survivor.id)
        if existing is None:
            existing = claimants[survivor.id] = _CodeClaimant(survivor, by_code, unresolved)
            existing.names.add(_folded_name(survivor.name))
        else:
            existing.by_code = existing.by_code or by_code
        existing.names.add(_folded_name(vendor.name))
    return list(claimants.values())


def _folded_name(name: str | None) -> str:
    """A vendor name as the importers compare it: trimmed, case-folded."""
    return (name or "").strip().lower()


def _ambiguous_code(code: str) -> ImportRowError:
    return _coded(
        0,
        CSV_VENDOR_CODE_AMBIGUOUS,
        f"vendor_code {code!r} does not name exactly one vendor by its code: more than "
        "one vendor holds it, or it is the ERP record id a vendor is linked by; give "
        "the supplier a code no other vendor holds, or merge them if they are one supplier",
        value=code,
    )


def _read_rows(csv_text: str) -> list[dict]:
    reader = csv.DictReader(io.StringIO(csv_text))
    return [
        {
            (k or "").strip().lower(): (v.strip() if isinstance(v, str) else v)
            for k, v in row.items()
        }
        for row in reader
    ]


def _parse_bool(raw: str | None) -> bool:
    if not raw:
        return False
    return raw.strip().lower() in {"1", "true", "t", "yes", "y"}


def _parse_decimal(raw: str | None) -> Decimal | None:
    """Parse a money cell, or ``None`` if it is unusable.

    Both call sites write the result into a money column (``Numeric(18, 3)``)
    and turn a ``None`` into an ``ImportRowError``, so the magnitude check
    belongs here: an over-range cell used to parse fine and then raise
    ``NumericValueOutOfRangeError`` at the flush, aborting an import that had
    already written earlier rows. It is now one named bad row among the others.
    Scale is NOT refused — refusing a migration row because the customer's old
    system carried an extra decimal loses more than it protects (see
    ``services/numeric_bounds``). It is rounded at the write instead, half-up
    onto the row's currency grid: the invoice flush by ``models/money_grid``'s
    hook, the card-feed insert by ``money_grid.round_money_values``. The column
    itself no longer rounds a dollar amount to cents (decisions §823).
    """
    if raw is None or raw == "":
        return None
    cleaned = raw.replace(",", "").replace("$", "").strip()
    try:
        value = Decimal(cleaned)
    except (InvalidOperation, ValueError):
        return None
    return value if fits_money(value) else None


def _parse_date(raw: str | None, *, day_first: bool = False) -> date | None:
    """Parse a CSV date cell. ISO and ``YYYY/MM/DD`` are unambiguous and tried
    first; the remaining ``M/D/Y`` vs ``D/M/Y`` case is genuinely ambiguous and
    is resolved by the caller-supplied ``day_first`` (the org's own configured
    locale signal — see ``app.utils.dates.resolve_day_first_preference``)
    via the shared ``parse_ambiguous_date`` helper, never a hardcoded order."""
    if not raw:
        return None
    raw = raw.strip()
    for fmt in ("%Y-%m-%d", "%Y/%m/%d"):
        try:
            return datetime.strptime(raw, fmt).date()
        except ValueError:
            continue
    return parse_ambiguous_date(raw, day_first=day_first)


# ---------------------------------------------------------------------------
# Vendor import
# ---------------------------------------------------------------------------


async def import_vendors_csv(
    db: AsyncSession,
    organization_id: uuid.UUID,
    csv_text: str,
    entity_id: uuid.UUID | None = None,
    actor_id: uuid.UUID | None = None,
) -> ImportResult:
    """Upsert vendors from CSV. Dedup priority: code > case-insensitive name.
    ``code`` dedups against a vendor's code or its ERP record id, and a code
    two vendors claim refuses the row (``csv_vendor_code_ambiguous``,
    decisions §491). A code one vendor claims only as its ERP record id, under
    another name, is reported (``csv_vendor_code_is_erp_link``) rather than
    skipped quietly as a duplicate (decisions §493).

    ``entity_id`` (multi-entity Phase 2) is the entity new vendors land under —
    the selected entity or the tenant default, resolved at the endpoint. Dedup
    is scoped the same way (that entity ∪ unstamped vendors, :func:`_find_vendor`),
    so a supplier another subsidiary already holds is created here, not skipped.

    ``actor_id`` is the AP user who ran the import; it lands on the
    ``vendor.imported_csv`` audit row written for each vendor created."""
    result = ImportResult()
    created: list[Vendor] = []
    try:
        rows = _read_rows(csv_text)
    except csv.Error as exc:
        result.errors.append(_coded(0, CSV_MALFORMED, f"Malformed CSV: {exc}"))
        return result

    for i, row in enumerate(rows, start=2):  # +1 for header, +1 for 1-indexing
        name = (row.get("name") or "").strip()
        if not name:
            result.errors.append(_coded(i, CSV_VENDOR_NAME_REQUIRED, "name is required"))
            result.skipped += 1
            continue

        tax_id = (row.get("tax_id") or "").strip() or None
        if is_masked_tax_id(tax_id):
            result.errors.append(
                _coded(
                    i,
                    CSV_TAX_ID_MASKED,
                    "tax_id is masked; put the full TIN in the file or leave the cell blank",
                )
            )
            result.skipped += 1
            continue

        code = (row.get("code") or "").strip() or None
        # Dedup within the entity the vendors land under (∪ unstamped rows) —
        # another subsidiary's record of the same supplier is not this one's.
        existing: Vendor | None = None
        if code:
            # Our code, the ERP's number (the sync writes it into ``code``) and
            # the ERP's record id all dedup. A code two vendors claim is refused
            # rather than deduped against one of them (decisions §491).
            claimants = await _vendors_claiming_code(db, organization_id, entity_id, code)
            if len(claimants) > 1:
                error = _ambiguous_code(code)
                error.row = i
                result.errors.append(error)
                result.skipped += 1
                continue
            if claimants:
                claimant = claimants[0]
                # The code is only the ERP record id an unrelated-named vendor
                # is linked by: the row is not created (it would share that
                # link), but it is not a duplicate either, so it says so
                # rather than counting as a quiet skip (decisions §493).
                if not claimant.by_code and _folded_name(name) not in claimant.names:
                    result.errors.append(
                        _coded(
                            i,
                            CSV_VENDOR_CODE_IS_ERP_LINK,
                            f"vendor {name!r} was not created: code {code!r} is the ERP "
                            f"record id vendor {claimant.vendor.name!r} is linked by; give "
                            "the supplier a different code",
                            value=code,
                            name=name,
                            vendor=claimant.vendor.name,
                        )
                    )
                    result.skipped += 1
                    continue
                existing = claimant.vendor
        if existing is None:
            existing = await _find_vendor(
                db, organization_id, entity_id, func.lower(Vendor.name) == name.lower()
            )

        if existing is not None:
            result.skipped += 1
            continue

        vendor = Vendor(
            organization_id=organization_id,
            entity_id=entity_id,
            name=name,
            code=code,
            email=(row.get("email") or None) or None,
            phone=(row.get("phone") or None) or None,
            address=(row.get("address") or None) or None,
            # Through the shared rule; the mask was refused above, so this is
            # the identity on a plain TIN (no TIN on file to echo).
            tax_id=resolve_masked_tax_id(None, tax_id)[1],
            payment_terms=(row.get("payment_terms") or None) or None,
            accepts_virtual_cards=_parse_bool(row.get("accepts_virtual_cards")),
            status="unverified",
            source="manual",
            onboarded_by_user_id=actor_id,
        )
        db.add(vendor)
        created.append(vendor)
        result.imported += 1

    # Flush BEFORE auditing: `Vendor.id` is a column default, evaluated by
    # SQLAlchemy at INSERT time — not at construction — so a row audited before
    # the flush lands with a NULL `entity_id`, pointing at nothing. One flush
    # for the batch rather than one per row keeps the round trips where they
    # were.
    await db.flush()
    # One call for the file, as for an invoice file's rows: in `lambda` audit
    # mode one lookup of the tenant's database and a queue send per ten
    # vendors, not one of each per vendor (decisions §966, §967).
    await dispatch_audit_batch(
        db,
        organization_id=organization_id,
        events=[_vendor_imported_event(vendor, actor_id=actor_id) for vendor in created],
    )
    return result


def _vendor_imported_event(vendor: Vendor, *, actor_id: uuid.UUID | None) -> AuditEvent:
    """The append-only record that this payee row was created by a CSV import.
    Built once the vendor is flushed: ``Vendor.id`` is filled by the INSERT.

    PII-free: name and code — the same two fields ``api/vendors.py``'s
    ``vendor.created`` row records — and nothing else. The CSV may carry
    ``tax_id``, ``email``, ``phone`` and ``address``; none of them reach the
    trail.
    """
    return AuditEvent(
        correlation_id=uuid.uuid4(),
        actor_id=actor_id,
        action="vendor.imported_csv",
        entity_type="vendor",
        entity_id=vendor.id,
        details={
            "name": vendor.name,
            "code": vendor.code,
            "source": IMPORT_PROVENANCE_SOURCE,
        },
    )


# ---------------------------------------------------------------------------
# Invoice import
# ---------------------------------------------------------------------------


async def import_invoices_csv(
    db: AsyncSession,
    organization_id: uuid.UUID,
    csv_text: str,
    entity_id: uuid.UUID | None = None,
    day_first: bool = False,
    actor_id: uuid.UUID | None = None,
    org_settings: dict | None = None,
    allow_historical: bool = True,
) -> ImportResult:
    """Import historical invoices. Vendor resolution: code > name. Missing vendors
    get an auto-created stub with status='unverified' so the row still lands.

    ``entity_id`` (multi-entity Phase 2) is the entity imported invoices and any
    auto-created vendor stubs land under — the selected entity or the tenant
    default, resolved at the endpoint. Vendor resolution is scoped to it too
    (that entity ∪ unstamped vendors, :func:`_find_vendor`): a row never links
    another subsidiary's supplier record, because ``Invoice.vendor_id`` is what
    the credit-memo guard and the vendor's spend rollup key on.

    Every row must carry a ``currency``: a blank cell is a per-row
    ``csv_currency_required`` error, never ``USD`` (:func:`_parse_currency`).

    ``day_first`` resolves ambiguous ``invoice_date`` / ``due_date`` cells
    (see ``app.utils.dates.resolve_day_first_preference``).

    ``actor_id`` is the AP user who ran the import. It lands on the
    ``invoice.imported_csv`` audit row written for each invoice created, on the
    ``vendor.imported_csv`` row for each vendor stub auto-created along the way,
    and — because an invoice imported at ``new`` still has to be approved — on
    ``Invoice.uploaded_by_id``, which is what segregation of duties is keyed on
    (``services/approval_chain.violates_segregation``).

    Every row imported at a LIVE status (``new`` / ``rejected`` — the two that
    reach approval) gets ``invoice_warnings.refresh_warnings`` before the
    import returns, exactly as manual create and upload-without-extraction do,
    so a duplicate or fraud flag is on the row — and its exception in the queue
    — from the moment it lands, not from whenever someone next edits it.
    ``org_settings`` drives the configurable fraud rules, as it does there.
    Historical ``done`` / ``paid`` rows are not refreshed: they never reach a
    payment run, and flagging years of settled history would bury the queue in
    exceptions nobody can act on. They still count as the *other* side of a
    duplicate check, so a live row that repeats a paid one is flagged.

    ``allow_historical=False`` refuses every row at a ``_HISTORICAL_INVOICE_STATUSES``
    status — the endpoint passes it for a caller without an admin / AP manager
    role (`invoice_entry.HISTORICAL_IMPORT_ROLES`), who may import open AP for
    approval but not rows asserting a payment that already happened. A blank
    ``status`` cell still defaults to ``done``, so such a row is refused too
    rather than silently re-read as ``new``.

    A live row's checks can need an exchange rate or the anomaly model's answer.
    Neither is asked while the file's transaction is open (decisions §995): the
    attempt that finds one missing is rolled back, the questions are asked with
    nothing open, and the whole file is read against the database again. A row
    still without its answer when the time is up is left out and reported as
    ``invoice_checks_unsettled``; the rest of the file imports."""
    try:
        rows = _read_rows(csv_text)
    except csv.Error as exc:
        return ImportResult(errors=[_coded(0, CSV_MALFORMED, f"Malformed CSV: {exc}")])

    run = _ImportRun(BatchAnswers(org_settings))
    while True:
        try:
            return await _import_invoice_rows(
                db,
                organization_id,
                rows,
                run=run,
                entity_id=entity_id,
                day_first=day_first,
                actor_id=actor_id,
                org_settings=org_settings,
                allow_historical=allow_historical,
            )
        except _FileAnswersNeeded as needed:
            await db.rollback()
            questions = needed.questions
        await run.answers.ask(questions)


class _FileAnswersNeeded(Exception):
    """Rows of the file need an outside answer nobody has asked for yet.
    Raised before anything is audited; ``questions`` is keyed by invoice id."""

    def __init__(self, questions: dict[uuid.UUID, OutsideQuestions]):
        super().__init__()
        self.questions = questions


@dataclass
class _ImportRun:
    """What one import keeps across its attempts at the file.

    The ids are per file row, so an answer given about a row still finds it on
    the next attempt. A minted vendor's id is part of what the anomaly model is
    asked about, so a new one each time would never settle."""

    answers: BatchAnswers
    # One stamp for the whole batch — every row in a single import shares the
    # instant the import ran, which is the fact being recorded.
    provenance: dict = field(default_factory=build_import_provenance)
    _ids: dict[tuple[str, int], uuid.UUID] = field(default_factory=dict)

    def id_for(self, kind: str, row: int) -> uuid.UUID:
        return self._ids.setdefault((kind, row), uuid.uuid4())


def _is_history(invoice: Invoice) -> bool:
    return getattr(invoice.status, "value", invoice.status) in _HISTORICAL_INVOICE_STATUSES


async def _import_invoice_rows(
    db: AsyncSession,
    organization_id: uuid.UUID,
    rows: list[dict],
    *,
    run: _ImportRun,
    entity_id: uuid.UUID | None,
    day_first: bool,
    actor_id: uuid.UUID | None,
    org_settings: dict | None,
    allow_historical: bool,
) -> ImportResult:
    """One attempt at the file, start to finish. Raises
    :class:`_FileAnswersNeeded` while a row's checks need something asked and
    there is time to ask it."""
    result = ImportResult()
    created: list[Invoice] = []
    # The file row each created invoice came from.
    file_rows: dict[uuid.UUID, int] = {}
    # `(vendor_id, normalized number)` → (row, number as written) for every row
    # this batch has imported, so two rows of ONE file that normalize equal are
    # caught against each other and the second names the first by row.
    batch_numbers: dict[tuple[uuid.UUID, str], tuple[int, str]] = {}
    # What the chart of the entity every row lands under says about each GL code
    # in the file, read once for the batch (`services/gl_chart`). A code that
    # exists only in ANOTHER entity's chart would resolve against the wrong one
    # on every imported row, so it is refused on every row; a retired or unknown
    # code is refused unless the row is history (`_HISTORICAL_INVOICE_STATUSES`).
    gl_chart = await load_invoice_chart(
        db,
        organization_id,
        entity_id,
        [(row.get("gl_account") or "").strip() for row in rows],
    )

    # The `vendor.imported_csv` event of each stub a row mints, in the file's
    # order, sent with the invoice rows below.
    minted_vendors: list[AuditEvent] = []
    for i, row in enumerate(rows, start=2):
        invoice_number = (row.get("invoice_number") or "").strip()
        vendor_name = (row.get("vendor_name") or "").strip()
        vendor_code = (row.get("vendor_code") or "").strip() or None
        amount = _parse_decimal(row.get("amount"))

        if not invoice_number:
            result.errors.append(
                _coded(i, CSV_INVOICE_NUMBER_REQUIRED, "invoice_number is required")
            )
            result.skipped += 1
            continue
        if not vendor_name and not vendor_code:
            result.errors.append(
                _coded(i, CSV_VENDOR_REQUIRED, "vendor_name or vendor_code is required")
            )
            result.skipped += 1
            continue
        if amount is None or amount < 0:
            raw_amount = row.get("amount") or ""
            result.errors.append(
                _coded(i, CSV_AMOUNT_INVALID, f"amount invalid: {raw_amount!r}", value=raw_amount)
            )
            result.skipped += 1
            continue
        currency, currency_error = _parse_currency(row.get("currency"))
        if currency_error is not None:
            currency_error.row = i
            result.errors.append(currency_error)
            result.skipped += 1
            continue

        # Every row-level refusal runs BEFORE vendor resolution, which can
        # create a vendor stub — a row that will not import must leave nothing
        # behind. The status is read first because the GL rule depends on it.
        status_raw = (row.get("status") or "done").strip().lower()
        try:
            status_val = InvoiceStatus(status_raw)
        except ValueError:
            result.errors.append(
                _coded(i, CSV_STATUS_INVALID, f"status invalid: {status_raw!r}", value=status_raw)
            )
            result.skipped += 1
            continue
        # A CSV import bypasses the workflow engine (no audit / segregation /
        # approval signature), so it may only land at a safe initial/terminal
        # status — never a live pipeline stage like `approved` (issue #174).
        if status_raw not in _IMPORTABLE_INVOICE_STATUSES:
            result.errors.append(
                _coded(
                    i,
                    CSV_STATUS_NOT_IMPORTABLE,
                    (
                        f"status not importable: {status_raw!r}; "
                        f"allowed: {', '.join(sorted(_IMPORTABLE_INVOICE_STATUSES))} "
                        "(import open AP as 'new' so it goes through approval)"
                    ),
                    status=status_raw,
                )
            )
            result.skipped += 1
            continue
        if not allow_historical and status_raw in _HISTORICAL_INVOICE_STATUSES:
            result.errors.append(
                _coded(
                    i,
                    CSV_STATUS_RECORDS_HISTORY,
                    (
                        f"status {status_raw!r} records history and needs an AP manager "
                        "or admin to import; import open AP as 'new' (a blank status "
                        "means 'done')"
                    ),
                    status=status_raw,
                )
            )
            result.skipped += 1
            continue

        gl_code = (row.get("gl_account") or "").strip() or None
        gl_refusal = gl_chart.judge(
            [gl_code], require_active=status_raw not in _HISTORICAL_INVOICE_STATUSES
        )
        if gl_refusal:
            body = gl_refusal.body()
            result.errors.append(ImportRowError(row=i, message=body["message"], structured=body))
            result.skipped += 1
            continue

        vendor, vendor_refusal = await _resolve_or_create_vendor(
            db,
            organization_id=organization_id,
            vendor_name=vendor_name,
            vendor_code=vendor_code,
            entity_id=entity_id,
            actor_id=actor_id,
            minted=minted_vendors,
            new_id=run.id_for("vendor", i),
        )
        if vendor_refusal is not None:
            vendor_refusal.row = i
            result.errors.append(vendor_refusal)
            result.skipped += 1
            continue

        # Dedup on (vendor_id, invoice_number) — the natural AP uniqueness key.
        # An unstamped vendor is shared by every entity, so several entities
        # may already hold this number for it: `limit(1)` over an order that
        # puts this entity's own (or an unstamped) invoice first, never
        # `scalar_one_or_none()`, which 500'd the whole file. A repeat in this
        # entity is the silent skip it always was. A repeat that exists ONLY
        # in another entity is refused like the near match below — existence
        # only (decisions §40) — rather than dropped with no reason (§372).
        exact_query = select(Invoice).where(
            Invoice.organization_id == organization_id,
            Invoice.vendor_id == vendor.id,
            Invoice.invoice_number == invoice_number,
        )
        if entity_id is not None:
            exact_query = exact_query.order_by(
                or_(Invoice.entity_id.is_(None), Invoice.entity_id == entity_id).desc()
            )
        exact = (await db.execute(exact_query.limit(1))).scalars().first()
        if exact is not None and _in_another_entity(exact.entity_id, entity_id):
            result.errors.append(_other_entity_match(i, invoice_number))
            result.skipped += 1
            continue
        if exact is not None:
            result.skipped += 1
            continue

        # A NEAR duplicate — the same number once formatting is ignored
        # (`INV-1` vs `INV-001`, `invoice_warnings.normalize_invoice_number`,
        # decisions §77) — is neither skipped nor imported: it is reported as a
        # row error naming the invoice it collides with. Skipping it silently
        # would drop a row that may be a genuinely different invoice; importing
        # it would land a payable the duplicate gate then flags as a
        # payment-blocking `duplicate`. Same scope as the exact skip above.
        normalized = normalize_invoice_number(invoice_number)
        earlier = batch_numbers.get((vendor.id, normalized)) if normalized else None
        if earlier is not None:
            earlier_row, earlier_number = earlier
            result.errors.append(
                ImportRowError(
                    row=i,
                    message=(
                        f"invoice_number {invoice_number!r} is the same invoice number as "
                        f"{earlier_number!r} on row {earlier_row} for this vendor once "
                        "formatting is ignored; not imported"
                    ),
                    structured={
                        "code": CSV_INVOICE_NUMBER_MATCHES_ROW,
                        "params": {
                            "invoice_number": invoice_number,
                            "other_row": earlier_row,
                            "other_invoice_number": earlier_number,
                        },
                    },
                )
            )
            result.skipped += 1
            continue
        match = await find_normalized_number_match(
            db,
            invoice_number,
            and_(Invoice.organization_id == organization_id, Invoice.vendor_id == vendor.id),
        )
        if match is not None and _in_another_entity(match.entity_id, entity_id):
            # The vendor is shared with another entity, which already holds
            # this payable. Refused all the same, but stated as existence only:
            # the importer works in its own entity and is not shown another
            # entity's invoice id or number (decisions §40). A NULL entity on
            # either side is unstamped, not "another entity".
            result.errors.append(_other_entity_match(i, invoice_number))
            result.skipped += 1
            continue
        if match is not None:
            existing_id, existing_number = match.id, match.invoice_number
            result.errors.append(
                ImportRowError(
                    row=i,
                    message=(
                        f"invoice_number {invoice_number!r} is the same invoice number as "
                        f"existing invoice {existing_number!r} for this vendor once "
                        "formatting is ignored; not imported"
                    ),
                    structured={
                        "code": CSV_INVOICE_NUMBER_MATCHES_EXISTING,
                        "params": {
                            "invoice_number": invoice_number,
                            "existing_invoice_id": str(existing_id),
                            "existing_invoice_number": existing_number,
                        },
                    },
                )
            )
            result.skipped += 1
            continue

        invoice = Invoice(
            id=run.id_for("invoice", i),
            organization_id=organization_id,
            entity_id=entity_id,
            # Same authorship tracking the manual-create and upload paths get
            # (`api/invoices.py`, `api/workflow.py`) — an import is not exempt
            # from segregation of duties. Without it,
            # `approval_chain.violates_segregation` reads the row as a
            # NULL-uploader "no employee creator" invoice and the importer can
            # approve the payable they just imported at `new`.
            uploaded_by_id=actor_id,
            invoice_number=invoice_number,
            vendor_name=vendor.name,
            # The file's own name, unless it found the vendor some other way.
            vendor_name_origin=(
                "given" if (row.get("vendor_name") or "").strip() == vendor.name else "record"
            ),
            vendor_id=vendor.id,
            amount=amount,
            currency=currency,
            invoice_date=_parse_date(row.get("invoice_date"), day_first=day_first),
            due_date=_parse_date(row.get("due_date"), day_first=day_first),
            po_number=(row.get("po_number") or None) or None,
            description=(row.get("description") or None) or None,
            gl_account=gl_code,
            cost_center=(row.get("cost_center") or None) or None,
            status=status_val,
            # Provenance: this row was migrated in, not processed here. Stamped
            # on every invoice the importer creates, on every path, so metrics
            # about our own automation can exclude it instead of inferring
            # origin from status (which cannot distinguish the two).
            meta={IMPORT_PROVENANCE_KEY: run.provenance},
        )
        db.add(invoice)
        created.append(invoice)
        file_rows[invoice.id] = i
        if normalized:
            batch_numbers[(vendor.id, normalized)] = (i, invoice_number)
        result.imported += 1

    # Flush first — `Invoice.correlation_id` is a column default, populated by
    # the INSERT rather than by construction, so an audit row written before
    # this would carry a NULL correlation id: unreachable from the invoice it
    # describes. It also puts every row of the file in the vendor history the
    # answers below are about.
    await db.flush()

    # Before anything is audited: the audit writer can send a row elsewhere at
    # once, where no rollback reaches it.
    settled: dict[uuid.UUID, OutsideAnswers] = {}
    unanswered: dict[uuid.UUID, OutsideQuestions] = {}
    for invoice in created:
        if _is_history(invoice):
            continue
        try:
            settled[invoice.id] = await run.answers.settle(db, invoice)
        except OutsideAnswerNeeded as needed:
            unanswered[invoice.id] = needed.questions
    if unanswered:
        if run.answers.can_ask:
            raise _FileAnswersNeeded(unanswered)
        created, minted_vendors = await _leave_out(
            db, result, created, minted_vendors, {i: file_rows[i] for i in unanswered}
        )

    # One call for the file: in `lambda` audit mode that is one lookup of the
    # tenant's database and a queue send per ten rows, not one of each per row
    # (decisions §966). The stubs' rows go first, as they did when each was
    # sent while its row was read (§967); a stub is audited even when its
    # invoice row was then refused, since the vendor stays created.
    await dispatch_audit_batch(
        db,
        organization_id=organization_id,
        events=[
            *minted_vendors,
            *(
                AuditEvent(
                    # `correlation_id`, not a fresh uuid: `GET /api/audit/invoice/{id}`
                    # and `GET /api/invoices/{id}/audit-log` both resolve an invoice's
                    # trail by joining on `Invoice.correlation_id`, so a row keyed any
                    # other way is invisible on the very invoice it describes.
                    correlation_id=invoice.correlation_id,
                    actor_id=actor_id,
                    action="invoice.imported_csv",
                    entity_type="invoice",
                    entity_id=invoice.id,
                    # `status` is recorded because it is the whole risk of this
                    # path — an import can land a row directly at `paid`/`done`, a
                    # state the workflow engine would have required an approval
                    # (and an approval signature) to reach.
                    details={
                        "invoice_number": invoice.invoice_number,
                        "status": getattr(invoice.status, "value", invoice.status),
                        "vendor_id": str(invoice.vendor_id),
                        "source": IMPORT_PROVENANCE_SOURCE,
                    },
                )
                for invoice in created
            ),
        ],
    )
    # After the flush, so every row of the batch is visible to every other
    # row's duplicate check, and inside the caller's transaction like the other
    # create paths: the warnings and their exceptions commit with the invoices.
    for invoice in created:
        if not _is_history(invoice):
            await refresh_warnings(
                db, invoice, org_settings=org_settings, ahead=settled[invoice.id]
            )
    # Every invoice carries its workflow, as on the other create paths
    # (decisions §891). Last, and all the rows together: the definition stays
    # share-locked until the import commits, which holds up an edit to that
    # workflow, and a running experiment's row is locked for as long, which
    # holds up every other invoice created under it. Under those locks the
    # file costs one read and one write of the experiment and one flush of the
    # instances, whatever its length (decisions §943).
    if created:
        # History: it went through nobody's steps here, and has none left.
        history = [invoice for invoice in created if _is_history(invoice)]
        definition = await definition_to_freeze(db, organization_id, entity_id)
        await create_workflow_instances(db, created, definition=definition, settled=history)
    return result


async def _leave_out(
    db: AsyncSession,
    result: ImportResult,
    created: list[Invoice],
    minted: list[AuditEvent],
    unsettled: dict[uuid.UUID, int],
) -> tuple[list[Invoice], list[AuditEvent]]:
    """Take the rows whose checks got no answer (``unsettled``, invoice id →
    file row) back out of the attempt that is about to be saved, and report them.

    Done after the file was read, not by skipping them on a further attempt: a
    later row repeating a left-out one's number was refused against it, and must
    not land in its place. Such a row is always live, so it is in no other row's
    approved history and the other answers stand. A vendor stub only left-out
    rows name goes with them, like any row that does not import.

    Returns the invoices and the vendor audit events that remain."""
    kept = [invoice for invoice in created if invoice.id not in unsettled]
    still_named = {invoice.vendor_id for invoice in kept}
    orphaned = {invoice.vendor_id for invoice in created if invoice.id in unsettled} - still_named
    dropped_stubs = {event.entity_id for event in minted if event.entity_id in orphaned}
    for model, ids in ((Invoice, list(unsettled)), (Vendor, dropped_stubs)):
        # In parts: one statement takes a bounded number of parameters, and a
        # file has no row limit.
        for some in batched(ids, 1000):
            await db.execute(delete(model).where(model.id.in_(some)))

    result.imported -= len(unsettled)
    result.skipped += len(unsettled)
    result.errors.extend(
        _coded(
            row,
            INVOICE_CHECKS_UNSETTLED,
            "this invoice's checks could not be completed: the data they depend on kept "
            "changing, or an outside service took too long. It was not imported; import the "
            "file again to retry it, rows already imported are skipped",
        )
        for row in unsettled.values()
    )
    result.errors.sort(key=lambda error: error.row)
    return kept, [event for event in minted if event.entity_id not in dropped_stubs]


async def _resolve_or_create_vendor(
    db: AsyncSession,
    *,
    organization_id: uuid.UUID,
    vendor_name: str,
    vendor_code: str | None,
    entity_id: uuid.UUID | None = None,
    actor_id: uuid.UUID | None = None,
    minted: list[AuditEvent],
    new_id: uuid.UUID,
) -> tuple[Vendor | None, ImportRowError | None]:
    """The payee an invoice row names: by ``vendor_code``, else by name, else
    a new ``unverified`` stub. Returns ``(vendor, None)`` or ``(None, error)``;
    the error's ``row`` is 0 and the caller sets it.

    A stub's ``vendor.imported_csv`` audit event is appended to ``minted``,
    which the caller must hand to ``dispatch_audit_batch`` before it returns.
    The stub takes ``new_id``, the same one on every attempt at the file.

    ``vendor_code`` resolves only when exactly one vendor in scope claims it
    (:func:`_vendors_claiming_code`) and claims it as its code. Two claimants —
    a person's code equal to the number an ERP sync wrote onto another vendor,
    or to another vendor's ERP record id — are refused, never settled by the
    entity precedence the name lookup uses; and a code that is only some
    vendor's ERP record id is refused too, rather than resolved by name or
    minted as a stub that would then share it (decisions §491). A code held by
    a merged-away duplicate resolves to its survivor; one whose survivor cannot
    be reached is refused rather than landing on the retired record.

    A code no vendor claims falls through to the name lookup, which may land
    the row on a same-named vendor holding a DIFFERENT code. That is accepted
    on purpose for now (decisions §491, consequences).
    """
    if vendor_code:
        claimants = await _vendors_claiming_code(db, organization_id, entity_id, vendor_code)
        if len(claimants) > 1 or (
            claimants and (not claimants[0].by_code or claimants[0].unresolved)
        ):
            return None, _ambiguous_code(vendor_code)
        if claimants:
            return claimants[0].vendor, None

    if vendor_name:
        vendor = await _find_vendor(
            db, organization_id, entity_id, func.lower(Vendor.name) == vendor_name.lower()
        )
        if vendor is not None:
            return vendor, None

    vendor = Vendor(
        id=new_id,
        organization_id=organization_id,
        entity_id=entity_id,
        name=vendor_name or (vendor_code or "Unknown Vendor"),
        code=vendor_code,
        status="unverified",
        source="manual",
        onboarded_by_user_id=actor_id,
    )
    db.add(vendor)
    await db.flush()
    # An invoice import that names an unknown supplier MINTS a payee row. It is
    # a vendor create like any other and audits like one — otherwise the only
    # trace of a new payee entering the tenant is the invoice that referenced it.
    # The caller sends the file's rows together (decisions §967).
    minted.append(_vendor_imported_event(vendor, actor_id=actor_id))
    return vendor, None


# ---------------------------------------------------------------------------
# Corporate-card transaction import (Expense Management WF4)
# ---------------------------------------------------------------------------


async def import_corporate_card_csv(
    db: AsyncSession,
    organization_id: uuid.UUID,
    csv_text: str,
    entity_id: uuid.UUID | None = None,
    import_batch: str | None = None,
    day_first: bool = False,
) -> ImportResult:
    """Import a corporate-card transaction feed from CSV into
    ``CorporateCardTransaction`` rows.

    Columns: ``external_txn_id``, ``date``, ``posted_date``, ``merchant``,
    ``amount``, ``currency``, ``card_last_four``, ``card_ref``. Column order
    does not matter; unknown columns are ignored. ``currency`` is required per
    row: a blank or malformed cell refuses that row (``csv_currency_required`` /
    ``csv_currency_invalid``, :func:`_parse_currency`), never USD. Every row
    error carries ``{code, params}`` beside the English ``message``.

    Idempotency: a row whose ``external_txn_id`` already exists for the org is
    skipped (counted in ``skipped``). The partial-unique index
    ``uq_corporate_card_txn_external`` backs this; the in-Python precheck (plus a
    per-file ``seen`` set, since the batch flushes once at the end) avoids the
    IntegrityError on the common path. ``import_batch`` stamps every imported row
    so a single upload can be reviewed / rolled back as a unit.

    PII: only ``card_last_four`` is stored (truncated to 4) — never a full PAN.
    The ``raw`` JSONB is filtered to the ``_CORPORATE_CARD_COLUMNS`` allowlist
    (with ``card_last_four`` masked) so an unrecognized PAN/account column in a
    real bank export is dropped rather than persisted.
    Callers commit the session themselves after inspecting the result."""
    from app.models.expense import CorporateCardTransaction, ReconciliationStatus
    from app.services.expense_card_reconciliation import insert_card_txn_once

    result = ImportResult()
    try:
        rows = _read_rows(csv_text)
    except csv.Error as exc:
        result.errors.append(_coded(0, CSV_MALFORMED, f"Malformed CSV: {exc}"))
        return result

    seen: set[str] = set()
    for i, row in enumerate(rows, start=2):  # +1 header, +1 for 1-indexing
        external_txn_id = (row.get("external_txn_id") or "").strip() or None
        amount = _parse_decimal(row.get("amount"))
        txn_date = _parse_date(row.get("date"), day_first=day_first)

        # Negatives are DELIBERATELY allowed here, unlike the invoice importer:
        # a card refund / merchant credit / chargeback is a real negative line
        # on the feed, and `CorporateCardTransactionBase.amount` documents the
        # same call (no `ge=0`). `import-csv` is the only route that creates
        # feed rows, so rejecting them made the documented allowance
        # unreachable and every refund line in a bank export was refused — the
        # feed then no longer reconciles to the statement. Only an unparseable
        # amount is an error. A negative row never suggests a match (expenses
        # are non-negative) and is closed out via `/ignore`.
        if amount is None:
            raw_amount = row.get("amount") or ""
            result.errors.append(
                _coded(
                    i,
                    CSV_CARD_AMOUNT_INVALID,
                    f"amount invalid: {raw_amount!r}",
                    value=raw_amount,
                )
            )
            result.skipped += 1
            continue
        if txn_date is None:
            raw_date = row.get("date") or ""
            result.errors.append(
                _coded(i, CSV_DATE_INVALID, f"date invalid: {raw_date!r}", value=raw_date)
            )
            result.skipped += 1
            continue
        # A blank currency is refused, never read as USD, and a malformed one is
        # refused rather than truncated: a GBP statement with no currency column
        # would otherwise reconcile as dollars against USD expenses (the
        # candidate query compares currencies exactly). The same helper and codes
        # the invoice importer uses (decisions §372, §377).
        currency, currency_error = _parse_currency(row.get("currency"))
        if currency_error is not None:
            currency_error.row = i
            result.errors.append(currency_error)
            result.skipped += 1
            continue

        # Dedupe (idempotency guard) — in-file first, then against the DB.
        if external_txn_id is not None:
            if external_txn_id in seen:
                result.skipped += 1
                continue
            existing = (
                await db.execute(
                    select(CorporateCardTransaction).where(
                        CorporateCardTransaction.organization_id == organization_id,
                        CorporateCardTransaction.external_txn_id == external_txn_id,
                    )
                )
            ).scalar_one_or_none()
            if existing is not None:
                result.skipped += 1
                continue
            seen.add(external_txn_id)

        # The LAST four digits, whatever shape the feed wrote them in (`1234`,
        # a full PAN, `**** 1234`). Slicing the cell's first four characters
        # kept a PAN's BIN — the issuer prefix every card from that bank shares
        # — or a mask's `****`, and showed it as the card's last four.
        last_four = "".join(ch for ch in (row.get("card_last_four") or "") if ch in "0123456789")[
            -4:
        ]
        last_four = last_four or None
        # Persist ONLY the known columns into `raw` — a real bank/card export can
        # carry a full PAN / account-number column, and the whole unfiltered row
        # would otherwise sit at rest in the tenant DB (PII/banking invariant,
        # issue #173). The masked last-4 replaces whatever the source put in the
        # card_last_four column, so no full PAN survives even there.
        safe_raw = {k: row[k] for k in _CORPORATE_CARD_COLUMNS if k in row}
        if "card_last_four" in safe_raw:
            safe_raw["card_last_four"] = last_four
        txn = CorporateCardTransaction(
            organization_id=organization_id,
            entity_id=entity_id,
            external_txn_id=external_txn_id,
            txn_date=txn_date,
            posted_date=_parse_date(row.get("posted_date"), day_first=day_first),
            merchant=(row.get("merchant") or None) or None,
            amount=amount,
            currency=currency,
            card_last_four=last_four,
            card_ref=(row.get("card_ref") or None) or None,
            import_batch=import_batch,
            reconciliation_status=ReconciliationStatus.unmatched,
            raw=safe_raw,
        )
        # The SELECT above is unlocked: a concurrent import of the same feed can
        # land this external id after it. The insert itself is the final check.
        if await insert_card_txn_once(db, txn):
            result.imported += 1
        else:
            result.skipped += 1

    await db.flush()
    return result

"""What a year's 1099 filings say was filed, measured against the report now.

A payment can land in a tax year after that year's batch went out: one
recorded outside FeohLedger with a back-dated paid date, or a first recorded
US-dollar figure on a payment that had none (decisions §901). Either can take
a vendor over a threshold, or move a filed vendor's total, with no form filed
for the new state. This module reads the stored filings and marks the report's
rows; it writes nothing, so the mark is true however the state arose
(decisions §905).

What a ``Tax1099Filing`` row keeps, and so what can be proven from it:

- ``result["forms"]``: one entry per form sent, ``vendor_id`` + ``form_type``
  + the partner's per-form ``accepted``. This is the vendor set, and the only
  record of which form a batch was for (the row has no form-type column).
- ``result["box_breakdown"]``: per vendor, ``form_total`` as a decimal string,
  on filings made since the per-box split shipped. This is the filed amount.

A filing with no forms names no form, so it proves nothing about either form
and marks nothing. A filed form with no stored amount is known to be filed but
is never reported as differing. Corrected returns do not exist; the marks say
what is owed, not how to file it.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation
from typing import Protocol

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.tax_filing import Tax1099Filing
from app.services.tax_1099 import (
    FORM_MISC,
    FORM_NEC,
    FiledAmountDifference,
    Report1099,
    VendorReportRow,
    box_total_for_form,
    row_requires_form,
)
from app.services.tax_filing_adapters.base import BATCH_REJECTED, SentForm

_FORMS = (FORM_NEC, FORM_MISC)


class _StoredFiling(Protocol):
    status: str
    result: dict | None


@dataclass(frozen=True)
class FiledState:
    """The filings in force for one (workspace, tax year), reduced to facts."""

    # A filing in any status but ``rejected`` exists for the year: the rule
    # ``payment_usd_figure._year_has_filing`` applies.
    filing_in_force: bool = False
    # Form types some filing in force demonstrably sent a batch for.
    forms_filed: frozenset[str] = frozenset()
    # (vendor id, form type) -> the amount on the latest form the partner
    # accepted for that vendor, or None when that filing kept no amount.
    filed: Mapping[tuple[str, str], Decimal | None] = field(default_factory=dict)


def _vendor_key(value: object) -> str:
    return str(value).strip().lower()


def _stored_amount(value: object) -> Decimal | None:
    """A stored ``form_total`` as an exact Decimal; None when absent or not a
    finite number (never a guess)."""
    if not isinstance(value, str | Decimal):
        return None
    try:
        amount = Decimal(value)
    except InvalidOperation:
        return None
    return amount if amount.is_finite() else None


def filed_state_from_filings(filings: Iterable[_StoredFiling]) -> FiledState:
    """Reduce a year's filings, oldest first, to ``FiledState``.

    A batch the partner rejected whole filed nothing and is skipped. Within a
    batch a form counts as filed when its own ``accepted`` is true, or when
    the partner still holds it (``pending``), so a vendor the partner turned
    away in a ``partial`` batch is still owed a form and one whose form is
    not yet answered is not. A later accepted form for the same vendor and form replaces the
    earlier one: it is the last thing the partner was told."""
    in_force = False
    forms_filed: set[str] = set()
    filed: dict[tuple[str, str], Decimal | None] = {}
    for filing in filings:
        if filing.status == BATCH_REJECTED:
            continue
        in_force = True
        result = filing.result if isinstance(filing.result, dict) else {}
        amounts: dict[str, Decimal | None] = {}
        for entry in result.get("box_breakdown") or []:
            if isinstance(entry, dict) and entry.get("vendor_id") is not None:
                amounts[_vendor_key(entry["vendor_id"])] = _stored_amount(entry.get("form_total"))
        for form in result.get("forms") or []:
            if not isinstance(form, dict):
                continue
            form_type = form.get("form_type")
            if form_type not in _FORMS or form.get("vendor_id") is None:
                continue
            forms_filed.add(form_type)
            # A form the partner still holds (``pending``) may yet be filed:
            # it is not owed a second one (decisions §911).
            if form.get("accepted") is True or form.get("pending") is True:
                vendor = _vendor_key(form["vendor_id"])
                filed[(vendor, form_type)] = amounts.get(vendor)
    return FiledState(filing_in_force=in_force, forms_filed=frozenset(forms_filed), filed=filed)


def partner_submission_key(idempotency_key: str, attempt: int) -> str:
    """The reference a filing attempt carries to the partner.

    The first attempt sends the workspace's key unchanged. A batch the partner
    rejected whole is not in force and may be sent again under the same key
    (decisions §911); a partner that dedupes on the reference would answer that
    re-send with the rejection it already gave, so each later attempt carries
    its number. Deterministic, so the reference of any attempt can be told
    from its place among the key's filings."""
    if attempt < 1:
        raise ValueError("a filing attempt is numbered from 1")
    return idempotency_key if attempt == 1 else f"{idempotency_key}:attempt-{attempt}"


def filable_amount(row: VendorReportRow, form_type: str) -> Decimal | None:
    """What ``POST /api/tax/1099/file`` would send for ``row`` on ``form_type``
    today, or None when it would send no form: the vendor is not 1099-eligible,
    no box on the form reaches its threshold, or the form's total is not
    positive. The same three tests the filing door applies."""
    if not row.is_1099_eligible or not row_requires_form(row, form_type):
        return None
    amount = box_total_for_form(row, form_type)
    return amount if amount > 0 else None


def changes_since_filing(
    row: VendorReportRow, state: FiledState
) -> tuple[tuple[str, ...], tuple[FiledAmountDifference, ...]]:
    """``(forms owed, filed amounts that differ)`` for one report row.

    A form is owed when the vendor would be filed on it today, a batch for
    that form is in force for the year, and no form the partner accepted
    names the vendor. A filed amount differs when the stored amount is not
    exactly what would be filed today; a filed vendor who would no longer be
    filed compares against zero. Decimal equality, no tolerance."""
    owed: list[str] = []
    differences: list[FiledAmountDifference] = []
    vendor = _vendor_key(row.vendor_id)
    for form_type in _FORMS:
        current = filable_amount(row, form_type)
        key = (vendor, form_type)
        if key in state.filed:
            filed_amount = state.filed[key]
            if filed_amount is None:
                continue
            now = current if current is not None else Decimal("0")
            if now != filed_amount:
                differences.append(FiledAmountDifference(form_type, filed_amount, now))
        elif current is not None and form_type in state.forms_filed:
            owed.append(form_type)
    return tuple(owed), tuple(differences)


def mark_report(report: Report1099, state: FiledState) -> Report1099:
    """Stamp ``state`` onto ``report`` and each of its rows, in place."""
    report.filing_in_force = state.filing_in_force
    for row in report.rows:
        row.forms_owed_after_filing, row.filed_amount_differences = changes_since_filing(row, state)
    return report


def forms_sent(filing: _StoredFiling) -> list[SentForm]:
    """The forms a stored filing sent, from its own record: one per vendor of
    ``box_breakdown``, on the batch's one form type. Empty when the record
    does not name them, and then no partner answer can be matched to it."""
    form_type = filing_form_type(filing)
    if form_type is None:
        return []
    result = filing.result if isinstance(filing.result, dict) else {}
    vendors: dict[str, str] = {}
    for entry in result.get("box_breakdown") or []:
        if isinstance(entry, dict) and entry.get("vendor_id") is not None:
            vendors.setdefault(_vendor_key(entry["vendor_id"]), str(entry["vendor_id"]))
    return [SentForm(vendor_id=vendor, form_type=form_type) for vendor in vendors.values()]


def filing_form_type(filing: _StoredFiling) -> str | None:
    """Which form the batch was for: ``result.form_type`` (stored since
    decisions §914), else the one form its per-form results or boxes name.
    None when nothing on the row says, or it says two things."""
    result = filing.result if isinstance(filing.result, dict) else {}
    if result.get("form_type") in _FORMS:
        return result["form_type"]
    named = {f.get("form_type") for f in result.get("forms") or [] if isinstance(f, dict)}
    for entry in result.get("box_breakdown") or []:
        if isinstance(entry, dict):
            named |= {b.get("form_type") for b in entry.get("boxes") or [] if isinstance(b, dict)}
    known = named & set(_FORMS)
    return known.pop() if len(known) == 1 else None


def filing_summaries(filings: Iterable[Tax1099Filing]) -> list[dict]:
    """A year's filings as ``/tax`` lists them, oldest first in and out: status,
    counts, and for a re-send after a whole-batch rejection which attempt it
    is and the rejected filing it replaces (the last one before it under the
    same key, decisions §911). No vendor, amount or TIN."""
    rejected: dict[str, list[Tax1099Filing]] = {}
    summaries: list[dict] = []
    for filing in filings:
        before = rejected.setdefault(filing.idempotency_key, [])
        summaries.append(
            {
                "filing_id": str(filing.id),
                "year": filing.tax_year,
                "form_type": filing_form_type(filing),
                "provider": filing.provider,
                "status": filing.status,
                "confirmation_number": filing.confirmation_number,
                "submitted_count": filing.submitted_count,
                "accepted_count": filing.accepted_count,
                "rejected_count": filing.rejected_count,
                "submitted_at": filing.submitted_at.isoformat(),
                "attempt": len(before) + 1,
                "replaces_filing_id": str(before[-1].id) if before else None,
                "replaces_submitted_at": before[-1].submitted_at.isoformat() if before else None,
            }
        )
        if filing.status == BATCH_REJECTED:
            before.append(filing)
    return summaries


async def load_year_filings(
    db: AsyncSession, organization_id: uuid.UUID, year: int
) -> list[Tax1099Filing]:
    """Every filing of the year in any status, oldest first."""
    rows = await db.execute(
        select(Tax1099Filing)
        .where(
            Tax1099Filing.organization_id == organization_id,
            Tax1099Filing.tax_year == year,
        )
        .order_by(Tax1099Filing.submitted_at, Tax1099Filing.created_at, Tax1099Filing.id)
    )
    return list(rows.scalars().all())

"""What a year's 1099 filings say was filed, measured against the report now.

A payment can land in a tax year after that year's batch went out: one
recorded outside FeohLedger with a back-dated paid date, or a first recorded
US-dollar figure on a payment that had none (decisions §901). Either can take
a vendor over a threshold, or move a filed vendor's total, with no form filed
for the new state. This module reads the stored filings and marks the report's
rows; it writes nothing, so the mark is true however the state arose
(decisions §905).

What was sent is read from the filing's own ``Tax1099FiledForm`` rows
(decisions §984): one per form, with its type, total and box amounts, written
from the payload. The partner's answer for each form is
``result["forms"]``, and only decides whether the form stands: one the partner
turned away was not filed, any other may have been. When the reply also holds a
rejection that names no form we sent, it belongs to one of the unanswered forms
and nothing says which: those are ``unresolved``, neither filed nor owed.

A filing made before those rows (migration 0210) has none and is read from
``result`` alone, as it always was:

- ``result["forms"]``: the vendor set, and the only record of which form the
  batch was for. With no entry there it names no form and marks nothing.
- ``result["box_breakdown"]``: per vendor, ``form_total`` as a decimal string.
  A filed form with none is known to be filed and is never reported as
  differing. Its boxes are not compared.

``amounts_kept`` says which of these a filing is, so the page can say what it
cannot compare. Corrected returns do not exist; the marks say what is owed, not
how to file it.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation
from typing import Protocol

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.models.tax_filing import Tax1099FiledForm, Tax1099Filing
from app.services.tax_1099 import (
    FORM_MISC,
    FORM_NEC,
    FiledAmountDifference,
    FiledBoxDifference,
    Report1099,
    VendorReportRow,
    box_total_for_form,
    row_requires_form,
)
from app.services.tax_filing_adapters.base import BATCH_REJECTED, SentForm

_FORMS = (FORM_NEC, FORM_MISC)

#: ``amounts_kept``: what a filing in force recorded of what it sent.
KEPT_BOXES = "boxes"  # every form with its box amounts (decisions §984)
KEPT_FORM_TOTALS = "form_totals"  # older: every form's total, no box compared
KEPT_INCOMPLETE = "incomplete"  # older: a form with no amount, or no form named


class _StoredFiling(Protocol):
    status: str
    result: dict | None
    sent_forms: Sequence[Tax1099FiledForm]


@dataclass(frozen=True)
class FiledForm:
    """What is on record of one filed form."""

    # None when the filing kept no amount.
    amount: Decimal | None
    # Box code -> amount as sent; None when the boxes are not on record.
    boxes: Mapping[str, Decimal] | None = None


@dataclass(frozen=True)
class FiledState:
    """The filings in force for one (workspace, tax year), reduced to facts."""

    # A filing in any status but ``rejected`` exists for the year: the rule
    # ``payment_usd_figure._year_has_filing`` applies.
    filing_in_force: bool = False
    # Form types some filing in force demonstrably sent a batch for.
    forms_filed: frozenset[str] = frozenset()
    # (vendor id, form type) -> the latest form sent for that vendor that the
    # partner did not turn away.
    filed: Mapping[tuple[str, str], FiledForm] = field(default_factory=dict)
    # Forms sent whose outcome the partner's reply leaves open: one of them was
    # rejected and it did not say which. Never also in ``filed``.
    unresolved: frozenset[tuple[str, str]] = frozenset()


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


def _sent_boxes(form: Tax1099FiledForm) -> dict[str, Decimal] | None:
    """A stored form's box amounts, or None when it was sent with no split."""
    boxes: dict[str, Decimal] = {}
    for box, value in (form.box_amounts or {}).items():
        amount = _stored_amount(value)
        if amount is None:
            return None
        boxes[box] = amount
    return boxes or None


def _answers(filing: _StoredFiling) -> list[dict]:
    """The partner's per-form answers that name a vendor."""
    result = filing.result if isinstance(filing.result, dict) else {}
    return [
        form
        for form in result.get("forms") or []
        if isinstance(form, dict) and form.get("vendor_id") is not None
    ]


def _stands(answer: dict) -> bool:
    """Accepted, or still held by the partner (``pending``): it may yet be
    filed, so it is not owed a second time (decisions §911)."""
    return answer.get("accepted") is True or answer.get("pending") is True


def _filed_as_sent(filing: _StoredFiling) -> dict[tuple[str, str], FiledForm]:
    """The forms of a filing that recorded what it sent, less those the partner
    turned away. A form with no answer of its own stands, the partner has it,
    unless it is one of ``_unresolved``."""
    answered: dict[str, bool] = {}
    for answer in _answers(filing):
        vendor = _vendor_key(answer["vendor_id"])
        answered[vendor] = answered.get(vendor, False) or _stands(answer)
    unresolved = _unresolved(filing)
    return {
        (_vendor_key(form.vendor_id), form.form_type): FiledForm(form.amount, _sent_boxes(form))
        for form in filing.sent_forms
        if answered.get(_vendor_key(form.vendor_id), True)
        and (_vendor_key(form.vendor_id), form.form_type) not in unresolved
    }


def _unresolved(filing: _StoredFiling) -> set[tuple[str, str]]:
    """The forms with no answer of their own in a reply that also rejects a form
    it does not identify as one we sent. Any of them may be the rejected one.
    Empty for a filing that did not record what it sent."""
    sent = {(_vendor_key(form.vendor_id), form.form_type) for form in filing.sent_forms}
    vendors = {vendor for vendor, _form_type in sent}
    result = filing.result if isinstance(filing.result, dict) else {}
    answers = [a for a in result.get("forms") or [] if isinstance(a, dict)]
    if all(_stands(a) or _vendor_key(a.get("vendor_id")) in vendors for a in answers):
        return set()
    answered = {_vendor_key(a.get("vendor_id")) for a in answers}
    return {key for key in sent if key[0] not in answered}


def unresolved_count(filing: _StoredFiling) -> int:
    """How many of the filing's forms ``_unresolved`` leaves open. A batch the
    partner rejected whole has none: nothing in it was filed."""
    return 0 if filing.status == BATCH_REJECTED else len(_unresolved(filing))


def _filed_from_result(filing: _StoredFiling) -> dict[tuple[str, str], FiledForm]:
    """The same for a filing made before the forms were recorded: only what the
    partner's answers name, with the breakdown's total where there is one."""
    result = filing.result if isinstance(filing.result, dict) else {}
    amounts: dict[str, Decimal | None] = {}
    for entry in result.get("box_breakdown") or []:
        if isinstance(entry, dict) and entry.get("vendor_id") is not None:
            amounts[_vendor_key(entry["vendor_id"])] = _stored_amount(entry.get("form_total"))
    return {
        (_vendor_key(a["vendor_id"]), a["form_type"]): FiledForm(
            amounts.get(_vendor_key(a["vendor_id"]))
        )
        for a in _answers(filing)
        if a.get("form_type") in _FORMS and _stands(a)
    }


def _filed(filing: _StoredFiling) -> dict[tuple[str, str], FiledForm]:
    return _filed_as_sent(filing) if filing.sent_forms else _filed_from_result(filing)


def _forms_named(filing: _StoredFiling) -> set[str]:
    """The form types the filing demonstrably sent a batch for."""
    if filing.sent_forms:
        return {form.form_type for form in filing.sent_forms}
    return {a["form_type"] for a in _answers(filing) if a.get("form_type") in _FORMS}


def filed_state_from_filings(filings: Iterable[_StoredFiling]) -> FiledState:
    """Reduce a year's filings, oldest first, to ``FiledState``.

    A batch the partner rejected whole filed nothing and is skipped. Within a
    batch a form the partner turned away was not filed, so its vendor is still
    owed one. A later form for the same vendor and form type replaces the
    earlier one: it is the last thing the partner was told."""
    in_force = False
    forms_filed: set[str] = set()
    filed: dict[tuple[str, str], FiledForm] = {}
    unresolved: set[tuple[str, str]] = set()
    for filing in filings:
        if filing.status == BATCH_REJECTED:
            continue
        in_force = True
        forms_filed |= _forms_named(filing)
        filed.update(_filed(filing))
        unresolved |= _unresolved(filing)
    return FiledState(
        filing_in_force=in_force,
        forms_filed=frozenset(forms_filed),
        filed=filed,
        unresolved=frozenset(unresolved - filed.keys()),
    )


def amounts_kept(filing: _StoredFiling) -> str | None:
    """What a later change to this filing's vendors can be compared with: one
    of the ``KEPT_*`` words, or None for a rejected batch, which filed nothing.

    A filing made before its forms were recorded is not filled in, so the page
    says what it cannot show (decisions §984)."""
    if filing.status == BATCH_REJECTED:
        return None
    if filing.sent_forms:
        return KEPT_BOXES
    filed = _filed_from_result(filing)
    if filed and all(form.amount is not None for form in filed.values()):
        return KEPT_FORM_TOTALS
    return KEPT_INCOMPLETE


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


def sent_box_amounts(row: VendorReportRow, form_type: str) -> dict[str, Decimal]:
    """The boxes a form for ``row`` carries: the filing door's payload, and the
    "now" a filed form is compared with."""
    return {
        a.box: a.amount for a in row.box_allocations if a.form_type == form_type and a.amount > 0
    }


def _box_differences(
    form: FiledForm, current: Mapping[str, Decimal]
) -> tuple[FiledBoxDifference, ...]:
    if form.boxes is None:
        return ()
    zero = Decimal("0")
    return tuple(
        FiledBoxDifference(box, form.boxes.get(box, zero), current.get(box, zero))
        for box in sorted(form.boxes.keys() | current.keys())
        if form.boxes.get(box, zero) != current.get(box, zero)
    )


def changes_since_filing(
    row: VendorReportRow, state: FiledState
) -> tuple[tuple[str, ...], tuple[FiledAmountDifference, ...]]:
    """``(forms owed, filed amounts that differ)`` for one report row.

    A form is owed when the vendor would be filed on it today, a batch for
    that form is in force for the year, and no form the partner accepted
    names the vendor. An ``unresolved`` form is not owed: it may have been
    filed, and a person has to ask the partner. A filed form differs when its total, or any box on
    record, is not exactly what would be filed today; a filed vendor who would
    no longer be filed compares against zero. Decimal equality, no tolerance."""
    owed: list[str] = []
    differences: list[FiledAmountDifference] = []
    vendor = _vendor_key(row.vendor_id)
    for form_type in _FORMS:
        current = filable_amount(row, form_type)
        key = (vendor, form_type)
        if key in state.filed:
            form = state.filed[key]
            if form.amount is None:
                continue
            now = current if current is not None else Decimal("0")
            boxes = _box_differences(form, sent_box_amounts(row, form_type) if current else {})
            if now != form.amount or boxes:
                differences.append(FiledAmountDifference(form_type, form.amount, now, boxes))
        elif key in state.unresolved:
            continue
        elif current is not None and form_type in state.forms_filed:
            owed.append(form_type)
    return tuple(owed), tuple(differences)


def mark_report(report: Report1099, state: FiledState) -> Report1099:
    """Stamp ``state`` onto ``report`` and each of its rows, in place."""
    report.filing_in_force = state.filing_in_force
    for row in report.rows:
        row.forms_owed_after_filing, row.filed_amount_differences = changes_since_filing(row, state)
        row.forms_unresolved = tuple(
            f for f in _FORMS if (_vendor_key(row.vendor_id), f) in state.unresolved
        )
    return report


def forms_sent(filing: _StoredFiling) -> list[SentForm]:
    """The forms a stored filing sent, from its own record: its
    ``Tax1099FiledForm`` rows, else (an older filing) one per vendor of
    ``box_breakdown``, on the batch's one form type. Empty when the record
    does not name them, and then no partner answer can be matched to it."""
    if filing.sent_forms:
        return [
            SentForm(vendor_id=str(form.vendor_id), form_type=form.form_type)
            for form in filing.sent_forms
        ]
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
    """Which form the batch was for: the forms it recorded sending, else
    ``result.form_type`` (stored since decisions §914), else the one form its
    per-form results or boxes name. None when nothing on the row says, or it
    says two things."""
    if filing.sent_forms:
        sent = {form.form_type for form in filing.sent_forms}
        return sent.pop() if len(sent) == 1 else None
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
    same key, decisions §911), and ``amounts_kept``. No vendor, amount or TIN."""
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
                "amounts_kept": amounts_kept(filing),
                "unresolved_count": unresolved_count(filing),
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
    """Every filing of the year in any status, oldest first, with what it sent."""
    rows = await db.execute(
        select(Tax1099Filing)
        .options(selectinload(Tax1099Filing.sent_forms))
        .where(
            Tax1099Filing.organization_id == organization_id,
            Tax1099Filing.tax_year == year,
        )
        .order_by(Tax1099Filing.submitted_at, Tax1099Filing.created_at, Tax1099Filing.id)
    )
    return list(rows.scalars().all())

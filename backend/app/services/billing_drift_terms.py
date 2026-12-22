"""Billing drift against the vendor's payment record and the contract's terms.

Two advisory checks from issue #803, both warnings a reviewer reads before
approving. Neither blocks a payment: each compares this invoice with facts
that move after it is saved (a payment completing, a contract line being
added), so a hold would go stale the way the PO over-billing warning would
(decisions §469). A ``warning`` finding is queued in the one non-blocking
``billing_drift`` row per invoice (decisions §833).

``late_fee_on_time_payment``
    A line that reads as a late or finance charge (:data:`LATE_FEE_PATTERN`) on
    an invoice whose PREVIOUS invoice from the same vendor, in the same entity
    and currency, was paid on or before its due date. "Previous" is the latest
    non-rejected invoice with an earlier ``invoice_date``. "Paid" means the
    invoice reached ``paid`` / ``done`` AND has a ``completed`` payment; a
    scheduled, submitted or voided payment is not paid. The date that counts is
    the LATEST ``completed_at`` among its completed payments, read as a UTC
    calendar date (the convention ``external_payment`` books a recorded payment
    at). Partial payments: an invoice holds one live payment at a time
    (``uq_payments_one_live_per_invoice``), so a part payment leaves it short of
    ``paid`` and raises nothing, and a failed attempt before a late retry reads
    as late. Only the date the invoice was paid IN FULL is measured, since that
    is what a vendor's late fee is charged against. Every doubt (no due date,
    no payment record, an invoice still owing) falls to no finding.
    ``late_fee_grace_days`` widens "on time" by N days after the due date.

``charge_not_in_contract``
    When the invoice is linked to a contract that HAS line items and is in the
    invoice's own currency, a positive line that matches no ``ContractLineItem``
    and no entry of ``terms.allowed_charges``. A line matches by ``item_code``
    (trimmed, case-insensitive) or by description: every word of the contract's
    normalised description appears in the invoice line's (:func:`charge_words`),
    so "Monthly support fee" covers "Support fee, monthly - Nov 2026". A
    contract without line items lists no charges, so nothing can be "not in" it.

Both are per-tenant fraud rules (``settings.fraud_rules``):
``late_fee_on_time_enabled``, ``late_fee_grace_days``,
``charge_not_in_contract_enabled``. Bounded reads: one line query, at most two
for the late-fee check and two for the contract check, whatever the line count.
"""

from __future__ import annotations

import logging
import re
from collections.abc import Iterable
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.invoice import Invoice, InvoiceLineItem, InvoiceStatus
from app.models.invoice_status import SETTLED_STATUSES
from app.services.invoice_warning_catalog import warning

logger = logging.getLogger(__name__)

#: Words that make a line a late or finance charge. Whole words only, so
#: "interesting" or "overdueness" never match by accident.
LATE_FEE_PATTERN = re.compile(
    r"\b("
    r"late\s+(?:payment\s+)?(?:fees?|charges?|penalt(?:y|ies))"
    r"|finance\s+charges?"
    r"|interest"
    r"|past\s+due"
    r"|overdue"
    r"|delinquen(?:t|cy)"
    r"|penalty\s+(?:fees?|charges?|interest)"
    r")\b",
    re.IGNORECASE,
)

#: The ``Contract.terms`` key naming charges the contract allows beyond its
#: line items (a list of descriptions, matched like a line item's).
ALLOWED_CHARGES_TERM = "allowed_charges"

#: The one payment status that means money moved.
_COMPLETED = "completed"

_STOPWORDS = frozenset({"a", "an", "and", "the", "of", "for", "to", "in", "on", "per"})
_WORD = re.compile(r"[^\W\d_]+", re.UNICODE)


def is_late_fee_line(description: str | None) -> bool:
    """Whether a line's description reads as a late or finance charge."""
    return description is not None and LATE_FEE_PATTERN.search(description) is not None


def charge_words(text: str | None) -> frozenset[str]:
    """A description as the set of words that identify the charge.

    Lower-cased letters only: digits (a period, a quantity, an invoice month
    number), punctuation and a few connecting words are dropped, so a dated
    invoice line still matches the undated contract line it bills."""
    if not text:
        return frozenset()
    return frozenset(w for w in _WORD.findall(text.lower()) if w not in _STOPWORDS)


def _code(value: str | None) -> str | None:
    trimmed = (value or "").strip().lower()
    return trimmed or None


def charge_in_contract(
    line: dict,
    contract_lines: Iterable[dict],
    allowed_charges: Iterable[str],
) -> bool:
    """Whether an invoice line matches a contract line or an allowed charge.

    ``line`` and each contract line carry ``item_code`` / ``description``."""
    code = _code(line.get("item_code"))
    words = charge_words(line.get("description"))
    for cl in contract_lines:
        if code is not None and code == _code(cl.get("item_code")):
            return True
        cl_words = charge_words(cl.get("description"))
        if cl_words and cl_words <= words:
            return True
    for allowed in allowed_charges:
        allowed_words = charge_words(allowed) if isinstance(allowed, str) else frozenset()
        if allowed_words and allowed_words <= words:
            return True
    return False


def paid_on_time(
    *,
    status: object,
    due_date: date | None,
    last_completed_at: datetime | None,
    grace_days: int = 0,
) -> date | None:
    """The date an invoice was paid in full when that was on or before its due
    date (plus ``grace_days``), else ``None``.

    ``None`` too for every case that cannot be measured: an invoice not yet
    ``paid`` / ``done``, no due date, no completed payment."""
    if str(getattr(status, "value", status)) not in {s.value for s in SETTLED_STATUSES}:
        return None
    if due_date is None or last_completed_at is None:
        return None
    if last_completed_at.tzinfo is not None:
        last_completed_at = last_completed_at.astimezone(UTC)
    paid_on = last_completed_at.date()
    return paid_on if paid_on <= due_date + timedelta(days=max(grace_days, 0)) else None


def _label(line: dict) -> str | None:
    return (line.get("description") or "").strip() or (line.get("item_code") or "").strip() or None


def _positive(total: object) -> Decimal | None:
    if total is None:
        return None
    value = Decimal(str(total))
    return value if value > 0 else None


async def _invoice_lines(db: AsyncSession, invoice: Invoice) -> list[dict]:
    rows = await db.execute(
        select(
            InvoiceLineItem.item_code,
            InvoiceLineItem.description,
            InvoiceLineItem.total,
        )
        .where(InvoiceLineItem.invoice_id == invoice.id)
        .order_by(InvoiceLineItem.line_number.asc().nulls_last(), InvoiceLineItem.id.asc())
    )
    return [dict(r._mapping) for r in rows.all()]


async def _late_fee_findings(
    db: AsyncSession,
    invoice: Invoice,
    lines: list[dict],
    currency: str,
    grace_days: int,
) -> list[dict]:
    fee_lines = [
        (line, amount)
        for line in lines
        if is_late_fee_line(line.get("description"))
        and (amount := _positive(line.get("total"))) is not None
    ]
    if not fee_lines or not invoice.vendor_id or invoice.invoice_date is None:
        return []

    from app.models.payment import Payment

    entity_id = getattr(invoice, "entity_id", None)
    previous = (
        await db.execute(
            select(Invoice.id, Invoice.invoice_number, Invoice.due_date, Invoice.status)
            .where(
                Invoice.vendor_id == invoice.vendor_id,
                Invoice.entity_id.is_(None)
                if entity_id is None
                else Invoice.entity_id == entity_id,
                Invoice.id != invoice.id,
                Invoice.status != InvoiceStatus.rejected,
                Invoice.invoice_date < invoice.invoice_date,
                func.upper(func.trim(Invoice.currency)) == currency,
            )
            .order_by(Invoice.invoice_date.desc(), Invoice.created_at.desc())
            .limit(1)
        )
    ).one_or_none()
    if previous is None:
        return []

    last_completed_at = (
        await db.execute(
            select(func.max(Payment.completed_at)).where(
                Payment.invoice_id == previous.id,
                Payment.status == _COMPLETED,
            )
        )
    ).scalar_one_or_none()
    paid_on = paid_on_time(
        status=previous.status,
        due_date=previous.due_date,
        last_completed_at=last_completed_at,
        grace_days=grace_days,
    )
    if paid_on is None:
        return []
    return [
        warning(
            "late_fee_on_time_payment",
            "warning",
            item=_label(line),
            amount=amount,
            currency=currency,
            previousInvoiceNumber=previous.invoice_number,
            paidOn=paid_on,
            dueDate=previous.due_date,
        )
        for line, amount in fee_lines
    ]


async def _contract_findings(
    db: AsyncSession,
    invoice: Invoice,
    lines: list[dict],
    currency: str,
) -> list[dict]:
    charges = [
        (line, amount)
        for line in lines
        if _label(line) is not None and (amount := _positive(line.get("total"))) is not None
    ]
    if not charges:
        return []

    from app.models.contract import Contract, ContractLineItem
    from app.services.payment_runs import payable_currency_code

    contract = (
        await db.execute(
            select(Contract.contract_number, Contract.currency, Contract.terms).where(
                Contract.id == invoice.contract_id
            )
        )
    ).one_or_none()
    if contract is None or payable_currency_code(contract.currency) != currency:
        return []
    contract_lines = [
        dict(r._mapping)
        for r in (
            await db.execute(
                select(ContractLineItem.item_code, ContractLineItem.description).where(
                    ContractLineItem.contract_id == invoice.contract_id
                )
            )
        ).all()
    ]
    if not contract_lines:
        return []
    allowed = (contract.terms or {}).get(ALLOWED_CHARGES_TERM) or []
    if not isinstance(allowed, list):
        allowed = []
    return [
        warning(
            "charge_not_in_contract",
            "warning",
            item=_label(line),
            amount=amount,
            currency=currency,
            contractNumber=contract.contract_number,
        )
        for line, amount in charges
        if not charge_in_contract(line, contract_lines, allowed)
    ]


def _grace_days(value: object) -> int:
    try:
        return max(int(value), 0)
    except (TypeError, ValueError, OverflowError):
        return 0


async def refresh_billing_drift_terms(
    db: AsyncSession,
    invoice: Invoice,
    warnings: list[dict],
    cfg: dict,
    *,
    judged: set[str] | None = None,
) -> None:
    """Append this module's findings to ``warnings``. ``cfg`` is the merged
    ``fraud_rules``. Best-effort: a failure is logged (PII-free) and skipped,
    because an advisory check must never break saving an invoice.

    ``judged`` receives the code of each rule that actually ran over the
    invoice: switched on, a payable currency to compare in, and every read
    succeeded (no lines counts as judged and empty). Only a judged code's
    absence may withdraw a queue row (decisions §856)."""
    try:
        late_on = bool(cfg.get("late_fee_on_time_enabled"))
        contract_on = bool(cfg.get("charge_not_in_contract_enabled")) and bool(
            getattr(invoice, "contract_id", None)
        )
        # Every status, `new` included: a `warning` finding stops the unattended
        # approval `/complete`'s floor decides on a `new` invoice's refresh.
        if not (late_on or contract_on):
            return
        from app.services.payment_runs import payable_currency_code

        # Same currency only: an invoice recording no valid code is compared
        # with nothing.
        currency = payable_currency_code(invoice.currency)
        if currency is None:
            return
        found: list[dict] = []
        # The reads run in a SAVEPOINT: a failed statement is rolled back to it,
        # so skipping this advisory check never poisons the caller's
        # transaction (the invoice save it is part of). Findings join
        # `warnings` only once every read has succeeded.
        async with db.begin_nested():
            lines = await _invoice_lines(db, invoice)
            if lines and late_on:
                found += await _late_fee_findings(
                    db, invoice, lines, currency, _grace_days(cfg.get("late_fee_grace_days"))
                )
            if lines and contract_on:
                found += await _contract_findings(db, invoice, lines, currency)
        warnings.extend(found)
        if judged is not None:
            if late_on:
                judged.add("late_fee_on_time_payment")
            if contract_on:
                judged.add("charge_not_in_contract")
    except Exception as exc:  # noqa: BLE001 — best-effort; never break the save path
        # The class name only: an exception's message can quote row data.
        logger.warning(
            "billing-drift terms check failed for invoice; skipped (%s)", exc.__class__.__name__
        )

"""Bulk GL re-coding service.

Re-applies GL codes to a scoped set of invoices using two strategies:

  1. **Vendor priors** (free, fast, idempotent) — looks up the cached
     `gl_account` correction for each invoice's vendor. Applies it
     when it validates against the active chart.

  2. **AI fallback** (billed, opt-in) — for invoices with no usable
     prior, re-fetches the file from S3, asks the configured
     extraction adapter to read it against the invoice's own chart, and
     applies its `suggested_gl_account` — and NOTHING else
     (:func:`suggest_gl_with_ai`). Used only when the caller opts in via
     `include_ai_fallback=True`.

The AI fallback is GL-only on purpose. It used to run the whole
`run_extraction` pipeline, which re-applies every extracted field and
transitions the invoice: a hand-keyed `new` invoice had its amount,
currency and vendor overwritten and could auto-approve, a `rejected` one
went back to review. A re-code changes the GL code. It still passes the
AI-read allowance gate and writes the `ExtractionUsage` meter row (tenant
DB), because it is still a billable read. Audit log entries are written
for each persisted change so the activity is traceable in the invoice's
history.

One invoice at a time
---------------------
A pass with AI reads can run for minutes, so nothing is held while it does
(decisions §1002). The scope is read and the transaction ended; each model
call runs with none open; and each code is saved by :func:`_apply` in a
transaction of its own, which locks the invoice and asks everything again.
An invoice that moved on meanwhile is left as it is and counted.

Eligibility
-----------
Invoices in `IMMUTABLE_STATUSES` (sending_to_erp through paid) are
excluded — once an invoice has left the AP team's hands, re-coding it
would create reconciliation drift with the ERP. So is one an AI read is under
way for: the read sets the GL code itself and would replace this one.
"""

from __future__ import annotations

import asyncio
import logging
import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime
from decimal import Decimal
from enum import Enum
from typing import TYPE_CHECKING

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.gl_account import GLAccount
from app.models.invoice import Invoice, InvoiceStatus
from app.models.invoice_status import POST_APPROVAL_LOCKED_STATUSES
from app.models.vendor_priors import VendorExtractionPrior
from app.services.extraction_jobs import being_read, drop_job, read_in_progress
from app.services.gl_chart import chart_is_empty

if TYPE_CHECKING:
    from datetime import date

logger = logging.getLogger(__name__)

# The same set `api/invoices.py:IMMUTABLE_STATUSES` reads — one definition
# (`models/invoice_status`), so the eligibility contract cannot drift from the
# rest of the bulk-write surface.
_IMMUTABLE_STATUSES = POST_APPROVAL_LOCKED_STATUSES


class AiRecodeRefused(RuntimeError):
    """The GL-only AI read did not run or did not answer (paused by the AI-read
    allowance, no file, a provider failure). Carries no document content."""


@dataclass(frozen=True)
class RecodeTarget:
    """One invoice as the pass read it, as plain values: no session is behind
    them, so they stay what a suggestion was based on while others edit."""

    id: uuid.UUID
    organization_id: uuid.UUID
    invoice_number: str
    vendor_name: str | None
    # What a suggestion depends on, or would replace. An invoice where any of
    # these moved was worked on meanwhile, and keeps what it was given.
    gl_account: str | None
    vendor_id: uuid.UUID | None
    entity_id: uuid.UUID | None
    amount: Decimal | None
    currency: str | None
    file_key: str | None
    file_sha256: str | None

    @classmethod
    def of(cls, invoice: Invoice) -> RecodeTarget:
        return cls(**{name: getattr(invoice, name) for name in cls.__dataclass_fields__})

    def still_describes(self, invoice: Invoice) -> bool:
        return all(getattr(invoice, name) == getattr(self, name) for name in _BASIS_FIELDS)


_BASIS_FIELDS = (
    "gl_account",
    "vendor_id",
    "entity_id",
    "amount",
    "currency",
    "file_key",
    "file_sha256",
)


async def suggest_gl_with_ai(
    db: AsyncSession, target: RecodeTarget, *, org_settings: dict | None = None
) -> str | None:
    """Read ``target``'s document and answer the GL code the model suggests, or
    None when it suggests none that may land.

    A code counts when the model is confident (the same 0.7 bar full extraction
    uses) and the invoice's chart admits it (``extraction.InvoiceGlChart.refused``).
    The invoice is neither loaded nor written. No transaction is open during the
    file fetch or the model call. The meter row is committed here, before the
    caller tries to save the code: the read was paid for either way.
    Raises :class:`AiRecodeRefused` when the read cannot run or fails.
    """
    from app.models.usage import ExtractionUsage
    from app.services.billing.ai_invoice_meter import check_ai_read
    from app.services.extraction import (
        _detect_structured_format,
        _resolve_extraction_config,
        load_invoice_gl_chart,
    )
    from app.services.extraction_adapters import get_extraction_adapter
    from app.services.storage import _get_object

    if not target.file_key:
        raise AiRecodeRefused("no document to read")

    config = await _resolve_extraction_config(
        org_settings, organization_id=target.organization_id, announce=False
    )
    file_bytes, _content_type = await _get_object(target.file_key)
    # The probe opens a PDF to look for a Factur-X attachment: PyMuPDF work,
    # so it runs on a worker thread (services/pdf_reader).
    structured = await asyncio.to_thread(_detect_structured_format, file_bytes, target.file_key)
    if structured is not None:
        # A structured e-invoice carries no model suggestion to re-read.
        raise AiRecodeRefused("structured e-invoice")

    decision = await check_ai_read(
        db,
        organization_id=target.organization_id,
        invoice_id=target.id,
        program_type=config.get("program_type"),
        provider=config.get("provider"),
    )
    if not decision.allowed:
        raise AiRecodeRefused(f"AI reading paused ({decision.reason})")

    chart = await load_invoice_gl_chart(db, target.organization_id, target.entity_id)
    if chart.catalog:
        config["gl_account_catalog"] = chart.catalog
    await db.commit()  # reads only; the model call holds no transaction
    result = await get_extraction_adapter(config).extract(
        file_bytes=file_bytes, file_key=target.file_key, mime_type="application/pdf"
    )

    usage = result.usage
    db.add(
        ExtractionUsage(
            invoice_id=target.id,
            provider=result.provider or config.get("provider", "unknown"),
            program_type=config.get("program_type", "platform"),
            period=datetime.now(UTC).strftime("%Y-%m"),
            success=bool(result.success),
            organization_id=target.organization_id,
            **(usage.as_columns() if usage else {}),
        )
    )
    await db.commit()
    if not result.success:
        raise AiRecodeRefused("the extraction adapter returned a failure")

    suggested = result.suggested_gl_account.value
    if (
        suggested
        and result.suggested_gl_account.confidence >= 0.7
        and not await chart.refused(db, suggested)
    ):
        return suggested
    return None


@dataclass
class RecodeFilter:
    from_date: date | None = None
    to_date: date | None = None
    vendor_ids: list[uuid.UUID] = field(default_factory=list)


@dataclass
class RecodeChange:
    invoice_id: uuid.UUID
    invoice_number: str
    vendor_name: str
    old_gl: str | None
    new_gl: str
    source: str  # "vendor_prior" | "ai"


@dataclass
class RecodeReport:
    """Outcome of one pass. The skip buckets **partition** the matched set:
    every one of `matched` invoices lands in exactly one of `changes`, the
    `skipped_*` counters, or (dry-run + AI) `ai_candidates`, so the numbers an
    operator reads always reconcile against `matched`. (`skipped_immutable`,
    `skipped_still_extracting` and `skipped_no_vendor` count invoices the scope
    left out, so they stand beside `matched`, not inside it.)"""

    matched: int = 0
    skipped_immutable: int = 0
    # An AI read is under way and will set the GL code itself (decisions §996).
    skipped_still_extracting: int = 0
    skipped_no_vendor: int = 0
    skipped_no_change: int = 0
    # The vendor has no learned `gl_account` correction at all, and AI fallback
    # wasn't requested. (An invoice whose prior EXISTS but isn't live in its
    # chart belongs to `skipped_invalid_code`, never here.)
    skipped_no_prior_no_ai: int = 0
    skipped_ai_failed: int = 0
    # The vendor prior exists but isn't a live code in this invoice's effective
    # chart (shared ∪ its own entity), and AI fallback wasn't requested.
    # Also a code the chart stopped admitting while the pass ran.
    skipped_invalid_code: int = 0
    # Someone else got to the invoice while the pass ran: it was edited, sent
    # on, deleted, or a new AI read of it began. It keeps what it was given.
    skipped_changed_during_run: int = 0
    # Saving this one failed. The others are unaffected.
    skipped_not_saved: int = 0
    # Number of invoices a non-dry AI pass would attempt. Only populated
    # when `dry_run=True and include_ai_fallback=True` — gives the
    # operator a candidate count without actually firing (and billing
    # for) the AI runner. In a non-dry run this stays 0; the actual
    # AI work shows up in `by_source["ai"]` and `skipped_ai_failed`.
    ai_candidates: int = 0
    by_source: dict[str, int] = field(default_factory=lambda: {"vendor_prior": 0, "ai": 0})
    changes: list[RecodeChange] = field(default_factory=list)
    dry_run: bool = True

    def as_dict(self) -> dict:
        return {
            "matched": self.matched,
            "would_change" if self.dry_run else "applied": len(self.changes),
            "ai_candidates": self.ai_candidates,
            "by_source": dict(self.by_source),
            "skipped": {
                "immutable_status": self.skipped_immutable,
                "still_extracting": self.skipped_still_extracting,
                "no_vendor": self.skipped_no_vendor,
                "no_change": self.skipped_no_change,
                "no_prior_no_ai": self.skipped_no_prior_no_ai,
                "ai_failed": self.skipped_ai_failed,
                "invalid_code": self.skipped_invalid_code,
                "changed_during_run": self.skipped_changed_during_run,
                "not_saved": self.skipped_not_saved,
            },
            "changes": [
                {
                    "invoice_id": str(c.invoice_id),
                    "invoice_number": c.invoice_number,
                    "vendor_name": c.vendor_name,
                    "old_gl": c.old_gl,
                    "new_gl": c.new_gl,
                    "source": c.source,
                }
                for c in self.changes
            ],
            "dry_run": self.dry_run,
        }


@dataclass
class _ActiveChart:
    """Entity-aware view of the active chart of accounts.

    A GL code is valid for an invoice iff the account is *shared*
    (``entity_id IS NULL``, available to every entity) OR its
    ``entity_id`` matches the invoice's own entity. ``bulk_recode_gl``
    processes invoices that may span different entities, so validity is
    resolved per-invoice-entity rather than against one flat org-wide set.

    See ``docs/multi-entity.md`` § Chart of accounts.
    """

    #: Codes on shared accounts (entity_id NULL) — valid for every entity.
    shared: set[str]
    #: entity_id → codes on that entity's own (non-shared) accounts.
    by_entity: dict[uuid.UUID, set[str]]

    def is_empty_for(self, entity_id: uuid.UUID | None) -> bool:
        """No active accounts in THIS invoice's effective chart (shared ∪ its
        own entity) → nothing to validate a candidate for THIS invoice against
        (accept any candidate, mirroring the pre-multi-entity behaviour).

        Emptiness is resolved per invoice entity, not org-wide: one bulk pass
        can span a subsidiary with no chart of its own and one that has a
        chart, and an org-wide "is there ANY active account anywhere" would
        make the former's candidates fall back to org-wide validation and get
        rejected against accounts that belong to a different entity entirely.
        Composed from ``gl_chart.chart_is_empty`` — the same rule
        ``chart_has_active_accounts`` applies to a single manual write —
        computed here from the org-wide active set this module already loaded
        once for the whole pass, instead of a fresh query per invoice.
        """
        return chart_is_empty(
            has_shared=bool(self.shared),
            has_own_entity=entity_id is not None and bool(self.by_entity.get(entity_id)),
        )

    def is_valid_for(self, code: str, entity_id: uuid.UUID | None) -> bool:
        if code in self.shared:
            return True
        if entity_id is not None and code in self.by_entity.get(entity_id, frozenset()):
            return True
        return False

    def refuses(self, code: str, entity_id: uuid.UUID | None) -> bool:
        """Whether ``code`` may not land on an invoice of ``entity_id``: the
        rule ``extraction.InvoiceGlChart.refused`` applies when it is saved. An
        empty chart takes any code but one that is another entity's (§199)."""
        if self.is_empty_for(entity_id):
            return any(code in codes for codes in self.by_entity.values())
        return not self.is_valid_for(code, entity_id)


async def _load_active_chart(db: AsyncSession, organization_id: uuid.UUID) -> _ActiveChart:
    rows = (
        await db.execute(
            select(GLAccount.code, GLAccount.entity_id).where(
                GLAccount.organization_id == organization_id,
                GLAccount.is_active == True,  # noqa: E712
            )
        )
    ).all()
    shared: set[str] = set()
    by_entity: dict[uuid.UUID, set[str]] = {}
    for code, entity_id in rows:
        if entity_id is None:
            shared.add(code)
        else:
            by_entity.setdefault(entity_id, set()).add(code)
    return _ActiveChart(shared=shared, by_entity=by_entity)


async def _load_priors(db: AsyncSession, vendor_ids: set[uuid.UUID]) -> dict[uuid.UUID, str]:
    """Return {vendor_id: gl_account_string} for vendors that have a
    cached gl_account prior. Vendors without a prior are absent from
    the dict."""
    if not vendor_ids:
        return {}

    rows = (
        await db.execute(
            select(VendorExtractionPrior.vendor_id, VendorExtractionPrior.value).where(
                VendorExtractionPrior.vendor_id.in_(vendor_ids),
                VendorExtractionPrior.field_name == "gl_account",
            )
        )
    ).all()
    return {row[0]: row[1] for row in rows}


@dataclass
class _ScopeQuery:
    """Eligible rows + the per-bucket skip counts that go in the report.

    We could populate the skip buckets by streaming every row and
    bucketing in Python, but for tenants with significant invoice
    history that's a lot of memory for two integers. Two count queries
    keep the heavy work in SQL.
    """

    eligible: list[Invoice]
    skipped_immutable: int
    skipped_no_vendor: int
    skipped_still_extracting: int


async def _select_scope(
    db: AsyncSession,
    organization_id: uuid.UUID,
    filt: RecodeFilter,
) -> _ScopeQuery:
    """Resolve filter → eligible rows + skip-bucket counts.

    Eligibility (immutable-status + must-have-vendor + not being read, whose
    code the read would overwrite, decisions §996) is pushed into
    SQL so we don't ferry the org's entire invoice history into Python
    just to discard most of it.

    Date bounds are applied via `coalesce(invoice_date, received_date,
    created_at::date)`. The naive form `invoice_date BETWEEN x AND y`
    silently dropped invoices with a NULL `invoice_date` (PostgreSQL:
    NULL <= date evaluates to NULL → false in WHERE), surprising
    operators expecting a complete sweep. The coalesce chain keeps the
    query honest — rows without a parsed invoice date fall back to
    when they landed in the system, which is the next-most-meaningful
    date for an admin re-code.
    """
    from sqlalchemy import Date, cast, func

    effective_date = func.coalesce(
        Invoice.invoice_date,
        Invoice.received_date,
        cast(Invoice.created_at, Date),
    )

    base_filters = [Invoice.organization_id == organization_id]
    if filt.from_date is not None:
        base_filters.append(effective_date >= filt.from_date)
    if filt.to_date is not None:
        base_filters.append(effective_date <= filt.to_date)
    if filt.vendor_ids:
        base_filters.append(Invoice.vendor_id.in_(filt.vendor_ids))

    eligible_q = select(Invoice).where(
        *base_filters,
        Invoice.status.notin_(_IMMUTABLE_STATUSES),
        Invoice.vendor_id.is_not(None),
        ~read_in_progress(),
    )
    rows = (await db.execute(eligible_q)).scalars().all()

    immutable_count = (
        await db.execute(
            select(func.count())
            .select_from(Invoice)
            .where(*base_filters, Invoice.status.in_(_IMMUTABLE_STATUSES))
        )
    ).scalar() or 0

    # Count rows in scope that lost out on eligibility *only* because
    # vendor_id is null (immutable rows are already counted above and
    # we don't want them double-counted).
    no_vendor_count = (
        await db.execute(
            select(func.count())
            .select_from(Invoice)
            .where(
                *base_filters,
                Invoice.vendor_id.is_(None),
                Invoice.status.notin_(_IMMUTABLE_STATUSES),
            )
        )
    ).scalar() or 0

    still_extracting_count = (
        await db.execute(
            select(func.count())
            .select_from(Invoice)
            .where(*base_filters, Invoice.vendor_id.is_not(None), read_in_progress())
        )
    ).scalar() or 0

    return _ScopeQuery(
        eligible=list(rows),
        skipped_immutable=int(immutable_count),
        skipped_no_vendor=int(no_vendor_count),
        skipped_still_extracting=int(still_extracting_count),
    )


async def _still_as_read(
    db: AsyncSession, target: RecodeTarget, *, lock: bool = False
) -> Invoice | None:
    """The invoice as it is now, or None when it may no longer be re-coded on
    what the pass read: gone, sent on, being read, or changed. Only with
    ``lock`` does the answer hold until the transaction ends."""
    stmt = select(Invoice).where(Invoice.id == target.id)
    if lock:
        stmt = stmt.with_for_update()
    invoice = (
        await db.execute(stmt.execution_options(populate_existing=True))
    ).scalar_one_or_none()
    if (
        invoice is None
        or invoice.status in _IMMUTABLE_STATUSES
        or not target.still_describes(invoice)
        or await being_read(db, invoice)
    ):
        return None
    return invoice


class _Outcome(Enum):
    applied = "applied"
    changed = "changed"
    invalid_code = "invalid_code"


async def _apply(
    db: AsyncSession,
    target: RecodeTarget,
    code: str,
    *,
    source: str,
    actor_id: uuid.UUID | None,
    org_settings: dict | None,
    run_at: datetime,
) -> _Outcome:
    """Save one code in a transaction of its own, judged again under the
    invoice's lock (lock order: invoice, then its job). Commits only when it
    applied; otherwise the caller rolls back, which frees the lock."""
    from app.services.audit_dispatch import dispatch_audit
    from app.services.extraction import load_invoice_gl_chart
    from app.services.review import reset_signed_chain_on_change

    invoice = await _still_as_read(db, target, lock=True)
    if invoice is None:
        return _Outcome.changed
    if source == "vendor_prior":
        learned = await _load_priors(db, {target.vendor_id})
        if learned.get(target.vendor_id) != code:
            return _Outcome.changed
    chart = await load_invoice_gl_chart(db, invoice.organization_id, invoice.entity_id)
    if await chart.refused(db, code):
        return _Outcome.invalid_code

    if invoice.status == InvoiceStatus.pending:
        # No read is coming, but its queue row may still be there. It goes with
        # the edit, as at the edit doors (§996), so nothing reads over the code.
        await drop_job(db, invoice.id)
    invoice.gl_account = code
    # Approval levels are routed on the GL code, so sign-offs given to the old
    # one are discarded, as `PATCH /invoices/{id}` does. The checks behind
    # `warnings` do not read the code, so there is nothing to refresh.
    await reset_signed_chain_on_change(
        db,
        invoice,
        actor_id=actor_id,
        changed_fields={"gl_account"},
        org_settings=org_settings,
    )
    # Everything that can refuse is behind us: in lambda mode an audit row is
    # sent at once, where no rollback reaches it.
    await db.flush()
    await dispatch_audit(
        db,
        correlation_id=uuid.uuid4(),
        organization_id=invoice.organization_id,
        actor_id=actor_id,
        action="invoice.gl_recoded",
        entity_type="invoice",
        entity_id=invoice.id,
        details={
            "old_gl": target.gl_account,
            "new_gl": code,
            "source": source,
            "bulk_run_at": run_at.isoformat(),
        },
    )
    await db.commit()
    return _Outcome.applied


async def bulk_recode_gl(
    db: AsyncSession,
    *,
    organization_id: uuid.UUID,
    filt: RecodeFilter,
    include_ai_fallback: bool = False,
    dry_run: bool = True,
    actor_id: uuid.UUID | None = None,
    org_settings: dict | None = None,
    ctrl_db: AsyncSession | None = None,
    ai_runner=None,
) -> RecodeReport:
    """Run the bulk GL re-code pass. See module docstring for details.

    A pass that writes commits ``db`` (and ``ctrl_db``, whose reads would
    otherwise keep a transaction open through the AI reads) as it goes, and
    rolls ``db`` back past an invoice it could not save, so the caller must
    have nothing else pending on either. What was saved before a failure stays
    saved, and the report counts exactly that.

    `ai_runner` is an optional injected coroutine with the signature of
    :func:`suggest_gl_with_ai`, the default, used when
    `include_ai_fallback=True`. Tests inject a fake to avoid spinning up the
    real S3 / vision-adapter machinery.
    """
    report = RecodeReport(dry_run=dry_run)

    active_chart = await _load_active_chart(db, organization_id)
    scope = await _select_scope(db, organization_id, filt)

    eligible = [RecodeTarget.of(invoice) for invoice in scope.eligible]
    report.skipped_immutable = scope.skipped_immutable
    report.skipped_no_vendor = scope.skipped_no_vendor
    report.skipped_still_extracting = scope.skipped_still_extracting
    report.matched = len(eligible)

    priors = await _load_priors(db, {t.vendor_id for t in eligible if t.vendor_id})

    if not dry_run:
        await db.commit()
        if ctrl_db is not None:
            await ctrl_db.commit()
    run_at = datetime.now(UTC)

    async def settle(target: RecodeTarget, code: str, source: str) -> None:
        """Save one code (or, in a dry run, only list it) and count what
        became of it: one bucket, whatever happens."""
        if not dry_run:
            try:
                outcome = await _apply(
                    db,
                    target,
                    code,
                    source=source,
                    actor_id=actor_id,
                    org_settings=org_settings,
                    run_at=run_at,
                )
                if outcome is not _Outcome.applied:
                    await db.rollback()
            except Exception as exc:  # noqa: BLE001 — counted; class name only
                await db.rollback()
                logger.warning(
                    "Re-code of invoice %s not saved: %s", target.id, exc.__class__.__name__
                )
                report.skipped_not_saved += 1
                return
            if outcome is _Outcome.changed:
                report.skipped_changed_during_run += 1
                return
            if outcome is _Outcome.invalid_code:
                report.skipped_invalid_code += 1
                return
        report.changes.append(
            RecodeChange(
                invoice_id=target.id,
                invoice_number=target.invoice_number,
                vendor_name=target.vendor_name or "",
                old_gl=target.gl_account,
                new_gl=code,
                source=source,
            )
        )
        report.by_source[source] += 1

    # First pass: priors-only. Cheap, free, hits as many invoices as the
    # learned cache covers.
    #
    # The two reasons a prior can't be applied are tracked apart, because they
    # are different answers for the operator ("this vendor has never been
    # corrected" vs "the code we learned isn't live in this invoice's chart")
    # and because an invoice must land in exactly ONE terminal skip bucket —
    # counting it under both made the report's buckets sum to more than
    # `matched`, and filed an invoice that HAS a learned code under the bucket
    # the UI labels "no learned code".
    no_prior: list[RecodeTarget] = []
    invalid_prior: list[RecodeTarget] = []
    for target in eligible:
        prior_code = priors.get(target.vendor_id)
        if prior_code is None:
            no_prior.append(target)
        elif active_chart.refuses(prior_code, target.entity_id):
            # Cached value isn't in this invoice's effective chart (shared ∪ the
            # invoice's own entity) — don't apply, but try AI fallback if the
            # operator opted in. An entity-B-only code is rejected here for an
            # entity-A invoice even though it's a live code elsewhere in the org.
            invalid_prior.append(target)
        elif target.gl_account == prior_code:
            report.skipped_no_change += 1
        else:
            await settle(target, prior_code, "vendor_prior")

    # Second pass: AI fallback for invoices with no usable prior — an absent
    # prior and a rejected one both qualify.
    #
    # Critical: in dry-run mode we DO NOT call the AI runner at all. Every
    # call is a billable model read that counts against the AI-read
    # allowance and writes a meter row — a dry run that silently spends
    # the customer's allowance is a worse default than one that doesn't
    # try. Operators get an `ai_candidates` count
    # so they know what a non-dry pass would attempt; if that number
    # looks reasonable they re-issue with `dry_run=false`.
    needs_ai = [*no_prior, *invalid_prior]
    if not include_ai_fallback:
        # Nothing else will touch these, so this is where they land for good —
        # one bucket each, never both. With AI fallback ON their disposition
        # comes from the AI leg instead, which is why neither counter is bumped
        # there: run the default priors-only pass to size how many priors the
        # chart rejected.
        report.skipped_no_prior_no_ai += len(no_prior)
        report.skipped_invalid_code += len(invalid_prior)
        return report
    if dry_run:
        report.ai_candidates = len(needs_ai)
        return report

    ai_runner = ai_runner or suggest_gl_with_ai
    for target in needs_ai:
        try:
            # Asked without a lock, so a read is not paid for an invoice that
            # has already moved on. `_apply` decides.
            open_to_it = await _still_as_read(db, target) is not None
            await db.commit()
            code = await ai_runner(db, target, org_settings=org_settings) if open_to_it else None
            await db.commit()
        except Exception as exc:  # noqa: BLE001 — counted; one read never stops the pass
            # Class only — an extraction exception can carry document
            # PII, and a traceback would put it in the log sink.
            await db.rollback()
            logger.warning(
                "AI re-code failed for invoice %s: %s", target.id, exc.__class__.__name__
            )
            report.skipped_ai_failed += 1
            continue
        if not open_to_it:
            report.skipped_changed_during_run += 1
        elif code is None or code == target.gl_account:
            report.skipped_no_change += 1
        else:
            await settle(target, code, "ai")

    return report

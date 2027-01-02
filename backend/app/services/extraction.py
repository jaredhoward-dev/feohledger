"""AI invoice extraction service.

Uses the extraction adapter pattern — supports platform (Claude Vision) and BYOK
(OpenAI, Textract, or customer's own Anthropic key) modes.

Tracks usage for billing when platform mode is used.
"""

from __future__ import annotations

import asyncio
import functools
import logging
import re
import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, replace
from datetime import UTC, date, datetime
from decimal import Decimal
from typing import TYPE_CHECKING

from sqlalchemy import delete as sa_delete
from sqlalchemy import select as sa_select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.models.invoice import Invoice, InvoiceExtractionResult, InvoiceLineItem, InvoiceStatus
from app.models.usage import ExtractionUsage
from app.services import pdf_reader
from app.services.decimal_convention import (
    AmountConvention,
    apply_convention,
    detect_convention,
)
from app.services.draft_version import read_draft_version
from app.services.extraction_adapters.base import (
    INVOICE_FAILURE_REASONS,
    INVOICE_REASON_AI_NOT_CONFIGURED,
    INVOICE_REASON_FILE_MISSING,
    INVOICE_REASON_TIMED_OUT,
    INVOICE_REASON_UNKNOWN,
    ExtractedField,
    ExtractedLineItem,
    ExtractionResult,
)
from app.services.invoice_warning_catalog import warning
from app.services.outside_answers import (
    NOTHING_ASKED,
    OUTSIDE_ASK_ATTEMPTS,
    OutsideAnswerNeeded,
    ask_outside,
    settle,
    unsettled_answers,
)
from app.services.workflow_engine import (
    advance_workflow,
    complete_current_step,
    get_workflow_instance,
    transition_invoice,
)
from app.utils.currency_code import iso_currency_or_none
from app.utils.dates import parse_ambiguous_date, resolve_day_first_preference

if TYPE_CHECKING:
    from app.services.approval_chain import GateAmount

logger = logging.getLogger(__name__)


class ExtractionReadFailed(RuntimeError):
    """An adapter answered with a failed read (``ExtractionResult.success`` False).

    The message is the adapter's ``error`` (provider text: operators only); the
    ``reason`` is its PII-free ``INVOICE_REASON_*`` code, what a reader is shown.
    """

    def __init__(self, error: str, reason: str | None):
        super().__init__(error)
        self.reason = reason


def extraction_failure_reason(exc: BaseException) -> str:
    """Why an extraction failed, as one of ``base.INVOICE_FAILURE_REASONS``.

    Written to the ``invoice.extraction_failed`` audit row's
    ``details.reason_code``, which the invoice modal shows in the reader's
    language. Only the exception's TYPE (and an adapter's own code) decides it,
    never its message; anything not recognised is ``unknown``.
    """
    if isinstance(exc, ExtractionReadFailed):
        return exc.reason if exc.reason in INVOICE_FAILURE_REASONS else INVOICE_REASON_UNKNOWN

    from botocore.exceptions import ClientError

    from app.services.extraction_adapters.dispatcher import UnknownExtractionProviderError

    if isinstance(exc, UnknownExtractionProviderError):
        return INVOICE_REASON_AI_NOT_CONFIGURED
    if isinstance(exc, TimeoutError):
        return INVOICE_REASON_TIMED_OUT
    if isinstance(exc, ClientError):
        code = exc.response.get("Error", {}).get("Code", "")
        if code in ("NoSuchKey", "404", "NotFound"):
            # The uploaded file is gone from object storage.
            return INVOICE_REASON_FILE_MISSING
    return INVOICE_REASON_UNKNOWN


def _detect_structured_format(file_bytes: bytes, file_key: str) -> str | None:
    """Return the detected structured e-invoice format value, or None.

    Pure, no network. When a file is a UBL / CII / Factur-X document we route
    it to the deterministic ``einvoice`` adapter instead of the org's
    configured vision adapter. A plain scanned PDF (or anything unstructured)
    returns None and falls through to vision/OCR unchanged.
    """
    from app.services.e_invoice import DetectedFormat, detect_format

    # filename ext (xml) helps the XML sniff when the mime is generic.
    fmt = detect_format(file_bytes, mime_type=None, filename=file_key)
    return None if fmt is DetectedFormat.NONE else fmt.value


# Why platform mode landed on the provider it did. Recorded on the resolved
# config (`platform_provider_reason`) and logged, so `mock` output is never
# mistaken for a real read — see `backend/docs/ai-extraction.md`.
PLATFORM_REASON_CONFIGURED = "configured"
PLATFORM_REASON_PLATFORM_KEY = "platform_key"
PLATFORM_REASON_NO_KEY_LOCAL = "no_platform_key_local"
PLATFORM_REASON_NO_KEY_DEPLOYED = "no_platform_key_deployed"

# The offline stand-in a keyless dev box falls back to. Its `extract_statement`
# reads the document's real text layer; its `extract` returns a FIXTURE, which
# is why rule 4 below refuses this fallback in a deployed environment.
PLATFORM_OFFLINE_PROVIDER = "mock"
PLATFORM_DEFAULT_PROVIDER = "claude_vision"


def resolve_platform_provider(
    *, configured: str | None, platform_configured: bool, is_deployed: bool
) -> tuple[str, str]:
    """Pick the adapter PLATFORM-mode extraction runs on, and say why. Pure.

    Precedence, highest first:

    1. ``configured`` (``FEOH_EXTRACTION_PROVIDER``) — an operator naming the
       provider explicitly wins over everything, key present or not.
    2. a configured platform key (``platform_configured``, from
       :func:`claude_client.platform_claude_configured`:
       ``FEOH_ANTHROPIC_API_KEY``) → ``claude_vision``. **This is the deployed
       path and it is unchanged**: an env that has a key behaves exactly as
       before this function existed.
    3. no credential, NOT a deployed environment → ``mock``. The offline reader is
       what makes the whole extraction path exercisable on a laptop with no
       cloud account (guard rail 7); without this a fresh clone POSTs to
       ``api.anthropic.com`` with an empty key and gets ``provider_error``.
    4. no credential, DEPLOYED environment → ``claude_vision`` anyway. Deliberately
       NOT ``mock``: `MockExtractionAdapter.extract` returns a fabricated
       invoice ("Extracted Vendor Inc", 1500.00), so falling back there would
       turn a missing credential into invented invoice data on a real tenant's
       document — strictly worse than the loud provider error a keyless
       ``claude_vision`` call produces. The reason code carries the diagnosis.

    Returns ``(provider, reason)``; the reason is one of the ``PLATFORM_REASON_*``
    codes, PII-free and safe to log or persist.
    """
    explicit = (configured or "").strip()
    if explicit:
        return explicit, PLATFORM_REASON_CONFIGURED
    if platform_configured:
        return PLATFORM_DEFAULT_PROVIDER, PLATFORM_REASON_PLATFORM_KEY
    if is_deployed:
        return PLATFORM_DEFAULT_PROVIDER, PLATFORM_REASON_NO_KEY_DEPLOYED
    return PLATFORM_OFFLINE_PROVIDER, PLATFORM_REASON_NO_KEY_LOCAL


async def _resolve_extraction_config(
    org_settings: dict | None, *, organization_id: uuid.UUID, announce: bool = True
) -> dict:
    """Build extraction adapter config based on org settings and program type.

    A BYOK org's key is sealed (`services/provider_credentials`, block
    ``extraction``), so it is opened here through
    :func:`provider_credentials.byok_extraction_config` — the only way an
    adapter gets a tenant's own key. A platform-mode org reads nothing sealed.

    The tenant's `inference_geo` (`services/inference_geo`) rides the config for
    `claude_vision`, the only adapter that reads it. It is always derived here:
    one stored in the org's own extraction block is dropped.

    ``announce=False`` resolves silently. The failure path re-resolves purely to
    read `provider` / `program_type` for the `ExtractionUsage` row, and a second
    identical warning per failed extraction turns the fallback signal into noise
    — which is how a warning stops being read.
    """
    from app.services import provider_credentials

    byok = await provider_credentials.byok_extraction_config(organization_id, org_settings)
    if byok is not None:
        # A fresh dict per call: `run_extraction` writes this invoice's
        # `gl_account_catalog` and RAG `few_shot_prompt` into the config it gets
        # back, and handing out the org's own nested dict wrote them into
        # `org_settings` — so a caller reusing that dict for a second extraction
        # sent the previous invoice's chart (another entity's, possibly) and
        # neighbours as this one's hints whenever this one had none of its own
        # to overwrite them.
        config = dict(byok)
    else:
        config = platform_extraction_config(announce=announce)
    return with_inference_geo(config, org_settings)


def with_inference_geo(config: dict, org_settings: dict | None) -> dict:
    """``config`` carrying the tenant's own `inference_geo`, and no other."""
    from app.services.inference_geo import inference_geo_for

    out = {key: value for key, value in config.items() if key != "inference_geo"}
    if geo := inference_geo_for(org_settings):
        out["inference_geo"] = geo
    return out


def platform_extraction_config(*, announce: bool = True) -> dict:
    """The platform-mode adapter config: FeohLedger's own key, opened by the
    client factory, never carried here.

    Split out of :func:`_resolve_extraction_config` so a caller that wants only
    the platform path — the post-deploy smoke (``scripts/smoke_extraction.py``)
    — never handles the BYOK branch's dict, which carries a tenant's opened key.
    There is no tenant here, so no `inference_geo` either.
    """
    from app.services.claude_client import platform_claude_configured

    provider, reason = resolve_platform_provider(
        configured=settings.extraction_provider,
        platform_configured=platform_claude_configured(),
        is_deployed=settings.is_deployed,
    )
    if announce:
        if reason == PLATFORM_REASON_NO_KEY_LOCAL:
            # Loud on purpose: `mock` output must never be mistaken for a real read.
            logger.warning(
                "[extraction] No platform Claude credential configured — platform "
                "extraction is running OFFLINE on the '%s' adapter. Its invoice fields are "
                "a fixture, not a read of the document. Set FEOH_ANTHROPIC_API_KEY (or "
                "FEOH_EXTRACTION_PROVIDER) to use a real provider.",
                provider,
            )
        elif reason == PLATFORM_REASON_NO_KEY_DEPLOYED:
            logger.warning(
                "[extraction] No platform Claude credential configured in a DEPLOYED "
                "environment — staying on '%s', which will fail at the provider. Set "
                "FEOH_ANTHROPIC_API_KEY. Refusing to fall back to the offline adapter, whose "
                "invoice fields are fabricated.",
                provider,
            )
    return {
        "program_type": "platform",
        "provider": provider,
        "platform_provider_reason": reason,
        # No key: `claude_vision` reads `program_type == "platform"` and lets
        # `claude_client.open_claude_client` use the platform key.
        "model": settings.extraction_model,
        "effort": settings.extraction_effort,
    }


#: An image's leading bytes and the mime the vision models take it as. Every
#: other accepted upload is a PDF, an XML e-invoice or a TIFF
#: (`storage.ALLOWED_CONTENT_TYPES`); a TIFF is converted to PDF first.
_IMAGE_MAGIC: tuple[tuple[bytes, str], ...] = (
    (b"\x89PNG\r\n\x1a\n", "image/png"),
    (b"\xff\xd8\xff", "image/jpeg"),
    (b"GIF87a", "image/gif"),
    (b"GIF89a", "image/gif"),
)
_TIFF_MAGIC = (b"II*\x00", b"MM\x00*")


def _sniff_vision_input(file_bytes: bytes) -> tuple[bytes, str]:
    """The bytes and mime a non-structured file is sent to a vision model as.

    Decided by the file's own leading bytes, never by the name or the browser's
    content type: a PNG sent as ``application/pdf`` is refused by the model
    (``media_processing_failed``), so every image upload failed while only PDFs
    were tried. A TIFF becomes a PDF (:func:`pdf_reader.tiff_to_pdf_sync`);
    anything else goes as a PDF, which is what it is. Sync: runs on a worker
    thread, because the TIFF conversion is PyMuPDF work.
    """
    for magic, mime in _IMAGE_MAGIC:
        if file_bytes.startswith(magic):
            return file_bytes, mime
    if file_bytes[:4] == b"RIFF" and file_bytes[8:12] == b"WEBP":
        return file_bytes, "image/webp"
    if file_bytes.startswith(_TIFF_MAGIC):
        converted = pdf_reader.tiff_to_pdf_sync(file_bytes)
        if converted is not None:
            return converted, "application/pdf"
    return file_bytes, "application/pdf"


def _prepare_read(file_bytes: bytes, file_key: str) -> tuple[str | None, bytes, str]:
    """`_detect_structured_format`, then `_sniff_vision_input` for anything
    unstructured. Sync, for :func:`adapter_input`'s one worker-thread hop."""
    structured_format = _detect_structured_format(file_bytes, file_key)
    if structured_format is not None:
        return structured_format, file_bytes, ""
    return None, *_sniff_vision_input(file_bytes)


async def adapter_input(config: dict, file_bytes: bytes, file_key: str) -> tuple[dict, bytes, str]:
    """The adapter config, bytes and mime type a read of ``file_bytes`` is sent with.

    A structured e-invoice (UBL / CII / Factur-X) overrides ``config`` with the
    deterministic ``einvoice`` adapter and carries its real mime. Everything
    else keeps ``config`` and goes by its own leading bytes: an image as its
    image mime, a TIFF converted to a PDF, the rest as ``application/pdf``
    (:func:`_sniff_vision_input`). Shared by :func:`run_extraction` and the
    post-deploy smoke (``scripts/smoke_extraction.py``), so the smoke sends
    what an upload sends. The probe may open a PDF, so it runs on a worker
    thread.
    """
    structured_format, read_bytes, mime_type = await asyncio.to_thread(
        _prepare_read, file_bytes, file_key
    )
    if structured_format is None:
        return config, read_bytes, mime_type
    logger.info("[extraction] Structured e-invoice detected: %s", structured_format)
    # CII/UBL standalone XML vs Factur-X PDF — pass the real mime so the
    # adapter's detect runs identically on the bytes.
    mime_type = "application/pdf" if structured_format == "facturx_pdf" else "application/xml"
    return {"program_type": "platform", "provider": "einvoice"}, file_bytes, mime_type


#: `InvoiceWarning.type` of the AI-reading pause notice (decisions §253). Listed
#: in `invoice_warnings.UPSTREAM_WARNING_TYPES` so a later warning refresh keeps it.
AI_READING_PAUSED_TYPE = "ai_reading_paused"


class _OutsideChecks:
    """What the invoice's checks need from outside, for a worker that must land
    the invoice either way (decisions §981).

    ``outside_answers.with_outside_answers`` ends in a refusal, which suits a
    person who can press Save again. A read has nobody to refuse, and it was
    paid for, so this ends in answers that say the check was not done.
    """

    def __init__(self, org_settings: dict | None) -> None:
        self.org_settings = org_settings
        self.answers = NOTHING_ASKED
        self.asked = 0
        #: An answer never settled. The invoice must land with a person.
        self.unsettled = False

    async def ready(self, db: AsyncSession, invoice: Invoice) -> bool:
        """Whether ``answers`` fit ``invoice`` as it is about to be saved.

        True: go on in this transaction. False: the transaction was rolled back
        and the questions asked with nothing open, so the caller starts again
        from its lock. Call it where ``settle`` belongs: every field set,
        nothing audited or sent.
        """
        try:
            self.answers = await settle(
                db, invoice, org_settings=self.org_settings, known=self.answers
            )
            return True
        except OutsideAnswerNeeded as needed:
            if self.asked >= OUTSIDE_ASK_ATTEMPTS:
                self.answers = unsettled_answers(needed)
                self.unsettled = True
                logger.warning("[extraction] Outside checks never settled; left for a person")
                return True
            questions = needed.questions
        await db.rollback()
        # The rollback expired the row. The task keeping this job's lease reads
        # its status off the instance (`extraction_dispatch._Progress`), so load
        # it again, then end that transaction too before anything is asked.
        await db.refresh(invoice)
        await db.commit()
        self.asked += 1
        try:
            # One at a time, so a question that cannot be put does not lose the
            # answer to the other.
            for question in (
                replace(questions, anomaly_facts=None),
                replace(questions, rate_pair=None),
            ):
                self.answers = await ask_outside(
                    question, org_settings=self.org_settings, known=self.answers
                )
        except Exception as exc:  # noqa: BLE001 — recorded on the invoice; the read is kept
            # Not even asked (the model's settings could not be read, say).
            # The next pass finds the answer still missing and lands without it.
            logger.warning("[extraction] Outside checks not asked: %s", type(exc).__name__)
            self.asked = OUTSIDE_ASK_ATTEMPTS
        return False


async def _pause_ai_reading(
    db: AsyncSession,
    invoice: Invoice,
    decision,
    *,
    actor_id: uuid.UUID | None,
    org_settings: dict | None,
    still_this_read: Callable[[], Awaitable[bool]],
) -> None:
    """Land an invoice for manual entry because AI reading is paused.

    The model is NOT called. The invoice goes back to ``new`` — the draft state
    an extraction-disabled upload is left in, inside the entry window — rather
    than ``failed``: nothing broke, and ``failed`` leads only to re-extraction,
    which would pause again. It carries a coded, localizable warning saying why
    and what to do (upgrade the plan, or raise the spending cap). Everything
    after entry — submit, approval, matching, payment — is untouched, because
    reaching a limit must never block accounts payable (§253).

    An invoice not in ``pending`` (a re-extraction the GL re-code drives on an
    already-triaged invoice) keeps its status; only the warning is added.

    ``still_this_read`` locks the row and says whether it is still the one this
    pass began on. If not, nothing is written: someone has moved it on.
    """
    from app.services.billing.ai_invoice_meter import PAUSE_SPEND_CAP_REACHED
    from app.services.invoice_warnings import refresh_warnings

    # Read before the commit: a session that expires on commit would make these
    # an async lazy-load afterwards.
    invoice_id = invoice.id
    organization_id = invoice.organization_id
    started_status = invoice.status

    if decision.reason == PAUSE_SPEND_CAP_REACHED:
        finding = warning("ai_spend_cap_reached", "warning")
    else:
        finding = warning(
            "ai_allowance_reached", "warning", included=decision.allowance.included or 0
        )
    checks = _OutsideChecks(org_settings)
    while True:
        current = await still_this_read()
        if current and checks.asked:
            # The rollback expired the row; read it again under its lock.
            await db.refresh(invoice)
            current = invoice.status == started_status
        if not current:
            await db.rollback()
            logger.warning("[extraction] Pause superseded for invoice %s", invoice_id)
            return
        kept = [w for w in (invoice.warnings or []) if w.get("type") != AI_READING_PAUSED_TYPE]
        invoice.warnings = [*kept, finding]
        if await checks.ready(db, invoice):
            break
    # The same pass an extraction-disabled upload gets, so missing-field and
    # duplicate warnings are in place for the person keying it.
    await refresh_warnings(db, invoice, org_settings=org_settings, ahead=checks.answers)

    if invoice.status == InvoiceStatus.pending:
        await transition_invoice(
            db,
            invoice,
            InvoiceStatus.new,
            actor_id=actor_id,
            action_name="invoice.ai_reading_paused",
            details={"reason": decision.reason, "ai_reads_used": decision.used},
        )
    logger.info(
        "[extraction] AI reading paused for invoice %s (%s); left for manual entry",
        invoice_id,
        decision.reason,
    )
    await db.commit()

    # A pause can be the first time this org has hit the threshold behind it —
    # an admin lowering the cap below this month's usage, say — so the notice
    # check runs here too. Best-effort, after the commit.
    try:
        from app.services.billing.ai_usage_notices import send_due_ai_usage_notices

        await send_due_ai_usage_notices(db, organization_id=organization_id)
    except Exception as exc:  # noqa: BLE001 — never fails the pause; class only
        logger.warning("[extraction] AI usage notice check failed: %s", exc.__class__.__name__)


#: Why a read was not applied to an invoice (the audit row's ``reason``): it
#: has a payment row, in any status (decisions §853).
EXTRACTION_SKIPPED_INVOICE_HAS_PAYMENT = "invoice_has_payment"


async def _has_payment_row(db: AsyncSession, invoice_id: uuid.UUID) -> bool:
    """Whether any payment row, in any status (a voided one included), names
    this invoice. The same question `services/paid_invoice_freeze.refuse_recode_with_payments`
    asks of the edit form (decisions §849)."""
    from app.models.payment import Payment

    return (
        await db.execute(sa_select(Payment.id).where(Payment.invoice_id == invoice_id).limit(1))
    ).first() is not None


async def _leave_paid_invoice_unread(
    db: AsyncSession, invoice: Invoice, *, actor_id: uuid.UUID | None
) -> None:
    """Refuse to read an invoice that has a payment row (decisions §853).

    The model is NOT called and nothing the document says is written: the
    amounts, lines and currency stay the ones the payment was made against. An
    invoice in ``pending`` goes on to ``ready_for_review`` with the figures it
    already has, so a person decides on them; it is never left in ``pending``.
    Any other status (a direct call) keeps its status. Either way one audit
    row, ``invoice.extraction_skipped``, names the reason.

    The caller decides under the row lock :func:`_still_this_read` takes, and
    calls this only when the pass is still the read it started and the payment
    row was found under that lock. The status is re-read here under the same
    lock: a direct call's in-memory row may be older than the stored one.

    Today no door reaches this: every payment needs an approval, and the engine
    refuses ``→ pending`` for an invoice that was ever approved (§374). This is
    the worker's own guard, so a future door, or a row whose approval was never
    stamped, cannot apply a read over a payment.
    """
    details = {"reason": EXTRACTION_SKIPPED_INVOICE_HAS_PAYMENT}
    await db.refresh(invoice, attribute_names=["status"])
    if invoice.status == InvoiceStatus.pending:
        await transition_invoice(
            db,
            invoice,
            InvoiceStatus.ready_for_review,
            actor_id=actor_id,
            action_name="invoice.extraction_skipped",
            details=details,
        )
        instance = await get_workflow_instance(db, invoice.id)
        if instance:
            await advance_workflow(db, instance, "review", action="extraction_skipped")
    else:
        from app.services.audit_dispatch import dispatch_audit

        await dispatch_audit(
            db,
            correlation_id=invoice.correlation_id,
            organization_id=invoice.organization_id,
            actor_id=actor_id,
            action="invoice.extraction_skipped",
            entity_type="invoice",
            entity_id=invoice.id,
            details={**details, "status": invoice.status.value},
        )
    logger.info("[extraction] Invoice %s has a payment row; read not applied", invoice.id)
    await db.commit()


#: Why an extraction pass that WOULD have auto-approved landed at review. The
#: code rides the `invoice.extraction_completed` audit row's details as
#: ``auto_approve_suppressed``, so a reviewer (and the touchless-rate reader)
#: can tell "the gates didn't fire" from "the gates fired and a person was
#: required anyway". `invoice_warnings.UNATTENDED_APPROVAL_PO_HOLD_*` join them
#: when a PO-match hold stops the approval (decisions §425).
AUTO_APPROVE_SUPPRESSED_BY_CALLER = "requested_by_caller"
AUTO_APPROVE_SUPPRESSED_SEGREGATION_ACTORS = "segregation_actors"
AUTO_APPROVE_SUPPRESSED_UPLOADED_BY_ANOTHER_USER = "uploaded_by_another_user"
AUTO_APPROVE_SUPPRESSED_DOCUMENT_REPLACED = "document_replaced_during_read"
#: ``drop_itemised_shipping`` corrected the read's header shipping (issue #804):
#: a person confirms the figures before it is approved.
AUTO_APPROVE_SUPPRESSED_ITEMISED_SHIPPING = "itemised_shipping_dropped"
#: The invoice's workflow was created after it was
#: (``workflow_engine.CREATED_LATE_KEY``, decisions §891).
AUTO_APPROVE_SUPPRESSED_WORKFLOW_CREATED_LATE = "workflow_created_late"
#: An admin replaced the invoice's own steps and they do not apply again
#: (``approval_steps_repair.steps_were_replaced``, decisions §945).
AUTO_APPROVE_SUPPRESSED_STEPS_REPLACED = "approval_steps_replaced"
#: The exchange rate or the anomaly check never settled (:class:`_OutsideChecks`,
#: decisions §981): a check nobody finished never ends in an unattended approval.
AUTO_APPROVE_SUPPRESSED_CHECKS_UNSETTLED = "outside_checks_unsettled"


async def _locked_auto_approve_suppression(
    db: AsyncSession,
    invoice_id: uuid.UUID,
    *,
    actor_id: uuid.UUID | None,
    read_file_key: str | None,
) -> str | None:
    """:func:`auto_approve_suppression` over the row as it stands under
    ``FOR UPDATE``, plus "the file was replaced after this pass read it".

    Columns only, so the session's in-memory invoice — already carrying the
    extracted fields — is not refreshed over. A row that has vanished keeps
    the caller's earlier answer (it cannot be approved anyway).
    """
    row = (
        await db.execute(
            sa_select(Invoice.uploaded_by_id, Invoice.segregation_actor_ids, Invoice.file_key)
            .where(Invoice.id == invoice_id)
            .with_for_update()
        )
    ).one_or_none()
    if row is None:
        return None
    reason = auto_approve_suppression(row, actor_id=actor_id)
    if reason is None and row.file_key != read_file_key:
        return AUTO_APPROVE_SUPPRESSED_DOCUMENT_REPLACED
    return reason


def auto_approve_suppression(
    invoice: Invoice,
    *,
    actor_id: uuid.UUID | None,
    requested: bool = False,
) -> str | None:
    """Why this extraction pass may not end in an unattended approval, or ``None``.

    An auto-approve is the org's policy approving a document on behalf of
    whoever had it read. That is only sound when the document came from no
    employee at all (email intake, PEPPOL, the supplier portal — no uploader,
    empty set) or from the very person asking for the read, and no other
    employee has since shaped it. Otherwise someone chose the document who is
    not the one accountable for reading it, and the policy approval would give
    them an approval no human signed. Three checks, in order:

    ``requested``
        The dispatcher asked for it (`run_extraction`'s
        ``suppress_auto_approve``): an entry-only caller, or a supplier's
        resubmission of a rejected invoice. Kept first so its code is the one
        recorded when several apply.
    ``segregation_actor_ids`` non-empty
        Someone segregation names beyond the uploader shaped this payable — an
        entry-only clerk who edited, attached, replaced or removed the file, or
        re-extracted it (``api/invoice_entry.stamp_entry_editor``); a recurring
        template's author and material editors; an inter-company mirror's
        source set. The set is the list of people who must not approve this
        payable, and an approval at their colleague's click on a document they
        chose is them approving it. Unconditional — the triggering actor being
        in the set is the same case, not an exception.
    ``uploaded_by_id`` set and not ``actor_id``
        Another employee supplied the document. A clerk's own upload is
        suppressed at dispatch, but a clerk who then REPLACES the file on their
        own upload is not stamped (they are already the uploader), so without
        this a manager's re-extract approved the clerk's swap with no second
        look. Read without the uploader's role on purpose: the role can change
        after the fact, and the extraction worker holds no control-plane
        session. A manager re-reading another manager's upload lands at review
        too — the conservative cost of not looking roles up, and a human
        review rather than a refusal.

    Approval on ``POST /invoices/{id}/complete`` is not routed through here:
    there the caller acts on figures in front of them, and
    ``approval_chain.violates_segregation`` already refuses the floor to a
    caller who is implicated. Pure; reads with ``getattr`` so a partial test
    double still answers.
    """
    if requested:
        return AUTO_APPROVE_SUPPRESSED_BY_CALLER
    if getattr(invoice, "segregation_actor_ids", None):
        return AUTO_APPROVE_SUPPRESSED_SEGREGATION_ACTORS
    uploader = getattr(invoice, "uploaded_by_id", None)
    if uploader is not None and (actor_id is None or str(uploader) != str(actor_id)):
        return AUTO_APPROVE_SUPPRESSED_UPLOADED_BY_ANOTHER_USER
    return None


def decide_auto_approve(
    ext_cfg: dict,
    approval_cfg: dict,
    *,
    overall_confidence: float,
    amount,
    aggregate_amount=None,
) -> bool:
    """Decide whether an extracted invoice may auto-approve, skipping human review.

    Two independent triggers (either fires it):
      1. Confidence — ``auto_approve_enabled`` and ``overall_confidence`` clears
         ``auto_approve_threshold`` (default 0.95). A score outside 0..1 counts
         as 0 — see the guard below.
      2. Amount floor — ``auto_approve_below`` set and the invoice amount is
         strictly below it (the "skip review for small invoices" rule).

    But a triggered auto-approve is REVOKED when the invoice would trip the same
    money-control gates a human approval enforces
    (``services/review._enforce_approval_thresholds``):
      * ``max_invoice_amount`` — a hard reject; an over-max invoice must never
        auto-approve.
      * ``require_cfo_above`` — demands a CFO; the ``system (auto-approve)`` actor
        is not a CFO.
    When either gate would trip, the invoice falls back to human review rather
    than auto-approving past the control. An amount of zero or less — no amount
    was read — never auto-approves on either trigger. Amount is compared with ``Decimal`` so
    a boundary value isn't misjudged by a float cast. Pure — no IO.

    ``aggregate_amount`` is what those two gates are measured against: this
    invoice's amount PLUS the same vendor's other recent invoices
    in every currency (``services/structuring.structuring_gate_amount``), which is exactly what the
    human path compares. Evaluating them on this invoice alone left the
    structuring bypass wide open on the *unattended* path — split one payable
    into several under-threshold invoices and each auto-approves past the
    max-amount cap and the CFO gate with no human ever seeing it, which is
    strictly worse than the human hole the guard was added to close. The caller
    computes it (it holds the session); ``None`` falls back to ``amount``, so a
    call site with no vendor link or with structuring disabled keeps the
    single-invoice comparison.

    ``auto_approve_below`` deliberately stays on the SINGLE invoice amount: it is
    a "this document is too small to be worth a human's time" rule, not a spend
    control. Aggregating it would make the floor stop firing for any frequent
    vendor — turning a convenience knob into a second, silent threshold.

    ``amount`` and ``aggregate_amount`` are ``approval_chain.GateAmount``s from
    ``approval_chain.reporting_gate_amount`` — the figure expressed in the org's
    REPORTING currency, which is what all three thresholds here are denominated
    in. A ¥100,000 invoice must not be read as 100,000 of that currency. When a
    ``GateAmount`` reports ``expressible=False`` the amount could not be put
    into it, and every comparison fails **closed**: the floor does not fire, and
    the CFO / max gates do (via ``approval_chain._money_gate_applies``) — both
    directions send the invoice to a human. A bare number is still accepted and
    means "already in the gate currency", the correct reading for a
    single-currency tenant and what every pre-existing caller meant.
    """
    from app.services.approval_chain import (
        UnreadableApprovalStep,
        _coerce_gate_amount,
        refuse_unreadable_step,
    )

    amount_gate = _coerce_gate_amount(amount)
    gate_amount = amount_gate if aggregate_amount is None else _coerce_gate_amount(aggregate_amount)

    # No amount was read — nothing here for a policy to approve. An extraction
    # that leaves the amount at the upload's 0 placeholder (an unparseable
    # token, or a currency the document contradicts — `_apply_extraction`)
    # raises `missing_amount`, but that warning is not an input to this pure
    # gate, and without this a 0 sails under any `auto_approve_below` floor and
    # past every max / CFO cap. Same `<= 0` rule as the `missing_amount`
    # warning in `invoice_warnings.refresh_warnings` (`decisions.md` §308).
    if amount_gate.amount <= 0:
        return False

    # A step that does not say who decides is nobody's to skip: the approval
    # itself refuses it (`review._identity_gates`, decisions §885).
    try:
        refuse_unreadable_step(approval_cfg)
    except UnreadableApprovalStep:
        return False

    # A confidence outside 0..1 is not evidence of anything — it is an adapter
    # reporting on a scale we didn't ask for. Treating it as "very confident" is
    # how a model answering `3` where the contract says `0.5` averages its way
    # past the threshold and auto-approves an invoice nobody looked at. Adapters
    # normalise their own fields (`extraction_adapters.base.coerce_confidence`);
    # this is the gate's own guard, so a future adapter computing its overall
    # score some other way still can't trip it.
    confidence = overall_confidence if 0.0 <= overall_confidence <= 1.0 else 0.0

    # Every threshold below is read through `approval_chain`'s fail-CLOSED
    # parsers. `steps_config` is a JSONB blob and `POST /api/workflows/import`
    # accepts it free-form, so any of these can arrive non-numeric; a bare
    # `Decimal(str(...))` / a `>=` against a string raised out of this pure
    # function and landed the invoice in `failed`. Unusable here always means
    # "don't auto-approve" — the direction that sends the invoice to a human.
    from app.services.approval_chain import (
        cfo_gate_applies,
        finite_money_threshold,
        max_amount_gate_applies,
    )

    auto_approved = False
    confidence_threshold = _confidence_threshold(ext_cfg.get("auto_approve_threshold", 0.95))
    if (
        ext_cfg.get("auto_approve_enabled")
        and confidence_threshold is not None
        and confidence >= confidence_threshold
    ):
        auto_approved = True

    # An unusable floor is NOT a floor — it must not trigger auto-approve, and it
    # must not raise. (`finite_money_threshold` returns None for unset too, so
    # "no floor configured" and "floor misconfigured" converge on the same safe
    # behaviour: this trigger simply doesn't fire.)
    auto_below = finite_money_threshold(approval_cfg.get("auto_approve_below"))
    if auto_below is not None and not amount_gate.expressible:
        # A floor IS configured, but this invoice can't be expressed in the
        # currency the floor is denominated in. Comparing the bare numbers is
        # how a ¥1,000,000 invoice slips under a 5,000 floor. Fail closed: the
        # floor trigger doesn't fire and a human reviews it. (The CFO / max
        # gates below fail closed on the same condition, in the opposite
        # direction — they FIRE — because that is what sends the invoice to a
        # human there.)
        logger.warning(
            "[extraction] auto_approve_below is set but the invoice amount could not be "
            "expressed in %s; the amount floor does not apply (fail-closed, human review)",
            amount_gate.currency or "the org's reporting currency",
        )
    elif auto_below is not None and amount_gate.amount < auto_below:
        auto_approved = True

    if not auto_approved:
        return False

    # `cfo_gate_applies` / `max_amount_gate_applies` are the shared fail-CLOSED
    # threshold parses: a malformed `require_cfo_above` or `max_invoice_amount`
    # counts as gate-tripped, so a settings typo revokes auto-approve into human
    # review rather than raising (which would land the invoice in `failed`) or
    # slipping a gated amount past review.
    needs_cfo = cfo_gate_applies(approval_cfg.get("require_cfo_above"), gate_amount)
    exceeds_max = max_amount_gate_applies(approval_cfg.get("max_invoice_amount"), gate_amount)
    if exceeds_max or needs_cfo:
        return False
    return True


def _confidence_threshold(raw) -> float | None:
    """The extraction confidence bar as a usable float in ``0..1``, or ``None``.

    ``None`` means the configured value can't gate anything — unset, non-numeric
    (``0.99 >= "high"`` is a `TypeError`, not a decision), NaN, or outside the
    0..1 the score itself is normalised into. Callers treat that as "the
    confidence trigger does not fire", so a misconfigured bar sends the invoice
    to a human instead of raising or auto-approving on a comparison nobody
    meant."""
    if isinstance(raw, bool) or raw is None:
        return None
    try:
        value = float(raw)
    except (TypeError, ValueError):
        logger.error(
            "[extraction] auto_approve_threshold is not a number (%r); the confidence "
            "auto-approve trigger is disabled for this workflow (fail-closed)",
            raw,
        )
        return None
    if not (0.0 <= value <= 1.0):
        logger.error(
            "[extraction] auto_approve_threshold %r is outside 0..1; the confidence "
            "auto-approve trigger is disabled for this workflow (fail-closed)",
            raw,
        )
        return None
    return value


async def resolve_gate_aggregate(
    db: AsyncSession,
    invoice: Invoice,
    *,
    org_settings: dict | None,
) -> GateAmount:
    """The ``approval_chain.GateAmount`` the money-control gates are measured
    against for ``invoice``, in the org's reporting currency.

    ``invoice.amount`` plus the same vendor's other recent spend in EVERY
    currency, each at its own locked rate — exactly the aggregate
    ``review._enforce_approval_thresholds`` compares
    (``structuring.structuring_gate_amount``). Falls back to the bare amount
    when the invoice has no vendor link or currency, or the org disabled
    ``structuring_enabled``. Never raises: the aggregate hardens a control, so
    a lookup failure must degrade to the single-invoice comparison (still
    gated) rather than break extraction.
    """
    from app.services.approval_chain import reporting_gate_amount

    amount = Decimal(str(invoice.amount or 0))
    single = reporting_gate_amount(invoice, amount=amount, org_settings=org_settings)
    vendor_id = getattr(invoice, "vendor_id", None)
    if vendor_id is None:
        return single

    from app.services.structuring import get_structuring_config, structuring_gate_amount

    cfg = get_structuring_config(org_settings)
    if not cfg["enabled"]:
        return single
    # A code-less invoice cannot be expressed in the gate currency; its
    # auto-approve gates fail closed on the unknown currency regardless
    # (`currency_conversion.reporting_amount_at_locked_rate`, decisions §466).
    from app.services.payment_runs import payable_currency_code

    if payable_currency_code(getattr(invoice, "currency", None)) is None:
        return single
    try:
        aggregate = await structuring_gate_amount(
            db,
            invoice,
            amount=amount,
            window_days=cfg["window_days"],
            org_settings=org_settings,
        )
    except Exception:  # noqa: BLE001 — degrade to the single-invoice gate, never break
        logger.warning(
            "[extraction] structuring aggregate lookup failed for invoice %s; "
            "auto-approve gates fall back to the single-invoice amount",
            invoice.id,
        )
        return single
    return aggregate.gate


@dataclass
class InvoiceGlChart:
    """The chart of accounts an automated GL code is judged against for one
    invoice: shared accounts (``entity_id`` NULL) ∪ the invoice's own entity.

    ``catalog`` is the prompt hint (empty when the chart has no active account);
    :meth:`refused` is the one rule for whether an automated code may land —
    used by full extraction and by the GL-only AI re-code alike."""

    organization_id: uuid.UUID
    entity_id: uuid.UUID | None
    codes: set[str]
    catalog: str
    _ownership: object | None = None

    async def refused(self, db: AsyncSession, code: str) -> bool:
        """Whether an automated GL code may NOT land on this invoice.

        With an active chart, anything outside it (unknown, retired, or
        another entity's). With none, only a code that belongs to ANOTHER
        entity's chart — never right for this invoice whether or not its own
        chart has been synced yet (decisions §194/§199). That branch reads the
        tenant's whole chart ownership once, lazily: the vendor-prior overlay
        lands a code only after the document's own codes were judged, so the
        codes cannot be listed up front.
        """
        if self.codes:
            return code not in self.codes
        if self._ownership is None:
            from app.services.gl_chart import load_chart_ownership

            self._ownership = await load_chart_ownership(db, self.organization_id, None)
        return self._ownership.belongs_elsewhere(code, self.entity_id)


async def load_invoice_gl_chart(
    db: AsyncSession, organization_id: uuid.UUID, entity_id: uuid.UUID | None
) -> InvoiceGlChart:
    """Load the invoice's effective chart (see :class:`InvoiceGlChart`). A
    single-entity tenant has all accounts shared or under the one entity, so
    the scoping is a no-op there (docs/multi-entity.md § Chart of accounts)."""
    from sqlalchemy import or_

    from app.models.gl_account import GLAccount

    gl_accounts = (
        (
            await db.execute(
                sa_select(GLAccount)
                .where(
                    GLAccount.organization_id == organization_id,
                    GLAccount.is_active == True,  # noqa: E712
                    or_(GLAccount.entity_id == entity_id, GLAccount.entity_id.is_(None)),
                )
                .order_by(GLAccount.code)
            )
        )
        .scalars()
        .all()
    )
    catalog = "\n".join(
        f"{gl.code} \u2014 {gl.name}" + (f" [{gl.account_type}]" if gl.account_type else "")
        for gl in gl_accounts
    )
    return InvoiceGlChart(
        organization_id=organization_id,
        entity_id=entity_id,
        codes={gl.code for gl in gl_accounts},
        catalog=catalog,
    )


class _ReadSuperseded(Exception):
    """This pass's row is no longer the read it started (:func:`_still_this_read`)."""

    def __init__(self, provider: str | None) -> None:
        super().__init__("extraction read superseded")
        self.provider = provider


async def _still_this_read(
    db: AsyncSession,
    invoice_id: uuid.UUID,
    pending_since: datetime | None,
    *,
    started_pending: bool,
    draft_version: str | None = None,
) -> bool:
    """Whether the row is still the read this pass started, read under
    ``FOR UPDATE`` (columns only, so the in-memory row is not refreshed).

    A pass that began on a `pending` row is superseded once that row has left
    `pending` (the reaper failed it, and a person may have keyed it in since,
    decisions §697) or re-entered it for a newer read (a later
    ``pending_since``): a late answer must overwrite neither. A pass that
    began on a draft (``draft_version``) is superseded once the row has left
    ``new`` or its content is no longer the version the read was asked for:
    someone corrected it, and what they wrote stands (decisions §953). A pass
    started on any other status (a direct call) and a vanished row keep the
    earlier behaviour.

    The row is locked for every starting status, so what the caller decides
    next (the payment-row check, decisions §853) holds until it commits.
    """
    row = (
        await db.execute(
            sa_select(Invoice.status, Invoice.pending_since)
            .where(Invoice.id == invoice_id)
            .with_for_update()
        )
    ).one_or_none()
    if row is None:
        return True
    if draft_version is not None:
        return (
            row.status == InvoiceStatus.new
            and await read_draft_version(db, invoice_id) == draft_version
        )
    if not started_pending:
        return True
    status = row.status
    if isinstance(status, str) and status != InvoiceStatus.pending.value:
        return False
    if isinstance(status, InvoiceStatus) and status is not InvoiceStatus.pending:
        return False
    since = row.pending_since
    both_known = isinstance(since, datetime) and isinstance(pending_since, datetime)
    return not (both_known and since != pending_since)


async def _record_superseded_usage(
    db: AsyncSession,
    invoice_id: uuid.UUID,
    organization_id: uuid.UUID,
    org_settings: dict | None,
    provider: str | None,
    token_usage,
    *,
    success: bool = True,
) -> None:
    """The billing meter row for a read whose result was not applied: the
    provider was still called. Best-effort, like the failure path's."""
    try:
        config = await _resolve_extraction_config(
            org_settings, organization_id=organization_id, announce=False
        )
        db.add(
            ExtractionUsage(
                invoice_id=invoice_id,
                provider=provider or config.get("provider", "unknown"),
                program_type=config.get("program_type", "platform"),
                period=datetime.now(UTC).strftime("%Y-%m"),
                success=success,
                organization_id=organization_id,
                **(token_usage.as_columns() if token_usage else {}),
            )
        )
        await db.commit()
    except Exception as exc:  # noqa: BLE001 — the meter must not fail the worker
        logger.warning("[extraction] Superseded-read usage not recorded: %s", type(exc).__name__)
        await db.rollback()


async def run_extraction(
    db: AsyncSession,
    invoice: Invoice,
    *,
    actor_id: uuid.UUID | None = None,
    org_settings: dict | None = None,
    skip_vendor_match: bool = False,
    suppress_auto_approve: bool = False,
    land_in_draft: bool = False,
    draft_version: str | None = None,
) -> None:
    """Extract invoice fields from the uploaded file and update the invoice.

    This is called as a background task after file upload.

    The ``ExtractionUsage`` billing meter is written through the TENANT session:
    ``extraction_usage`` is not in ``tenant_provisioning.CONTROL_TABLES``, no
    migration creates it in the control plane, and ``services/billing``'s
    ``rollup_usage`` reads it from the tenant DB — the same place the sibling
    meter ``card_rebates`` lives.

    Both keyword flags default to ``False`` — i.e. to the unchanged ingest
    behaviour — and exist for RE-extraction of an invoice that has already been
    triaged once (today: the supplier-portal resubmit of a rejected invoice,
    ``POST /api/portal/invoices/{id}/resubmit``):

    ``skip_vendor_match``
        Keep the payee the invoice is already bound to instead of re-resolving
        it from the corrected document. ``vendor_matching.match_and_link_vendor``
        is a fuzzy matcher: run again over a re-typed vendor name it can land
        ``Invoice.vendor_id`` on a DIFFERENT supplier, which (a) drops the
        invoice out of the ``vendor_id ==``-scoped supplier-portal list, so the
        vendor loses sight of their own resubmission, and (b) silently re-points
        the payee whose ``Vendor.bank_details`` the payment run reads. Also
        pins ``vendor_name``, because that is the field ``PATCH /api/invoices/{id}``
        re-resolves a stale link from — leaving it rewritten would just move the
        re-link to the reviewer's next save.

    ``suppress_auto_approve``
        Never auto-approve out of this pass. A resubmission is a document a human
        already REJECTED; letting the unattended confidence / small-amount gates
        approve the replacement would let a supplier launder a rejected invoice
        past the reviewer who rejected it. The invoice lands at
        ``ready_for_review`` and a human decides again. Also set when an
        entry-only caller (an AP clerk, ``api/invoice_entry.py``) uploads or
        re-extracts: they chose the document and cannot approve, so an
        unattended approval of it would have no second person in it. The flag
        is not the only suppression: :func:`auto_approve_suppression` also
        reads the row, so a manager's read of a document a clerk uploaded or
        swapped in lands at review without any caller asking.

    ``land_in_draft``
        End the read at ``new`` (draft) rather than ``ready_for_review``. Set
        by the upload and re-extract doors for an entry-only caller (an AP
        clerk, ``api/invoice_entry.is_entry_only``): ``ready_for_review`` is
        outside their entry window, so landing there left them unable to fix a
        mis-read vendor, amount, PO or GL code. At ``new`` they correct it and
        press "Submit for review" (``POST /invoices/{id}/complete``), the
        deliberate end of entry. Implies ``suppress_auto_approve``. Decided at
        dispatch from the caller's roles, like the suppression: the worker
        holds no control-plane session (decisions §667).

    ``draft_version``
        For an invoice read while still ``new`` (inbound PEPPOL): the content
        this read was asked for (``services/draft_version``), recorded when it
        was queued. A draft changed since is left as it is. Without it, the
        version is taken when the read begins.
    """
    # A draft is never approved: the clerk's read implies the suppression.
    suppress_auto_approve = suppress_auto_approve or land_in_draft
    # Cache IDs before try block — after rollback, invoice attrs may be expired
    invoice_id = invoice.id
    invoice_org_id = invoice.organization_id
    invoice_entity_id = invoice.entity_id
    # The payee this invoice is already bound to, captured before the extracted
    # fields land on the row (see `skip_vendor_match` above).
    preserved_vendor_id = invoice.vendor_id
    preserved_vendor_name = invoice.vendor_name
    preserved_vendor_name_origin = invoice.vendor_name_origin
    # The currency before this read: a read that re-codes the invoice re-rounds
    # every line it keeps onto the new grid (below the vendor priors).
    currency_before = invoice.currency
    # Who supplied and shaped the document, read before anything below can
    # expire the row (see `auto_approve_suppression`).
    suppression_reason = auto_approve_suppression(
        invoice, actor_id=actor_id, requested=suppress_auto_approve
    )
    # The document this pass downloads; compared under the lock before any
    # approval (`_locked_auto_approve_suppression`).
    read_file_key = invoice.file_key
    # Which read this is: the reaper can give up on a slow read (`pending →
    # failed`) without stopping it, and a person may then key the bill by hand
    # (`failed → new`, decisions §697). The pass writes nothing unless the row
    # is still `pending` from this same entry into it (`_still_this_read`).
    read_pending_since = getattr(invoice, "pending_since", None)
    read_started_status = invoice.status
    read_started_pending = read_started_status == InvoiceStatus.pending
    # The provider's token usage for this attempt, once the adapter has
    # answered. Held outside the `try` so the FAILURE meter row can carry it
    # too: a refused or unparseable read was still billed by the provider.
    token_usage = None

    try:
        if draft_version is None and invoice.status == InvoiceStatus.new:
            draft_version = await read_draft_version(db, invoice_id)
        # Locks the row, so it opens every transaction that writes the invoice.
        still_this_read = functools.partial(
            _still_this_read,
            db,
            invoice_id,
            read_pending_since,
            started_pending=read_started_pending,
            draft_version=draft_version,
        )

        # An invoice with a payment row, a voided one included, is never read
        # again: the payment records what was sent against these figures, and
        # a read would rewrite the amounts, lines and currency it paid
        # (decisions §849, §853). Asked before the provider is called, so
        # nothing is spent on a read that could not be applied; the answer is
        # only a hint until it is asked again under the row lock, and a pass
        # that is no longer this read does nothing at all.
        if await _has_payment_row(db, invoice_id):
            if not await still_this_read():
                await db.rollback()
                logger.warning(
                    "[extraction] Read superseded for invoice %s before it began", invoice_id
                )
                return
            if await _has_payment_row(db, invoice_id):
                await _leave_paid_invoice_unread(db, invoice, actor_id=actor_id)
                return
            # Payment rows are never deleted, so this is unreachable today;
            # release the lock rather than hold it across the provider call.
            await db.commit()

        config = await _resolve_extraction_config(org_settings, organization_id=invoice_org_id)

        # `get_extraction_adapter` imports (and therefore registers) every
        # built-in adapter itself, and RAISES `UnknownExtractionProviderError`
        # on a provider name it has no adapter for rather than substituting the
        # fixture-producing `mock` — see `decisions.md` §29. Here that travels
        # the normal failure path below: the invoice lands in `failed` with an
        # `extraction_failed` exception, which is exactly what a config error
        # should look like to a reviewer.
        from app.services.extraction_adapters import get_extraction_adapter

        adapter = get_extraction_adapter(config)
        logger.info("[extraction] Using adapter: %s", adapter.provider_name)

        # Fetch file bytes from S3/MinIO directly (authenticated). boto3 is
        # blocking; `_get_object` runs it in a worker thread so the dispatcher's
        # loop keeps draining while a large file downloads.
        from app.config import settings as app_settings
        from app.services.storage import _get_object

        file_key = invoice.file_key or ""
        logger.info(
            "[extraction] Fetching file from S3: bucket=%s, key=%s",
            app_settings.s3_bucket,
            file_key,
        )
        file_bytes, _file_content_type = await _get_object(file_key)
        logger.info("[extraction] File fetched: %s bytes", len(file_bytes))

        # Structured e-invoice auto-detect (pure, no network). A UBL / CII /
        # Factur-X file is routed to the deterministic `einvoice` adapter,
        # overriding the org's configured vision adapter. Everything else
        # (incl. plain scanned PDFs) falls through unchanged. This is the one
        # detect site every ingress (upload + email-intake) reaches. The probe
        # opens a PDF (Factur-X attachment sniff), so it runs on a worker thread.
        config, file_bytes, extract_mime_type = await adapter_input(config, file_bytes, file_key)

        # AI-read allowance gate (decisions §253) — BEFORE the model is called,
        # so a paused org never spends a read. Only a billable read (platform
        # key + a paid provider) can be refused: BYOK, a structured e-invoice
        # (`einvoice` above), `mock` and `ollama` pass straight through, and a
        # re-read of an invoice already counted this month is always allowed.
        from app.services.billing.ai_invoice_meter import check_ai_read

        decision = await check_ai_read(
            db,
            organization_id=invoice_org_id,
            invoice_id=invoice_id,
            program_type=config.get("program_type"),
            provider=config.get("provider"),
        )
        if not decision.allowed:
            await _pause_ai_reading(
                db,
                invoice,
                decision,
                actor_id=actor_id,
                org_settings=org_settings,
                still_this_read=still_this_read,
            )
            return

        # RAG: embed the invoice text and fetch similar past extractions to
        # prime the adapter. No-op when rag_enabled=False, text layer empty,
        # or the tenant has no embeddings yet.
        from app.services.rag import (
            build_few_shot_prompt,
            embed_query,
            neighbors_to_metadata,
            read_invoice_text,
            retrieve_similar,
        )

        # Hand the connection back before the providers are called (embeddings
        # here, the model below): the reads above opened a transaction, and it
        # would otherwise sit idle for as long as they take to answer. Local
        # mode renews the job's lease on that connection (decisions §953).
        await db.commit()
        invoice_text = await read_invoice_text(file_bytes)
        # One vector for the examples below and the duplicate search, which runs
        # under the invoice's row lock and must not wait on a provider there.
        text_vector = await embed_query(invoice_text)
        neighbors = await retrieve_similar(
            db, invoice_text, exclude_invoice_id=invoice_id, vector=text_vector
        )
        if neighbors:
            config["few_shot_prompt"] = build_few_shot_prompt(neighbors)
            logger.info("[extraction] RAG: %s neighbors injected as few-shot", len(neighbors))

        # GL catalog: inject org-specific chart of accounts so the AI
        # uses real codes instead of the hardcoded default list.
        gl_chart = await load_invoice_gl_chart(db, invoice_org_id, invoice_entity_id)
        gl_code_refused = functools.partial(gl_chart.refused, db)
        if gl_chart.catalog:
            config["gl_account_catalog"] = gl_chart.catalog
            logger.info("[extraction] GL catalog: %s accounts injected", len(gl_chart.codes))

        # Build a fresh adapter now that config is fully populated.
        adapter = get_extraction_adapter(config)
        # No transaction is held while the model answers.
        await db.commit()

        result = await adapter.extract(
            file_bytes=file_bytes,
            file_key=file_key,
            mime_type=extract_mime_type,
        )
        token_usage = result.usage

        if not result.success:
            # Don't log result.error: adapters build it from the raw provider
            # exception / response body (see extraction_adapters/*), which can
            # echo request/response content (PII). The provider name is enough
            # for triage; the structured failure lands on the exception record.
            logger.warning("[extraction] Adapter %s returned failure", adapter.provider_name)
            raise ExtractionReadFailed(result.error or "Extraction failed", result.reason)

        logger.info(
            "[extraction] Success! Confidence: %s, vendor: %s",
            result.overall_confidence,
            result.vendor_name.value,
        )

        # Which separator this document treats as the decimal point — resolved
        # ONCE across every money token the model returned, so the header and
        # the line items can't be read under different rules (`decisions.md` §27).
        amount_convention = extraction_amount_convention(result)

        # A delivery charge printed as a line item is already in the subtotal;
        # a header shipping that repeats it is dropped before anything reads it
        # (the invoice row, the self-correction pass), so it is not counted twice.
        # Never silently: the self-correction pass below raises the warning and
        # docks the confidences, and the read is kept from auto-approving.
        itemised_shipping = drop_itemised_shipping(result, amount_convention)
        if itemised_shipping is not None and suppression_reason is None:
            suppression_reason = AUTO_APPROVE_SUPPRESSED_ITEMISED_SHIPPING

        # Self-correction pass — verify arithmetic, date ordering, line-item
        # math. Lowers confidence on suspect fields and names the violations.
        # Before the loop below: it docks `result` in place, so it runs once.
        from app.models.money_grid import round_money_on
        from app.models.vendor import Vendor as _Vendor
        from app.services.extraction_self_correction import run_self_correction
        from app.services.vendor_matching import match_and_link_vendor
        from app.services.vendor_priors import apply_priors_to_invoice

        correction_report = await run_self_correction(
            result, org_settings, itemised_shipping=itemised_shipping
        )

        # Put the read on the invoice, then compare what its checks need from
        # outside (an exchange rate, the anomaly model's answer) with the
        # invoice as it now stands. An answer that is missing rolls all of this
        # back, is asked for with no lock and no transaction, and the SAME
        # `result` is applied again: the document is never read, or billed,
        # twice (decisions §981). Until the loop ends nothing is audited or sent.
        checks = _OutsideChecks(org_settings)
        while True:
            if not await still_this_read():
                raise _ReadSuperseded(result.provider)
            if checks.asked:
                # A later pass: the rollback expired the row, so it is read again
                # under its lock. An invoice of any other starting status
                # (`_still_this_read` asks nothing about those) that was moved while
                # the answer was awaited is not this pass's to write.
                await db.refresh(invoice)
                if invoice.status != read_started_status:
                    raise _ReadSuperseded(result.provider)
                currency_before = invoice.currency

            # Asked again under the lock just taken: a payment row written while
            # the model was reading still keeps the read off the invoice (§853).
            # The provider billed the call, so the meter row is kept.
            if await _has_payment_row(db, invoice_id):
                await _leave_paid_invoice_unread(db, invoice, actor_id=actor_id)
                await _record_superseded_usage(
                    db, invoice_id, invoice_org_id, org_settings, result.provider, token_usage
                )
                return

            # Apply extracted fields to invoice.
            _apply_extraction(invoice, result, amount_convention, org_settings=org_settings)

            # A read that ran supersedes an earlier pause notice. `refresh_warnings`
            # carries `ai_reading_paused` forward as an upstream type, so nothing
            # else would ever clear it.
            if invoice.warnings:
                invoice.warnings = [
                    w for w in invoice.warnings if w.get("type") != AI_READING_PAUSED_TYPE
                ] or None

            if skip_vendor_match:
                # Restore the bound payee's identity immediately: `_apply_extraction`
                # writes `vendor_name` straight off the document, and that field is
                # what `PATCH /api/invoices/{id}` re-resolves a stale vendor link
                # from. Pinning it here is what makes preserving `vendor_id` below
                # actually hold — otherwise the re-link just happens on the
                # reviewer's next save. Everything else the document says (numbers,
                # dates, money, line items) is re-read, which is the whole point.
                invoice.vendor_name = preserved_vendor_name
                invoice.vendor_name_origin = preserved_vendor_name_origin
                invoice.vendor_id = preserved_vendor_id

            if correction_report.corrected:
                existing_warnings = list(invoice.warnings or [])
                for v in correction_report.violations:
                    # A violation already IS a catalogue-built warning (see
                    # `extraction_self_correction`), carrying `check` for the modal.
                    # `fields_affected` is confidence-penalty bookkeeping and has
                    # never ridden the warning.
                    existing_warnings.append(
                        {k: val for k, val in v.items() if k != "fields_affected"}
                    )
                invoice.warnings = existing_warnings
                logger.info(
                    "[extraction] Self-correction: %s violation(s)",
                    len(correction_report.violations),
                )

            # Save line items if extracted. Drop GL codes that aren't in the
            # active chart of accounts so the invoice can still post but the
            # rejected codes don't end up in the ERP push.
            #
            # REPLACE, never append. Extraction is re-runnable on any `new` or
            # `failed` invoice, and `PUT /api/invoices/{id}/line-items` is open until
            # approval — so a clerk who hand-keys lines onto a manually-created (or
            # extraction-disabled) invoice and then hits "Extract" used to end up
            # with BOTH sets on the row. The summed lines then disagree with the
            # header amount nothing recomputed, which raises a `line_total_mismatch`
            # exception, and that type BLOCKS the payment run — so a duplicated line
            # set silently strands the invoice, and any ERP push carries it.
            # Extraction's read of the document is authoritative for the lines it
            # produces, exactly as `_apply_extraction` already is for the header
            # fields, and `PUT .../line-items` (itself delete-then-insert) is how a
            # human re-asserts theirs afterwards.
            #
            # Guarded on a NON-EMPTY result: an extraction that found no lines at all
            # is not evidence there are none, so it must not delete a human's work.
            if result.line_items:
                await db.execute(
                    sa_delete(InvoiceLineItem).where(InvoiceLineItem.invoice_id == invoice.id)
                )
            invalid_gl_codes: list[str] = []
            for li in result.line_items:
                li_gl = li.gl_account.value if li.gl_account.value else None
                if li_gl and await gl_code_refused(li_gl):
                    invalid_gl_codes.append(li_gl)
                    li_gl = None  # don't persist a code that doesn't exist

                line_item = InvoiceLineItem(
                    invoice_id=invoice.id,
                    **extracted_line_values(li, amount_convention),
                    gl_account=li_gl,
                )
                db.add(line_item)

            # Apply AI-suggested GL coding. Validate against the invoice's active
            # chart of accounts when one is configured — the AI is constrained
            # via the prompt but can still hallucinate, especially without
            # sufficient examples in the prompt's context window — and against
            # the other entities' charts when it is not.
            suggested_gl = result.suggested_gl_account.value
            suggested_gl_conf = result.suggested_gl_account.confidence
            if suggested_gl and suggested_gl_conf >= 0.7:
                if await gl_code_refused(suggested_gl):
                    invalid_gl_codes.append(suggested_gl)
                else:
                    invoice.gl_account = suggested_gl

            if (
                result.suggested_cost_center.value
                and result.suggested_cost_center.confidence >= 0.7
            ):
                invoice.cost_center = result.suggested_cost_center.value

            # Surface invalid GL codes as a single aggregated warning so the
            # reviewer sees the problem in the modal and can pick the right
            # code from the dropdown.
            if invalid_gl_codes:
                existing_warnings = list(invoice.warnings or [])
                existing_warnings.append(
                    {
                        # GL codes are identifiers, not prose, so the join stays an
                        # ASCII `", "` on this side (`decisions.md` §148) and the
                        # whole list travels as one opaque `text` param.
                        **warning(
                            "gl_codes_not_in_chart",
                            "warning",
                            codes=", ".join(sorted(set(invalid_gl_codes))),
                        ),
                        "codes": sorted(set(invalid_gl_codes)),
                    }
                )
                invoice.warnings = existing_warnings
                logger.info(
                    "[extraction] GL validation: rejected %s unknown code(s)",
                    len(set(invalid_gl_codes)),
                )

            # Vendor matching
            if skip_vendor_match:
                # Re-extraction of an already-bound invoice: read the existing link
                # rather than re-deriving one. See this function's docstring.
                vendor = (
                    (
                        await db.execute(
                            sa_select(_Vendor).where(_Vendor.id == preserved_vendor_id)
                        )
                    ).scalar_one_or_none()
                    if preserved_vendor_id
                    else None
                )
                vendor_action = "preserved"
            else:
                vendor, vendor_action = await match_and_link_vendor(
                    db,
                    invoice,
                    invoice.organization_id,
                )

            # Per-vendor correction cache: overlay cached priors (currency, tax
            # rate, payment terms, etc.) onto low-confidence extracted fields
            # for this vendor. No-op if the vendor is new or has no priors yet.
            applied_priors = await apply_priors_to_invoice(db, invoice, result)
            if applied_priors:
                # Log the field NAMES overlaid, not their values (a prior value can
                # be a sensitive field like tax_id). Mirrors audit_access field-diff
                # discipline (names, never values).
                logger.info("[extraction] Applied vendor priors: %s", sorted(applied_priors))

            # Priors can overwrite the AI-validated gl_account with a cached
            # value that was valid at the time of prior caching but has since
            # been deactivated in the chart — or that was learned on another
            # entity's invoice. Re-check once after the overlay, by the same rule.
            if (
                "gl_account" in applied_priors
                and invoice.gl_account
                and await gl_code_refused(invoice.gl_account)
            ):
                stale_code = invoice.gl_account
                invoice.gl_account = None
                existing_warnings = list(invoice.warnings or [])
                existing_warnings.append(
                    {
                        **warning("gl_code_stale_prior", "warning", code=stale_code),
                        "codes": [stale_code],
                    }
                )
                invoice.warnings = existing_warnings
                logger.info("[extraction] GL validation: rejected stale prior '%s'", stale_code)

            # The read (or a vendor prior) re-coded the invoice. The flush hook
            # re-rounds the lines it can see, but a line a clerk hand-keyed is not
            # in this session when the read found no lines of its own, and would
            # keep a figure off its new grid (a KWD 10.005 line under USD). Load
            # every line, then round each on the invoice's code (decisions §823).
            if invoice.currency != currency_before:
                kept_lines = (
                    (
                        await db.execute(
                            sa_select(InvoiceLineItem).where(
                                InvoiceLineItem.invoice_id == invoice.id
                            )
                        )
                    )
                    .scalars()
                    .all()
                )
                for kept_line in kept_lines:
                    round_money_on(kept_line, all_money=True)

            if await checks.ready(db, invoice):
                break

        if checks.unsettled and suppression_reason is None:
            suppression_reason = AUTO_APPROVE_SUPPRESSED_CHECKS_UNSETTLED

        # Semantic duplicate detection — reuses invoice_embeddings. Catches
        # near-duplicates that the rule-based (vendor_name + invoice_number)
        # check in invoice_warnings.py misses. Flags with a warning on the
        # invoice and an APException for the queue; never blocks the
        # extraction itself — reviewer decides.
        from app.services.duplicate_detection import (
            find_semantic_duplicates,
            matches_to_warning,
        )
        from app.services.exception_service import create_exception

        # `entity_id` does NOT filter the search — a group double-bill across two
        # subsidiaries is a real duplicate and the control exists to catch it. It
        # classifies each match, so a hit under another entity is reported
        # without its `invoice_number` / `vendor_name` / `amount` (which the
        # detail modal would otherwise render to a viewer scoped away from that
        # entity). See services/duplicate_detection.py's module docstring.
        duplicate_matches = await find_semantic_duplicates(
            db,
            invoice_text,
            exclude_invoice_id=invoice_id,
            entity_id=invoice_entity_id,
            vector=text_vector,
        )
        duplicate_warning = matches_to_warning(duplicate_matches)
        if duplicate_warning:
            existing = list(invoice.warnings or [])
            existing.append(duplicate_warning)
            invoice.warnings = existing
            await create_exception(
                db,
                exception_type="duplicate",
                severity="warning",
                description=duplicate_warning["message"],
                # The warning's own code + params, so the queue localizes this
                # exception in the warning's wording (migration 0103).
                description_code=duplicate_warning["code"],
                description_params=duplicate_warning["params"],
                status="open",
                organization_id=invoice_org_id,
                invoice=invoice,  # exception follows its invoice (P2)
                # Semantic duplicate detection runs inside the extraction
                # worker (a pool thread, or a Lambda) — no request, no user.
                raised_by_user_id=None,
            )
            logger.info(
                "[extraction] Duplicate detection: %s near-match(es)", len(duplicate_matches)
            )

        # Refresh warnings + PO match — handles missing fields, duplicates,
        # fraud flags, vendor verification status, and 2/3-way PO matching.
        # Runs here so the reviewer sees a fully-populated invoice (with any
        # exceptions surfaced in the queue) the moment extraction lands.
        from app.services.invoice_warnings import refresh_warnings

        await refresh_warnings(db, invoice, org_settings=org_settings, ahead=checks.answers)

        # Save extraction result with priors metadata (what the UI will show
        # for transparency — which cache overrides and RAG neighbors shaped
        # this extraction).
        priors_metadata: dict = {}
        if applied_priors:
            priors_metadata["vendor_cache_applied"] = applied_priors
        if neighbors:
            priors_metadata["rag_neighbors"] = neighbors_to_metadata(neighbors)
        if correction_report.corrected:
            priors_metadata["self_correction"] = {
                "violations": correction_report.violations,
                "penalties": correction_report.confidence_penalties,
            }

        extraction_result = InvoiceExtractionResult(
            invoice_id=invoice.id,
            method=result.provider or config.get("provider", "unknown"),
            confidence=Decimal(str(round(result.overall_confidence, 4))),
            raw_result=result.raw_response,
            priors_metadata=priors_metadata or None,
        )
        db.add(extraction_result)

        # Track usage for billing. This rides the tenant transaction and its
        # single commit below, so the meter and the extraction result land
        # together or not at all. It was previously committed to a control-plane
        # session, where `extraction_usage` does not exist — the resulting
        # UndefinedTableError was caught by this function's own handler, which
        # rolled the extraction back and marked a SUCCESSFUL invoice `failed`.
        program_type = config.get("program_type", "platform")
        db.add(
            ExtractionUsage(
                invoice_id=invoice.id,
                provider=result.provider or config.get("provider", "unknown"),
                program_type=program_type,
                period=datetime.now(UTC).strftime("%Y-%m"),
                success=True,
                organization_id=invoice.organization_id,
                **(token_usage.as_columns() if token_usage else {}),
            )
        )

        # Decide target status: auto-approve, ready_for_review, or (an
        # entry-only uploader's read) back to draft
        from app.services.workflow_engine import created_late, get_step_config

        target_status = InvoiceStatus.ready_for_review
        auto_approved = False

        instance = await get_workflow_instance(db, invoice.id)
        if instance is not None:
            # The figures just read decide which approval steps the invoice
            # meets. Before the move to review, so the page and the notices name
            # the people who can sign it (decisions §945).
            from app.services.approval_steps_repair import restore_replaced_steps

            await restore_replaced_steps(
                db, invoice, instance, actor_id=actor_id, org_settings=org_settings
            )
        if instance and instance.steps_config_snapshot:
            ext_cfg = get_step_config(instance.steps_config_snapshot, "extraction")
            approval_cfg = get_step_config(instance.steps_config_snapshot, "approval")
            # The max-amount / CFO gates are measured against the same
            # same-vendor rolling aggregate the human approval path uses, so a
            # split payable can't auto-approve past a control that a reviewer
            # would have been stopped by.
            # Every threshold `decide_auto_approve` reads is denominated in the
            # org's reporting currency, so both operands are expressed there
            # first. `refresh_warnings` above just locked the rate onto this
            # row, so this is a read, not an FX call.
            from app.services.approval_chain import reporting_gate_amount

            auto_approved = decide_auto_approve(
                ext_cfg,
                approval_cfg,
                overall_confidence=result.overall_confidence,
                amount=reporting_gate_amount(invoice, org_settings=org_settings),
                aggregate_amount=await resolve_gate_aggregate(
                    db, invoice, org_settings=org_settings
                ),
            )
            if auto_approved:
                target_status = InvoiceStatus.approved

        # Recorded only when the gates fired: "suppressed" means a person was
        # required where the policy alone would have approved.
        recorded_suppression = None
        if auto_approved and suppression_reason is None and created_late(instance):
            suppression_reason = AUTO_APPROVE_SUPPRESSED_WORKFLOW_CREATED_LATE
        if auto_approved and suppression_reason is None:
            from app.services.approval_steps_repair import steps_were_replaced

            # The segregation set does not cover it: an admin who uploaded the
            # invoice is not added to it, and may be who asked for this read.
            if steps_were_replaced(instance):
                suppression_reason = AUTO_APPROVE_SUPPRESSED_STEPS_REPLACED
        if auto_approved and suppression_reason is None:
            # The reason above was read when the worker started, unlocked, and
            # the file download and the provider call sit between it and here.
            # A clerk may replace the file on a `pending` invoice in that
            # window (it is inside the entry window), so the answer that
            # approves is re-read under the row lock, which the file routes
            # also take: a swap either committed before this read (and is
            # seen) or waits until this transaction has approved (and is then
            # refused — the entry window closes on an approved invoice).
            suppression_reason = await _locked_auto_approve_suppression(
                db, invoice_id, actor_id=actor_id, read_file_key=read_file_key
            )
        if auto_approved and suppression_reason is None:
            # The PO match `refresh_warnings` ran above gates the unattended
            # approval as it gates `/complete`'s floor (decisions §425): an open
            # `po_mismatch` / `quality_hold`, or a clearance of one that
            # stamping the reader would undo (§422), lands at review. Asked
            # before the stamp, so the invoice is never `approved` with a hold
            # open.
            from app.services.invoice_warnings import po_match_hold_refusal

            suppression_reason = await po_match_hold_refusal(
                db, invoice, approver_id=actor_id, org_settings=org_settings
            )
        if suppression_reason is not None and auto_approved:
            # A human already rejected this document, an entry-only caller
            # supplied it, or someone other than the reader chose or shaped it
            # (`auto_approve_suppression`). Fall back to review rather than
            # approving it unattended.
            auto_approved = False
            target_status = InvoiceStatus.ready_for_review
            recorded_suppression = suppression_reason
            # The reason is recorded on the invoice (`recorded_suppression`,
            # its `auto_approve_suppressed` detail), so the log line names only
            # the invoice: a free-form value never reaches the log.
            logger.info("[extraction] auto-approve suppressed for invoice %s", invoice_id)

        if land_in_draft and not auto_approved:
            # An entry-only uploader's read (decisions §667): back to draft,
            # inside their entry window, for them to correct and submit.
            # `auto_approved` is always False here (the flag implies the
            # suppression); the guard keeps an approval from ever landing in
            # draft should that change.
            target_status = InvoiceStatus.new

        if auto_approved:
            from app.services.approval_chain import record_final_approval

            # The reader who asked for this read, or NULL for an unattended
            # channel (decisions §389).
            record_final_approval(invoice, approved_by="system (auto-approve)", actor_id=actor_id)
            # The refresh above ran before the reader was the approver: a
            # receipt or inspection hold they had cleared is re-judged now
            # (decisions §422).
            from app.services.invoice_warnings import reraise_holds_cleared_by_an_approver

            await reraise_holds_cleared_by_an_approver(db, invoice, org_settings=org_settings)

        await transition_invoice(
            db,
            invoice,
            target_status,
            actor_id=actor_id,
            action_name=(
                "invoice.auto_approved" if auto_approved else "invoice.extraction_completed"
            ),
            details={
                **({"landed_in_draft": True} if target_status is InvoiceStatus.new else {}),
                "method": result.provider,
                "confidence": result.overall_confidence,
                "auto_approved": auto_approved,
                "auto_approve_suppressed": recorded_suppression,
                # Said whatever the gates decided: an amount nobody could convert
                # stops them first, and the line above is then empty.
                "outside_checks_unsettled": checks.unsettled,
                "vendor_action": vendor_action,
                "vendor_id": str(vendor.id) if vendor else None,
                "gl_suggested": result.suggested_gl_account.value,
                "program_type": program_type,
            },
        )

        # Advance workflow
        if instance:
            if auto_approved:
                await advance_workflow(db, instance, "erp_push", action="auto_approved")
            elif target_status is InvoiceStatus.new:
                # Back to draft: the read is done, but review has not begun.
                # The approval step (and with it the escalation clock) opens
                # when the clerk submits (`POST /invoices/{id}/complete`).
                await complete_current_step(db, instance, "extracted")
            else:
                await advance_workflow(db, instance, "review", action="extracted")

        await db.commit()

        if auto_approved:
            # "Send to the ERP on approval" (decisions §304), in a transaction of
            # its own now the approval has committed. Called here rather than
            # queued post-commit: this runs on the extraction worker's loop,
            # whose single-connection pool the committing session still holds
            # while post-commit work runs; here it has been handed back. Its own
            # session, so `invoice` is not expired under the caller. Never raises.
            from app.services.erp_send import send_after_approval

            await send_after_approval(
                db.bind,
                invoice_id=invoice_id,
                org_id=invoice_org_id,
                org_settings=org_settings,
                actor_id=actor_id,
                # This loop closes when the extraction job returns.
                inline_dispatch=True,
            )

        # Billing follow-ups for a read that counted (decisions §253): report
        # any new overage to the billing provider and send a newly reached
        # 80% / 100% / cap notice. AFTER the commit, so the count includes this
        # read and no lock is held across the provider round trip; best-effort
        # (never raises), with the reconciliation sweep as the backstop.
        from app.services.billing.ai_invoice_meter import is_billable_read

        if is_billable_read(
            program_type=program_type, provider=result.provider or config.get("provider")
        ):
            from app.services.billing.ai_overage import after_ai_read

            await after_ai_read(db, organization_id=invoice_org_id)

    except _ReadSuperseded as superseded:
        # The row moved on while the model was reading (reaped, then keyed by
        # hand, or read again): nothing of this pass is written to it. The
        # provider still billed the call, so the meter row is kept.
        logger.warning("[extraction] Read superseded for invoice %s; not applied", invoice_id)
        await db.rollback()
        await _record_superseded_usage(
            db, invoice_id, invoice_org_id, org_settings, superseded.provider, token_usage
        )
        return
    except Exception as exc:
        # Log the exception CLASS only, never the raw message: a vision/OCR SDK
        # exception can carry extracted invoice PII (vendor tax id / bank /
        # address). No exc_info either — this codebase installs no log-redaction
        # filter, so a traceback would put the raw message into the handler. The
        # structured failure detail lands on the exception record + audit row.
        logger.error("[extraction] Failed: %s", exc.__class__.__name__)
        await db.rollback()

        # Re-fetch invoice after rollback (the old object is expired)
        from app.models.invoice import Invoice as InvoiceModel

        result = await db.execute(
            sa_select(InvoiceModel).where(InvoiceModel.id == invoice_id).with_for_update()
        )
        invoice = result.scalar_one_or_none()
        if not invoice:
            await db.commit()
            return
        if (read_started_pending or draft_version is not None) and not await _still_this_read(
            db,
            invoice_id,
            read_pending_since,
            started_pending=read_started_pending,
            draft_version=draft_version,
        ):
            # Superseded, as above: a reaped read that fails late must not put
            # a bill someone has since keyed (or re-read) back into `failed`.
            logger.warning("[extraction] Late failure for invoice %s; not applied", invoice_id)
            await db.rollback()
            await _record_superseded_usage(
                db, invoice_id, invoice_org_id, org_settings, None, token_usage, success=False
            )
            return

        # Track failed usage on the tenant session, riding the same commit as
        # the exception record below (see the success path for why it is not the
        # control plane). Still guarded: `_resolve_extraction_config` can raise
        # on a bad provider name, and losing the meter must not also cost us the
        # exception record that tells a human the extraction failed.
        try:
            # Silent: the success path above already announced any provider
            # fallback for this attempt, and repeating it here would double
            # every such warning per failed extraction.
            config = await _resolve_extraction_config(
                org_settings, organization_id=invoice_org_id, announce=False
            )
            db.add(
                ExtractionUsage(
                    invoice_id=invoice_id,
                    provider=config.get("provider", "unknown"),
                    program_type=config.get("program_type", "platform"),
                    period=datetime.now(UTC).strftime("%Y-%m"),
                    success=False,
                    organization_id=invoice_org_id,
                    **(token_usage.as_columns() if token_usage else {}),
                )
            )
        except Exception as meter_exc:  # noqa: BLE001 — losing the meter must not cost the exception record
            # The class only: the message can quote provider or document text.
            logger.warning(
                "[extraction] Failed-usage row not recorded: %s", type(meter_exc).__name__
            )

        await fail_read(
            db,
            invoice,
            actor_id=actor_id,
            error_class=type(exc).__name__,
            error=str(exc),
            reason_code=extraction_failure_reason(exc),
        )
        await db.commit()


async def fail_read(
    db: AsyncSession,
    invoice: Invoice,
    *,
    actor_id: uuid.UUID | None,
    error_class: str,
    error: str,
    reason_code: str,
) -> None:
    """Record that an invoice's read failed, for the caller to commit: the
    exception row, the move to ``failed`` and the workflow's state. The caller
    holds the invoice's row lock.

    A draft (``new``, inbound PEPPOL) keeps its status: it is a usable invoice
    without the read, and ``new → failed`` is not a transition. The exception
    and an audit row say the read failed."""
    # Create exception record (shared chokepoint → emits `exception.raised`)
    from app.services.exception_service import create_exception
    from app.services.invoice_warning_catalog import exception_finding

    # The exception CLASS, never `str(exc)`: a provider or parser error's
    # message can quote the document it choked on (a vendor's bank line, a
    # tax id), and this row is what every AP user reads in the exception
    # queue (decisions §358).
    failed = exception_finding("extraction_failed", errorClass=error_class)
    # One open row per invoice: a Re-extract that fails again restates the
    # row already in the queue (its latest error class) rather than adding
    # another, which filled the queue with one duplicate per attempt
    # (issue #804). A resolved or dismissed row is history; a new failure
    # after it opens a new one.
    from app.models.exception import Exception as APException

    still_open = (
        (
            await db.execute(
                sa_select(APException)
                .where(
                    APException.invoice_id == invoice.id,
                    APException.exception_type == "extraction_failed",
                    APException.status.in_(["open", "escalated"]),
                )
                .order_by(APException.created_at.desc())
                .limit(1)
            )
        )
        .scalars()
        .first()
    )
    if still_open is not None:
        still_open.description = failed["message"]
        still_open.description_code = failed["code"]
        still_open.description_params = failed["params"]
    else:
        await create_exception(
            db,
            exception_type="extraction_failed",
            severity="error",
            description=failed["message"],
            description_code=failed["code"],
            description_params=failed["params"],
            status="open",
            organization_id=invoice.organization_id,
            invoice=invoice,  # exception follows its invoice (P2)
            # The extraction worker raised this; a provider/parse failure
            # is nobody's act.
            raised_by_user_id=None,
        )

    # `error` is the raw text, for an operator (decisions §358); `reason_code`
    # is the closed, PII-free code a reader is shown.
    details = {"error": error, "reason_code": reason_code}
    if invoice.status == InvoiceStatus.new:
        from app.services.audit_dispatch import dispatch_audit

        await dispatch_audit(
            db,
            correlation_id=invoice.correlation_id,
            organization_id=invoice.organization_id,
            actor_id=actor_id,
            action="invoice.extraction_failed",
            entity_type="invoice",
            entity_id=invoice.id,
            details=details,
        )
        return

    # Transition pending → failed
    await transition_invoice(
        db,
        invoice,
        InvoiceStatus.failed,
        actor_id=actor_id,
        action_name="invoice.extraction_failed",
        details=details,
    )

    instance = await get_workflow_instance(db, invoice.id)
    if instance:
        instance.state = "failed"
        instance.state_data = {**(instance.state_data or {}), "error": error}


# Sentinel values to treat as "no extraction." Vision models routinely
# emit these literal strings (or leak parts of the prompt schema) when a
# field isn't present on the document; landing them verbatim in the DB
# pollutes downstream search, vendor matching, and exception flagging.
_NULL_SENTINELS = frozenset(
    s.casefold()
    for s in (
        "",
        "null",
        "none",
        "n/a",
        "na",
        "-",
        "—",
        "string or null",
        'string or "" when absent',
        "string",
        "tbd",
        "unknown",
        "not provided",
        "not specified",
        "not available",
    )
)

# Currency symbols stripped before Decimal conversion. We keep the raw
# value's currency code on `invoice.currency`; the amount column is the
# numeric magnitude only.
_CURRENCY_SYMBOLS = "$\u20ac\u00a3\u00a5\u20b9\u20bd\u20a9\u0e3f\u20aa\u20a6"

# Whitespace stripped from inside a number. A plain space — and the
# non-breaking / narrow-no-break spaces a PDF renderer emits — is itself a
# thousands separator in French convention (``1 234,56``).
_NUMERIC_WHITESPACE = (" ", "\t", "\u00a0", "\u202f")

# An ISO 4217-shaped currency code written beside the figure — ``EUR 8.739,84``,
# ``1,234.56 USD``. A model transcribing the printed total keeps the code the
# page prints, and left in place it made the whole token unparseable: the
# invoice's ``amount`` silently stayed empty and every self-check that needs it
# skipped (issue #575). It is stripped for the magnitude, but it is NOT
# decoration: it is the document stating the figure's currency, so
# :func:`_amount_core_and_codes` hands it back and
# :func:`extraction_currency_evidence` weighs it against the ``currency`` field
# (`decisions.md` §308). Discarding it is how ``GBP 9,500.00`` with no currency
# field was stored as USD 9,500 — the column default — and cleared a USD cap.
_CURRENCY_CODE_AFFIX = re.compile(
    r"^(?P<lead>[A-Z]{3})(?=[\s\d.,(+-])|(?<=[\d.,)\s])(?P<trail>[A-Z]{3})$"
)

# Swiss grouping: ``1'234.50`` / ``1’234.50``. An apostrophe is never a decimal
# point, so between a digit and a three-digit group it is dropped like a space.
_APOSTROPHE_GROUP = re.compile(r"(?<=\d)['\u2019](?=\d{3}(?:\D|$))")

# The money fields whose tokens vote on the document's decimal convention.
# Deliberately money only: `tax_rate` is a percentage and `quantity` a count,
# and neither is written under an amount's grouping habits.
_HEADER_MONEY_FIELDS = ("amount", "subtotal", "tax_amount", "discount_amount", "shipping_amount")
_LINE_MONEY_FIELDS = ("unit_price", "tax", "total")


def _amount_core(val: str | None) -> str | None:
    """Reduce a model-produced numeric token to digits, separators and a sign.

    Everything :func:`_clean_decimal` strips — sentinels, accounting
    parentheses, currency symbols, internal whitespace, a percent sign, a
    Unicode minus — happens here, so the string the decimal-convention rules
    see is exactly the one that will be parsed. ``None`` when nothing numeric
    survives.
    """
    return _amount_core_and_codes(val)[0]


def _amount_core_and_codes(val: str | None) -> tuple[str | None, frozenset[str]]:
    """:func:`_amount_core`, plus the ISO codes printed beside the figure.

    The codes are the ones :data:`_CURRENCY_CODE_AFFIX` stripped — usually none,
    one for ``GBP 9,500.00``, and two (a contradiction the caller must treat as
    such) for ``USD 100 EUR``. They are returned whether or not the rest parses;
    :func:`extraction_currency_evidence` only counts the codes of tokens that do.
    """
    if val is None:
        return None, frozenset()
    s = str(val).strip()
    if s.casefold() in _NULL_SENTINELS:
        return None, frozenset()

    # Accounting negatives: "(123.45)" → "-123.45"
    if s.startswith("(") and s.endswith(")"):
        s = "-" + s[1:-1].strip()

    for sym in _CURRENCY_SYMBOLS:
        s = s.replace(sym, "")
    codes: set[str] = set()

    def _strip_code(m: re.Match) -> str:
        codes.add(m.group("lead") or m.group("trail"))
        return ""

    s = _CURRENCY_CODE_AFFIX.sub(_strip_code, s.strip()).strip()
    if s.startswith("(") and s.endswith(")"):
        s = "-" + s[1:-1].strip()  # "EUR (12.50)" — the code sat outside the parentheses
    for ws in _NUMERIC_WHITESPACE:
        s = s.replace(ws, "")
    s = _APOSTROPHE_GROUP.sub("", s)
    s = s.replace("%", "")
    # Unicode minus → ASCII minus
    s = s.replace("\u2212", "-")

    if not s or s.casefold() in _NULL_SENTINELS:
        return None, frozenset(codes)
    return s, frozenset(codes)


def extraction_amount_convention(result: ExtractionResult) -> AmountConvention | None:
    """Which decimal convention THIS document's money is written in.

    A vision model transcribes what the page says, and an invoice printed in
    most of Europe says ``1.234,56``. The unit that can answer "is that comma a
    decimal point?" is the document, not the token — so the whole extracted
    money set votes once, exactly as a supplier statement's amount column does
    (`decisions.md` §27). ``None`` means the document proved nothing (or
    contradicted itself); every self-describing token is still read on its own
    terms.
    """
    tokens = [getattr(result, f).value for f in _HEADER_MONEY_FIELDS]
    for li in result.line_items:
        tokens.extend(getattr(li, f).value for f in _LINE_MONEY_FIELDS)
    cores = [core for core in (_amount_core(t) for t in tokens) if core is not None]
    return detect_convention(cores)


def _clean_decimal(val: str | None, convention: AmountConvention | None = None) -> Decimal | None:
    """Clean a string value for Decimal conversion.

    Handles the common failure modes vision models produce:
    - Currency symbols (`$`, `€`, `£`, ...)
    - Thousands separators + spaces (incl. the non-breaking kind)
    - Percent signs (e.g. `8.25%` for tax_rate)
    - Parenthesised negatives (`(123.45)` → `-123.45`, classic accounting)
    - Unicode minus sign (`−` U+2212) used by Word-style invoices
    - Sentinel "no value" strings (`null`, `N/A`, `-`, etc.)

    **Which separator is the decimal point is decided by the rules in
    `services/decimal_convention`, not by stripping every comma.** This used to
    do `s.replace(",", "")` unconditionally, so a model transcribing a European
    invoice's ``850,00`` produced ``85000`` — a hundredfold overstatement the
    downstream arithmetic checks then agreed with, because subtotal and tax were
    scaled identically — and ``1.234,56`` came back unparseable ``None``,
    silently dropping the amount. ``convention`` is the document-level answer
    from :func:`extraction_amount_convention`, consulted only for the genuinely
    ambiguous shape (a single separator with a three-digit tail); omitting it
    keeps the historical US reading there.

    Returns None on anything that can't be parsed — never raises.

    The magnitude only: an ISO code printed beside the figure is stripped and
    dropped here. A caller that decides a currency reads it through
    :func:`_clean_decimal_and_codes` instead.
    """
    return _clean_decimal_and_codes(val, convention)[0]


def _clean_decimal_and_codes(
    val: str | None, convention: AmountConvention | None = None
) -> tuple[Decimal | None, frozenset[str]]:
    """:func:`_clean_decimal`, plus the currency codes the token printed.

    The codes come back only when the magnitude parsed — a code beside
    something that is not a number is not evidence of a number's currency.
    """
    core, codes = _amount_core_and_codes(val)
    if core is None:
        return None, frozenset()
    try:
        return Decimal(apply_convention(core, convention)), codes
    except Exception:  # noqa: BLE001 — an unparseable token is "no amount read", never an error
        return None, frozenset()


def _clean_currency_code(val: str | None) -> str | None:
    """The model's ``currency`` field as an uppercase 3-letter code, or None.

    Models sometimes return ``"US Dollars"`` or ``"USD."``; the sentinel
    filter + uppercase + trailing-dot trim recovers the second, and anything
    that is not then three letters is not a code.
    """
    cur = _clean_string(val)
    if cur is None:
        return None
    # The shared rule: three ASCII letters (decisions §381). `isalpha()` alone
    # admitted a model's "ÄÖÜ".
    return iso_currency_or_none(cur.rstrip(".").strip())


@dataclass(frozen=True)
class CurrencyEvidence:
    """What one extraction says about the currency of its money.

    Two sources can name it: the model's ``currency`` field, and the ISO codes
    the page printed beside the amounts themselves (``GBP 9,500.00``). They are
    weighed together, never one silently over the other (`decisions.md` §308):

    * they agree, or only one speaks → :attr:`currency` is that code;
    * they disagree — the field says ``EUR`` beside ``USD 1,000.00``, or two
      amounts print different codes → :attr:`conflict`, and :attr:`currency` is
      ``None``. The writer then leaves every header amount unread rather than
      label it with a currency the document itself contradicts;
    * neither speaks → ``None`` and no conflict. The row keeps whatever
      currency it already had: NULL ("currency unknown") for a fresh upload,
      which is created that way — there is no placeholder code and no ``USD``
      column default (`decisions.md` §473).
    """

    field_currency: str | None
    printed_codes: frozenset[str]

    @property
    def conflict(self) -> bool:
        if len(self.printed_codes) > 1:
            return True
        return bool(
            self.field_currency
            and self.printed_codes
            and self.printed_codes != {self.field_currency}
        )

    @property
    def currency(self) -> str | None:
        if self.conflict:
            return None
        if self.field_currency:
            return self.field_currency
        if self.printed_codes:
            return next(iter(self.printed_codes))
        return None


def extraction_currency_evidence(
    result: ExtractionResult, convention: AmountConvention | None = None
) -> CurrencyEvidence:
    """The :class:`CurrencyEvidence` of one extraction.

    Every money token votes — the header's and the lines', the same set
    :func:`extraction_amount_convention` reads — because the lines are stored
    in the invoice's currency too, and a line printed ``USD`` under a ``GBP``
    total is the same contradiction as two header figures disagreeing.
    ``tax_rate`` and ``quantity`` are not money and carry no code.
    """
    tokens = [getattr(result, f).value for f in _HEADER_MONEY_FIELDS]
    for li in result.line_items:
        tokens.extend(getattr(li, f).value for f in _LINE_MONEY_FIELDS)
    printed: set[str] = set()
    for token in tokens:
        printed |= _clean_decimal_and_codes(token, convention)[1]
    return CurrencyEvidence(
        field_currency=_clean_currency_code(result.currency.value),
        printed_codes=frozenset(printed),
    )


def extracted_line_values(
    li: ExtractedLineItem, convention: AmountConvention | None = None
) -> dict:
    """The ``InvoiceLineItem`` column values one extracted line is stored as.

    The line-level twin of :func:`_apply_extraction`, and the only place a
    model's line is turned into column values — ``run_extraction`` persists
    exactly this, and the golden contract tests assert exactly this.

    It used to be inlined with a ``value if value else None`` guard per field,
    which got three things wrong on real model output (issue #575):

    * text fields skipped the sentinel filter the header uses, so a leaked
      ``"string or null"`` or ``"N/A"`` was stored as an item code;
    * a JSON **number** — a model writing a SKU as ``4411`` — reached the
      ``String`` column as an ``int``, which asyncpg refuses, failing the whole
      extraction over one item code;
    * a JSON ``0`` is falsy, so a real zero tax or total was stored as NULL.

    Money goes through :func:`_clean_decimal` under the document's convention,
    the same reading the header and the self-correction pass use.
    """
    return {
        "line_number": _clean_line_number(li.line_number),
        "item_code": _clean_string(li.item_code.value),
        "description": _clean_string(li.description.value),
        "quantity": _clean_decimal(li.quantity.value, convention),
        "unit_price": _clean_decimal(li.unit_price.value, convention),
        "tax": _clean_decimal(li.tax.value, convention),
        "total": _clean_decimal(li.total.value, convention),
    }


def _clean_line_number(val) -> int | None:
    """A model's ``line_number`` as an int for the ``Integer`` column, or None."""
    if isinstance(val, bool):
        return None
    if isinstance(val, int):
        return val
    if isinstance(val, str) and val.strip().isdigit():
        return int(val.strip())
    return None


def _clean_string(val: str | None) -> str | None:
    """Filter sentinel "no value" strings out of free-form text fields.

    Same `_NULL_SENTINELS` treatment as `_clean_decimal` so we don't end
    up with literal `"null"` or `"N/A"` in `vendor_address` etc. Returns
    the trimmed string or None.
    """
    if val is None:
        return None
    s = str(val).strip()
    if not s or s.casefold() in _NULL_SENTINELS:
        return None
    return s


# Map of common ways models phrase a payment method → our canonical value.
# Keys are casefolded; values match the dropdown options in
# `InvoiceModal.svelte` so a select-bind round-trips cleanly.
_PAYMENT_METHOD_ALIASES = {
    "ach": "ach",
    "ach transfer": "ach",
    "ach payment": "ach",
    "automated clearing house": "ach",
    "wire": "wire",
    "wire transfer": "wire",
    "swift": "wire",
    "check": "check",
    "cheque": "check",
    "paper check": "check",
    "credit card": "credit_card",
    "creditcard": "credit_card",
    "card": "credit_card",
    "credit": "credit_card",
    "cc": "credit_card",
    "virtual card": "credit_card",
    "vcard": "credit_card",
    "other": "other",
    "rtp": "wire",  # real-time payment — no dropdown option, fold into wire
    "ach preferred. wire transfer accepted.": "ach",  # exact prompt-leak we've seen
}


def _normalize_payment_method(val: str | None) -> str | None:
    """Map the model's free-form payment-method string to a canonical
    lowercase value the frontend dropdown matches.

    Without this, an extraction of `"ACH"` (uppercase) leaves the
    dropdown blank because its options are lowercase. Returns None
    when nothing maps and the value isn't already a known canonical form.
    """
    if val is None:
        return None
    s = str(val).strip().casefold()
    if not s or s in _NULL_SENTINELS:
        return None
    if s in _PAYMENT_METHOD_ALIASES:
        return _PAYMENT_METHOD_ALIASES[s]
    # Heuristic: substring match for compound phrases like "ACH preferred."
    for alias, canonical in _PAYMENT_METHOD_ALIASES.items():
        if alias in s:
            return canonical
    return None


def _clean_date(val: str | None, *, day_first: bool = False) -> date | None:
    """Parse a model-returned date string into a `date`.

    Tries ISO first (the format we ask for in the prompt), then the genuinely
    ambiguous numeric case (`3/15/2024` vs `15/3/2024`) via the shared
    :func:`app.utils.dates.parse_ambiguous_date` — which orders the two
    interpretations by ``day_first`` (the org's own configured signal, see
    :func:`app.utils.dates.resolve_day_first_preference`) rather than always
    guessing US-first — then the unambiguous common variations vision models
    slip into: `YYYY/MM/DD` and human-readable `Month DD, YYYY`.

    Strict `date.fromisoformat` was silently dropping anything but
    `YYYY-MM-DD`, which meant a model returning "March 15, 2024" lost
    the date entirely.
    """
    if val is None:
        return None
    s = str(val).strip()
    if not s or s.casefold() in _NULL_SENTINELS:
        return None

    # ISO is the prompt-requested format — try first.
    try:
        return date.fromisoformat(s)
    except ValueError:
        pass

    # The ambiguous DD/MM vs MM/DD (and DD-MM vs MM-DD) case — one shared
    # helper, org-locale-aware, so this call site can't drift from the
    # others that face the same ambiguity (CSV import, bank/vendor-statement
    # reconciliation).
    ambiguous = parse_ambiguous_date(s, day_first=day_first)
    if ambiguous is not None:
        return ambiguous

    # Common alternates that are NOT ambiguous, in priority order.
    formats = (
        "%Y/%m/%d",  # 2024/3/15
        "%B %d, %Y",  # March 15, 2024
        "%b %d, %Y",  # Mar 15, 2024
        "%d %B %Y",  # 15 March 2024
        "%d %b %Y",  # 15 Mar 2024
        "%d-%b-%Y",  # 15-Mar-2024
        "%Y-%m-%d %H:%M:%S",  # ISO with time — drop the time
    )
    for fmt in formats:
        try:
            return datetime.strptime(s, fmt).date()
        except ValueError:
            continue
    return None


# Words a delivery charge is printed under, in the six shipped locales'
# languages (issue #804). A line equal to the header shipping is taken for the
# shipping charge only when its description says so: a bare numeric match
# would let a model that misread the total as the subtotal (lines 480 + 200 +
# 15 = 695, real shipping 15, true total 710, read as 695) zero a REAL shipping
# charge and erase the "710 expected" warning that would have caught it. Latin
# words match whole words, case-insensitively; Japanese ones as substrings
# (no word boundaries). Extend the list rather than loosen the match.
_DELIVERY_WORDS = (
    # en
    "delivery",
    "deliveries",
    "shipping",
    "shipment",
    "freight",
    "postage",
    "carriage",
    "courier",
    "handling",
    "s&h",
    "p&p",
    # de
    "versand",
    "versandkosten",
    "lieferung",
    "liefergebühr",
    "lieferkosten",
    "fracht",
    "frachtkosten",
    "porto",
    "zustellung",
    # fr
    "livraison",
    "expédition",
    "frais de port",
    "port",
    "affranchissement",
    # es
    "envío",
    "envio",
    "flete",
    "portes",
    "entrega",
    "gastos de envío",
    # pt
    "frete",
    "postagem",
    "remessa",
)
_DELIVERY_WORDS_RE = re.compile(
    r"(?<![\w&])(?:" + "|".join(re.escape(w) for w in _DELIVERY_WORDS) + r")(?![\w&])",
    re.IGNORECASE,
)
_DELIVERY_WORDS_JA = ("送料", "配送料", "配送", "運賃", "運送料", "発送料", "配達料")


def is_delivery_line(description: str | None) -> bool:
    """Whether a line's description names a delivery / shipping charge."""
    if not description:
        return False
    return bool(_DELIVERY_WORDS_RE.search(description)) or any(
        word in description for word in _DELIVERY_WORDS_JA
    )


@dataclass(frozen=True)
class ItemisedShipping:
    """A header shipping charge :func:`drop_itemised_shipping` found already
    listed as a line, and zeroed: which line, and the figure."""

    line_number: int
    shipping: Decimal


def drop_itemised_shipping(
    result: ExtractionResult, convention: AmountConvention | None = None
) -> ItemisedShipping | None:
    """Zero a header ``shipping_amount`` the document shows is one of its lines.

    A bill that lists "Delivery fee 15.00" among its line items already counts
    that charge in its subtotal. A model that ALSO reports it as the header
    shipping counts it twice: the stored header then says subtotal + shipping
    is more than the total, the self-correction pass warns "Amounts don't add
    up" on a bill whose figures are right, and every consumer that adds
    shipping to the subtotal (the outbound e-invoice's tax-exclusive amount)
    carries a charge that is not there (issue #804).

    The document is taken to prove it only when every one of these holds,
    read under the document's own decimal convention:

    * its currency evidence does not conflict (decisions §308): a conflicting
      code on the shipping token must reach ``_apply_extraction`` intact;
    * the header arithmetic closes WITHOUT the shipping
      (``subtotal + tax − discount = amount``) and does not close with it;
    * the line totals sum to the stated subtotal, so every line is inside it;
    * a line whose description names a delivery charge (:func:`is_delivery_line`)
      has a total equal to the shipping figure.

    Then the header shipping is rewritten to ``0``: zero, not empty, because
    ``_apply_extraction`` leaves a column alone when a field is empty, and a
    re-read must not keep a double-counted figure an earlier read stored. The
    line stays where the document put it. It is never silent: the caller
    raises the ``itemised_shipping_dropped`` warning, penalises the amount and
    shipping confidences, records it in ``priors_metadata`` and keeps the read
    from auto-approving (``run_extraction``). Anything short of that proof is
    left for the self-correction pass to flag. Returns what it dropped, or
    ``None``.
    """
    from app.services.invoice_warnings import LINE_TOTAL_TOLERANCE

    shipping = _clean_decimal(result.shipping_amount.value, convention)
    amount = _clean_decimal(result.amount.value, convention)
    subtotal = _clean_decimal(result.subtotal.value, convention)
    if not shipping or amount is None or subtotal is None or not result.line_items:
        return None
    if extraction_currency_evidence(result, convention).conflict:
        return None
    tax = _clean_decimal(result.tax_amount.value, convention) or Decimal(0)
    discount = _clean_decimal(result.discount_amount.value, convention) or Decimal(0)

    def _close(a: Decimal, b: Decimal) -> bool:
        return abs(a - b) <= LINE_TOTAL_TOLERANCE

    if not _close(subtotal + tax - discount, amount) or _close(
        subtotal + tax + shipping - discount, amount
    ):
        return None

    line_totals: list[Decimal] = []
    for li in result.line_items:
        total = _clean_decimal(li.total.value, convention)
        if total is None:
            return None
        line_totals.append(total)
    if not _close(sum(line_totals, Decimal(0)), subtotal):
        return None
    for index, (li, total) in enumerate(zip(result.line_items, line_totals, strict=True), 1):
        if _close(total, shipping) and is_delivery_line(li.description.value):
            result.shipping_amount = ExtractedField("0", result.shipping_amount.confidence)
            return ItemisedShipping(line_number=li.line_number or index, shipping=shipping)
    return None


def _apply_extraction(
    invoice: Invoice,
    result: ExtractionResult,
    convention: AmountConvention | None = None,
    org_settings: dict | None = None,
) -> None:
    """Apply extracted fields to the invoice record.

    Every field goes through a typed cleaner that:
    - Filters sentinel "null" / "N/A" / prompt-leak strings
    - Normalises common case + format variants
    - Drops un-parsable values silently (rather than corrupting the row)

    None of the cleaners overwrite an existing value with None — the model
    might miss a field that the human (or a previous extraction) already
    populated. We only assign when the cleaner returns a real value.

    ``convention`` is the document's decimal convention. Callers that also read
    the line items (``extract_invoice``) resolve it once and pass it here so the
    header and the lines are read by the same rule; omitting it resolves it from
    this result.

    ``org_settings`` resolves the ambiguous-date day-first preference (see
    ``app.utils.dates.resolve_day_first_preference``) for the two date fields
    below — an org with no configured signal keeps the pre-existing
    month-first reading.
    """
    if convention is None:
        convention = extraction_amount_convention(result)
    day_first = resolve_day_first_preference(org_settings)

    # Free-form text fields — sentinel-filter only.
    for src, dst in (
        (result.invoice_number, "invoice_number"),
        (result.vendor_name, "vendor_name"),
        (result.payment_terms, "payment_terms"),
        (result.po_number, "po_number"),
        (result.description, "description"),
        (result.vendor_address, "vendor_address"),
        (result.vendor_tax_id, "vendor_tax_id"),
        (result.reference_number, "reference_number"),
        (result.bill_to_address, "bill_to_address"),
        (result.remit_to_address, "remit_to_address"),
    ):
        cleaned = _clean_string(src.value)
        if cleaned is not None:
            setattr(invoice, dst, cleaned)
            if dst == "vendor_name":
                invoice.vendor_name_origin = "given"  # the bill says so (decisions §1040)

    # Which currency the money is in — decided BEFORE any amount is written,
    # because an amount is only meaningful with its currency (`decisions.md`
    # §308). A document that contradicts itself about it gets no header money
    # at all: the amount stays unread, so `refresh_warnings` raises
    # `missing_amount` / `missing_data` and `decide_auto_approve` refuses a
    # zero amount — the same fail-closed path an unparseable token always took.
    # `run_self_correction` names the conflict to the reviewer.
    evidence = extraction_currency_evidence(result, convention)

    # Decimals. `tax_rate` is a percentage, not money, so it is written either way.
    for src, dst in (
        (result.amount, "amount"),
        (result.subtotal, "subtotal"),
        (result.tax_amount, "tax_amount"),
        (result.tax_rate, "tax_rate"),
        (result.discount_amount, "discount_amount"),
        (result.shipping_amount, "shipping_amount"),
    ):
        if evidence.conflict and dst != "tax_rate":
            continue
        d = _clean_decimal(src.value, convention)
        if d is not None:
            setattr(invoice, dst, d)

    # Dates.
    for src, dst in (
        (result.invoice_date, "invoice_date"),
        (result.due_date, "due_date"),
    ):
        d = _clean_date(src.value, day_first=day_first)
        if d is not None:
            setattr(invoice, dst, d)

    # Currency — the field, or the code printed beside the amounts when the
    # field is empty, never a default (`CurrencyEvidence`). On a conflict the
    # row's currency is left as it was, beside amounts that were left as they
    # were: neither half of the contradiction is written. An invoice with a
    # payment row is never applied to at all (`_leave_paid_invoice_unread`).
    if evidence.currency is not None:
        invoice.currency = evidence.currency

    # Payment method — map free-form to canonical dropdown values.
    pm = _normalize_payment_method(result.payment_method.value)
    if pm is not None:
        invoice.payment_method = pm

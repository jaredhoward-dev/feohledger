"""Tax endpoints — 1099 reporting, W-9 upload, TIN validation, 1099 form
generation + e-filing, and the 1099 vendor dashboard.

All endpoints are ``admin`` + ``ap_manager`` only. CFO can read (reports,
dashboard, form download) but not upload W-9s, run TIN validation, or file
1099s — those are data-ingest / compliance-mutation actions, not finance
review ones.
"""

from __future__ import annotations

import asyncio
import logging
import uuid
from datetime import UTC, datetime
from decimal import Decimal

from fastapi import (
    APIRouter,
    Depends,
    File,
    Form,
    HTTPException,
    Query,
    Response,
    UploadFile,
    status,
)
from pydantic import BaseModel, Field, StrictBool
from sqlalchemy import Row, extract, func, select, true
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.api.deps import (
    ROLE_ADMIN,
    ROLE_AP_MANAGER,
    ROLE_CFO,
    get_org_id,
    require_roles,
)
from app.api.openapi_refusals import refusal_responses
from app.api.refusals import coded_refusal
from app.config import settings as app_settings
from app.database import get_control_db
from app.models.invoice import Invoice
from app.models.organization import Organization
from app.models.payment import Payment
from app.models.tax_filing import Tax1099FiledForm, Tax1099Filing
from app.models.user import User
from app.models.vendor import Vendor
from app.schemas.dates import IsoDate
from app.schemas.vendor import is_masked_tax_id
from app.services.audit_dispatch import dispatch_audit
from app.services.branding import get_brand_context
from app.services.currency_conversion import payment_reporting_amount_sql
from app.services.merged_vendor_screen import lock_vendor_for_edit
from app.services.payment_usd_figure import tax_year_lock_sql
from app.services.storage import (
    ALLOWED_CONTENT_TYPES,
    MAX_FILE_SIZE,
    _put_object,
    _safe_filename,
    tax_form_type_from_key,
)
from app.services.tax_1099 import (
    FORM_1099_CURRENCY,
    box_total_for_form,
    build_1099_dashboard,
    build_1099_report,
    payment_1099_shares_sql,
    row_requires_form,
)
from app.services.tax_1099_filed_state import (
    filed_state_from_filings,
    filing_summaries,
    forms_sent,
    load_year_filings,
    mark_report,
    partner_submission_key,
    sent_box_amounts,
)
from app.services.tax_1099_forms import (
    FORM_MISC,
    FORM_NEC,
    build_form_context,
    render_1099_pdf,
)
from app.services.tax_filing_adapters import (
    FilingFormPayload,
    FilingStatusUnsupportedError,
    TaxFilingAdapter,
    UnknownTaxFilingProviderError,
    get_tax_filing_adapter,
)
from app.services.tax_filing_adapters import (
    list_available_providers as list_filing_providers,
)
from app.services.tax_filing_adapters.base import (
    BATCH_PENDING,
    BATCH_REJECTED,
    final_answer,
    status_to_store,
)
from app.services.tin_validation_adapters import (
    TINValidationAdapter,
    UnknownTinValidationProviderError,
    get_tin_validation_adapter,
)
from app.services.tin_validation_adapters import (
    list_available_providers as list_tin_providers,
)
from app.services.vendor_consolidation import mask_tax_id
from app.services.vendor_screening import screen_best_effort
from app.services.vendor_tax_id import rekey_tax_id, resolve_masked_tax_id
from app.tenant import (
    ensure_in_entity_scope,
    get_entity_id,
    get_tenant,
    get_tenant_db,
)
from app.utils.body_limits import read_upload_or_413
from app.utils.currency_code import iso_currency_or_none
from app.utils.dates import utc_today

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/tax", tags=["tax"])


class W9UpdateRequest(BaseModel):
    tax_classification: str | None = Field(default=None, max_length=50)
    is_1099_eligible: StrictBool | None = None
    w9_received_date: IsoDate | None = None
    tax_id: str | None = Field(default=None, max_length=50)


class TINVerifyRequest(BaseModel):
    # Optional override — when omitted we validate the TIN already on the
    # vendor row (``Vendor.tax_id``). A non-empty value updates the stored TIN
    # and validates the new one in the same call.
    tax_id: str | None = Field(default=None, max_length=50)


class FileBatchRequest(BaseModel):
    year: int = Field(..., ge=2000, le=2100)
    form_type: str = Field(default=FORM_NEC)
    # Idempotency anchor. When omitted we derive a deterministic key from
    # (org, year, form_type) so a naive retry without a key is still safe.
    idempotency_key: str | None = Field(default=None, max_length=120)


def _resolve_masked_tin(vendor: Vendor, tax_id: str | None) -> tuple[bool, str | None]:
    """The shared echo-or-422 rule (``vendor_tax_id.resolve_masked_tax_id``)
    against this vendor's TIN on file."""
    return resolve_masked_tax_id(vendor.tax_id, tax_id)


#: A 1099 refused because the vendor holds completed payments with no US-dollar
#: figure on record (``VendorReportRow.unconverted_payment_count``): its box
#: amount is understated by them, and one of them may be what carries it over
#: the threshold. Coded so the page states it; the params are COUNTS, never an
#: amount, since the missing money is in a currency the form cannot carry.
TAX_1099_VENDOR_UNCONVERTED = "tax_1099_vendor_unconverted"
TAX_1099_BATCH_UNCONVERTED = "tax_1099_batch_unconverted"


TAX_1099_VENDOR_MISSING_TIN = "tax_1099_vendor_missing_tin"
# A batch with no form in it is not sent (decisions §911).
TAX_1099_NOTHING_TO_FILE = "tax_1099_nothing_to_file"
# An idempotency key names one tax year's batch (decisions §911).
TAX_1099_KEY_USED_FOR_ANOTHER_YEAR = "tax_1099_key_used_for_another_year"


# Reading a pending filing's status from the partner (decisions §914).
TAX_1099_FILING_PROVIDER_CHANGED = "tax_1099_filing_provider_changed"
TAX_1099_STATUS_UNSUPPORTED = "tax_1099_status_unsupported"
TAX_1099_STATUS_UNAVAILABLE = "tax_1099_status_unavailable"


def _has_usable_tin(tax_id: str | None) -> bool:
    """A TIN a form can carry: not blank, and not a mask (``***6789``). A mask
    stored before every writer refused one (or by a source the writer guard
    exempts) names no TIN either, so it is refused at filing like a blank."""
    return bool((tax_id or "").strip()) and not is_masked_tax_id(tax_id)


def _nothing_to_file_refusal(year: int, form_type: str) -> HTTPException:
    """409 for a batch with no form in it: no vendor reaches a threshold on
    this form for the year. Refused before anything is claimed, so no filing
    row, no audit row and no partner call; an empty batch sent anyway would be
    answered with something that is not a rejection of any form, and each
    click would add an attempt (decisions §911)."""
    return HTTPException(
        status_code=409,
        detail=coded_refusal(
            TAX_1099_NOTHING_TO_FILE,
            f"No vendor has a {form_type} to file for {year}, so nothing was sent.",
            tax_year=year,
            form_type=form_type,
        ),
    )


def _key_year_refusal(year: int, filed_year: int) -> HTTPException:
    """409 for an idempotency key already used for another tax year's batch.
    The key answers for one batch; the filing lock is per tax year, so a key
    shared across years could be answered with the other year's filing."""
    return HTTPException(
        status_code=409,
        detail=coded_refusal(
            TAX_1099_KEY_USED_FOR_ANOTHER_YEAR,
            (
                f"This idempotency key was already used for a {filed_year} 1099 batch, "
                f"so it cannot file {year}. Use a different key."
            ),
            tax_year=year,
            filed_tax_year=filed_year,
        ),
    )


def _missing_tin_refusal(vendor_count: int) -> HTTPException:
    """409 for a 1099 that would go out with no recipient TIN. A count only:
    neither a name nor an amount (the batch's refusal names no vendor)."""
    return HTTPException(
        status_code=409,
        detail=coded_refusal(
            TAX_1099_VENDOR_MISSING_TIN,
            (
                f"{vendor_count} vendor(s) to be filed have no TIN on file, so their "
                "1099s could not be matched by the IRS. Add the TINs, then file."
            ),
            vendor_count=vendor_count,
        ),
    )


def _batch_unconverted_refusal(report) -> HTTPException | None:
    """The whole e-file batch is refused while ANY 1099-eligible vendor holds
    an unconverted payment — on either form, at any total, since nobody can
    say which box (or which side of the threshold) the missing money lands.

    Refused whole rather than filing the rest and holding these: the batch's
    idempotency key defaults to ``(org, year, form)``, so a partial filing would
    consume it, and the later honest retry, once the dollar figures are on
    record, would be answered ``already_filed`` with the stored result. The
    held vendor would then never be filed at all — the silent understatement
    this exists to stop, moved one step later (round 61, beside decisions §655)."""
    held = [r for r in report.rows if r.is_1099_eligible and r.unconverted_payment_count > 0]
    if not held:
        return None
    payment_count = sum(r.unconverted_payment_count for r in held)
    return HTTPException(
        status_code=409,
        detail=coded_refusal(
            TAX_1099_BATCH_UNCONVERTED,
            (
                f"{len(held)} 1099-eligible vendor(s) hold {payment_count} completed "
                "payment(s) with no US-dollar figure on record, so their 1099 amounts "
                "would be understated. They can't be filed until each has one."
            ),
            vendor_count=len(held),
            payment_count=payment_count,
        ),
    )


def _tax_settings(org: Organization) -> dict:
    return (org.settings or {}).get("tax") or {}


def _company_profile(org: Organization) -> dict:
    return (org.settings or {}).get("company") or {}


# ---------------------------------------------------------------------------
# Reporting
# ---------------------------------------------------------------------------


@router.get("/1099-report", status_code=status.HTTP_200_OK)
async def get_1099_report(
    year: int = Query(..., ge=2000, le=2100),
    db: AsyncSession = Depends(get_tenant_db),
    org: Organization = Depends(get_tenant),
    user: User = Depends(require_roles(ROLE_ADMIN, ROLE_AP_MANAGER, ROLE_CFO)),
    org_id: uuid.UUID = Depends(get_org_id),
):
    """Return the 1099 report for a calendar year.

    Aggregates ``completed`` payments by vendor for the given year. The
    response includes every vendor so the tenant can spot vendors they
    haven't yet flagged as 1099-eligible. The totals are in US dollars — the
    currency the IRS takes the forms in and states the thresholds in —
    whatever the org's reporting currency, and the aggregation only counts a
    payment it can PROVE is denominated in dollars — see
    ``services/tax_1099.build_1099_report``.
    """
    report = await build_1099_report(db, org_id, year, org.settings)
    # Read side only: the year's stored filings against the rows as they
    # stand, so a vendor taken over a threshold after the batch went out (a
    # back-dated payment, a first dollar figure) is marked however it got
    # there (decisions §905).
    filings = await load_year_filings(db, org_id, year)
    mark_report(report, filed_state_from_filings(filings))
    # Each batch with its status, a rejected one included: what `/tax` lists
    # and checks a pending one from (decisions §914).
    return {**report.to_dict(), "filings": filing_summaries(filings)}


@router.get("/1099-dashboard", status_code=status.HTTP_200_OK)
async def get_1099_dashboard(
    year: int = Query(..., ge=2000, le=2100),
    db: AsyncSession = Depends(get_tenant_db),
    org: Organization = Depends(get_tenant),
    user: User = Depends(require_roles(ROLE_ADMIN, ROLE_AP_MANAGER, ROLE_CFO)),
    org_id: uuid.UUID = Depends(get_org_id),
):
    """1099-eligible vendor compliance dashboard for a calendar year.

    Summarizes every 1099-eligible vendor with YTD totals, W-9-on-file +
    TIN-verified status, the $600 threshold flag, and a ``needs_attention``
    flag for over-threshold vendors missing a W-9 or TIN verification — i.e.
    the chase list before filing season.
    """
    dashboard = await build_1099_dashboard(db, org_id, year, org.settings)
    return dashboard.to_dict()


@router.get(
    "/vendors/{vendor_id}/usd-figures",
    status_code=status.HTTP_200_OK,
    responses=refusal_responses({404: "No such vendor."}),
)
async def list_vendor_usd_figures(
    vendor_id: uuid.UUID,
    year: int = Query(..., ge=2000, le=2100),
    db: AsyncSession = Depends(get_tenant_db),
    org: Organization = Depends(get_tenant),
    user: User = Depends(require_roles(ROLE_ADMIN, ROLE_AP_MANAGER, ROLE_CFO)),
    org_id: uuid.UUID = Depends(get_org_id),
    entity_id: uuid.UUID | None = Depends(get_entity_id),
):
    """One vendor's completed payments of a tax year that state no US-dollar
    figure of their own, each with the figure a person recorded for it, if any.

    What the 1099 row counts as ``unconverted_payment_count`` is exactly the
    payments here with ``usd_reported_amount: null``; the others are listed so
    a recorded figure can be seen and corrected (``PUT
    /api/payments/{id}/usd-reported-amount``, decisions §901, §910). Which
    payments state no figure is the 1099's own rule,
    ``payment_reporting_amount_sql`` in the form's currency, read WITHOUT the
    recorded figure: its first two rungs.

    The report is workspace-wide and that ``PUT`` is entity-scoped, so with one
    entity selected this lists only its payments and says how many it left out:
    ``other_entity_missing_count`` with no figure, and
    ``other_entity_recorded_count`` with one.

    A recorded figure says where it counts, by the report's own rail rule
    (``payment_1099_shares_sql``): ``usd_on_1099`` is the part the 1099
    reports, ``usd_paid_by_card`` the part the card processor does.
    """
    await ensure_in_entity_scope(
        db, Vendor, vendor_id, entity_id, detail="Vendor not found", include_shared=True
    )
    await _get_vendor_or_404(db, vendor_id)
    own_figure = payment_reporting_amount_sql(
        reporting_currency=FORM_1099_CURRENCY,
        payment_amount=Payment.amount,
        payment_source_amount=Payment.source_amount,
        payment_source_currency=Payment.source_currency,
        invoice_currency=Invoice.currency,
    )
    shares = payment_1099_shares_sql()
    found = (
        await db.execute(
            select(
                Payment,
                Invoice.invoice_number,
                Invoice.currency,
                shares.reportable_share.label("usd_on_1099"),
                shares.card_share.label("usd_paid_by_card"),
            )
            .join(Invoice, Invoice.id == Payment.invoice_id)
            .outerjoin(shares.lateral, true())
            .where(
                Invoice.organization_id == org_id,
                Invoice.vendor_id == vendor_id,
                Payment.status == "completed",
                # The UTC calendar year, as `build_1099_report` buckets it.
                extract("year", func.timezone("UTC", Payment.completed_at)) == year,
                ~own_figure.is_expressible,
            )
            .order_by(Payment.completed_at, Payment.id)
        )
    ).all()

    in_scope = [r for r in found if entity_id is None or r.Payment.entity_id == entity_id]
    missing = sum(r.Payment.usd_reported_amount is None for r in in_scope)
    missing_everywhere = sum(r.Payment.usd_reported_amount is None for r in found)
    return {
        "vendor_id": str(vendor_id),
        "year": year,
        "missing_count": missing,
        "other_entity_missing_count": missing_everywhere - missing,
        "other_entity_recorded_count": (len(found) - missing_everywhere)
        - (len(in_scope) - missing),
        "payments": [_usd_figure_row(r) for r in in_scope],
    }


def _usd_figure_row(row: Row) -> dict:
    """Money as exact strings; the currency is null when the invoice names
    none, never a default. The two shares are null until a figure is recorded."""
    payment: Payment = row.Payment
    recorded = payment.usd_reported_amount
    as_of = payment.usd_reported_as_of
    return {
        "payment_id": str(payment.id),
        "invoice_id": str(payment.invoice_id),
        "invoice_number": row.invoice_number,
        "amount": str(payment.amount),
        "currency": iso_currency_or_none(row.currency),
        "completed_at": payment.completed_at.isoformat(),
        "reference": payment.reference,
        "usd_reported_amount": str(recorded) if recorded is not None else None,
        "usd_reported_rate_source": payment.usd_reported_rate_source,
        "usd_reported_as_of": as_of.isoformat() if as_of is not None else None,
        "usd_on_1099": f"{row.usd_on_1099:.2f}" if recorded is not None else None,
        "usd_paid_by_card": f"{row.usd_paid_by_card:.2f}" if recorded is not None else None,
    }


# ---------------------------------------------------------------------------
# Vendor W-9 management
# ---------------------------------------------------------------------------


@router.patch(
    "/vendors/{vendor_id}/w9",
    status_code=status.HTTP_200_OK,
    responses=refusal_responses({404: "No such vendor."}),
)
async def update_vendor_w9_fields(
    vendor_id: uuid.UUID,
    body: W9UpdateRequest,
    db: AsyncSession = Depends(get_tenant_db),
    org: Organization = Depends(get_tenant),
    user: User = Depends(require_roles(ROLE_ADMIN, ROLE_AP_MANAGER)),
    org_id: uuid.UUID = Depends(get_org_id),
    entity_id: uuid.UUID | None = Depends(get_entity_id),
):
    """Update W-9 / tax fields on a vendor without uploading a new file.

    A changed `tax_id` goes through `rekey_tax_id` (voids the old TIN match)
    and re-screens the vendor, exactly as the same edit on `PATCH /vendors/{id}`
    does — the TIN is an identity field the sanctions adapters screen on."""
    await ensure_in_entity_scope(
        db, Vendor, vendor_id, entity_id, detail="Vendor not found", include_shared=True
    )
    # Locked before anything on it changes, with the vendors it was merged into:
    # the re-screen may have to hold those (decisions §988).
    vendor = await lock_vendor_for_edit(db, vendor_id)
    if vendor is None:
        raise HTTPException(status_code=404, detail="Vendor not found")

    data = body.model_dump(exclude_unset=True)
    if "tax_id" in data:
        is_echo, _ = _resolve_masked_tin(vendor, data["tax_id"])
        if is_echo:
            del data["tax_id"]
    tax_id_changed = "tax_id" in data and rekey_tax_id(vendor, data["tax_id"])
    # Named in the audit row only when the stored value actually differs: the
    # W-9 form resends every field, and recording presence made the trail
    # claim a TIN change on a save that only fixed the business name (#575).
    changed = ["tax_id"] if tax_id_changed else []
    for key, value in data.items():
        if key != "tax_id" and getattr(vendor, key) != value:
            setattr(vendor, key, value)
            changed.append(key)
    if tax_id_changed:
        await screen_best_effort(
            db,
            vendor=vendor,
            org_settings=org.settings,
            org_id=org_id,
            check_type="initial",
            actor_id=user.id,
        )
    # PII-free: the FIELD NAMES that changed, never their values — `tax_id` is
    # one of them, and a TIN must never reach the audit trail (invariant #7).
    # A save that changed nothing writes no row.
    if changed:
        await dispatch_audit(
            db,
            correlation_id=uuid.uuid4(),
            organization_id=org_id,
            actor_id=user.id,
            action="vendor.tax_fields_updated",
            entity_type="vendor",
            entity_id=vendor.id,
            details={"changed_fields": sorted(changed)},
        )
    await db.commit()
    await db.refresh(vendor)
    return _vendor_tax_response(vendor)


@router.post(
    "/vendors/{vendor_id}/w9",
    status_code=status.HTTP_200_OK,
    responses=refusal_responses(
        {400: "The file type is not allowed for a W-9.", 404: "No such vendor."}
    ),
)
async def upload_vendor_w9(
    vendor_id: uuid.UUID,
    file: UploadFile = File(...),
    tax_classification: str | None = Form(default=None),
    is_1099_eligible: bool = Form(default=True),
    db: AsyncSession = Depends(get_tenant_db),
    user: User = Depends(require_roles(ROLE_ADMIN, ROLE_AP_MANAGER)),
    org_id: uuid.UUID = Depends(get_org_id),
    entity_id: uuid.UUID | None = Depends(get_entity_id),
):
    """Upload the vendor's signed W-9 PDF and mark them 1099-tracked."""
    await ensure_in_entity_scope(
        db, Vendor, vendor_id, entity_id, detail="Vendor not found", include_shared=True
    )
    vendor = await _get_vendor_or_404(db, vendor_id)

    content_type = (file.content_type or "").lower()
    if content_type not in ALLOWED_CONTENT_TYPES:
        raise HTTPException(
            status_code=400,
            detail=f"File type '{content_type}' not allowed for W-9",
        )
    # Same per-file cap as every other document upload, read in bounded
    # chunks (docs/decisions.md §658).
    content = await read_upload_or_413(file, MAX_FILE_SIZE)

    file_key = f"{org_id}/w9/{vendor.id}/{_safe_filename(file.filename)}"
    # boto3 is blocking — `_put_object` runs it in a worker thread.
    await _put_object(file_key, content, content_type)

    vendor.w9_file_key = file_key
    vendor.w9_received_date = utc_today()
    vendor.is_1099_eligible = is_1099_eligible
    if tax_classification:
        vendor.tax_classification = tax_classification
    # PII-free: no filename, no object key (the key embeds the uploader's
    # filename), no TIN — just that a W-9 landed and what it set.
    await dispatch_audit(
        db,
        correlation_id=uuid.uuid4(),
        organization_id=org_id,
        actor_id=user.id,
        action="vendor.w9_uploaded",
        entity_type="vendor",
        entity_id=vendor.id,
        details={
            "received_date": vendor.w9_received_date.isoformat(),
            "is_1099_eligible": vendor.is_1099_eligible,
            "tax_classification": vendor.tax_classification,
        },
    )
    await db.commit()
    await db.refresh(vendor)
    return _vendor_tax_response(vendor)


# ---------------------------------------------------------------------------
# TIN validation
# ---------------------------------------------------------------------------


@router.post(
    "/vendors/{vendor_id}/tin-verify",
    status_code=status.HTTP_200_OK,
    responses=refusal_responses(
        {
            400: "The vendor has no TIN on file.",
            404: "No such vendor.",
            409: "The configured TIN-validation provider is not supported, or the TIN on "
            "file changed while it was being verified.",
        }
    ),
)
async def verify_vendor_tin(
    vendor_id: uuid.UUID,
    body: TINVerifyRequest,
    db: AsyncSession = Depends(get_tenant_db),
    org: Organization = Depends(get_tenant),
    user: User = Depends(require_roles(ROLE_ADMIN, ROLE_AP_MANAGER)),
    org_id: uuid.UUID = Depends(get_org_id),
    entity_id: uuid.UUID | None = Depends(get_entity_id),
):
    """Validate a vendor's TIN and, on success, stamp ``tin_verified_at``.

    Runs through the configured TIN-validation adapter (``mock`` offline
    format/checksum by default; ``tax1099`` IRS TIN-match when configured).
    The response carries only the verdict + the redacted last-4 — never the
    TIN itself, so a TIN can't leak into a client body or a log line.
    """
    await ensure_in_entity_scope(
        db, Vendor, vendor_id, entity_id, detail="Vendor not found", include_shared=True
    )
    vendor = await _get_vendor_or_404(db, vendor_id)

    # Resolve the provider FIRST, before anything on the row moves: a config we
    # cannot service must leave `tax_id` and `tin_verified_at` exactly as they
    # were (`decisions.md` §29 — refuse before any state changes).
    adapter = _require_tin_adapter(org)

    # An explicit tax_id in the request updates the stored TIN and validates
    # the new value; otherwise validate whatever is already on the row.
    # Refuse an empty TIN BEFORE the row moves (same §29 rule as above), rather
    # than re-keying to "" and relying on the session rollback to undo it.
    _, submitted = _resolve_masked_tin(vendor, body.tax_id)
    tin = submitted if submitted is not None else vendor.tax_id
    if not tin:
        raise HTTPException(status_code=400, detail="Vendor has no TIN on file")
    result = await adapter.validate(
        tin=tin,
        legal_name=vendor.name,
        tin_type_hint=_tin_type_hint(vendor.tax_classification),
    )

    # Locked once the TIN provider has answered and before anything on the row
    # changes, with the vendors it was merged into: the re-screen may have to
    # hold those (decisions §988).
    vendor = await lock_vendor_for_edit(db, vendor_id)
    if vendor is None:
        raise HTTPException(status_code=404, detail="Vendor not found")
    if submitted is None and vendor.tax_id != tin:
        raise HTTPException(
            status_code=409,
            detail="The vendor's TIN changed while it was being verified. Verify it again.",
        )
    tax_id_changed = rekey_tax_id(vendor, tin)
    if result.is_valid:
        vendor.tin_verified_at = datetime.now(UTC)
    else:
        # A failed/indeterminate re-check clears any prior verification so the
        # dashboard never shows a stale green check against a bad TIN.
        vendor.tin_verified_at = None
    if tax_id_changed:
        # A replacement TIN is an identity change the sanctions adapters screen
        # on — the same re-screen `PATCH /vendors/{id}` gives it.
        await screen_best_effort(
            db,
            vendor=vendor,
            org_settings=org.settings,
            org_id=org_id,
            check_type="initial",
            actor_id=user.id,
        )
    # PII-free: verdict + provider only. NEVER the TIN, and not the redacted
    # last-4 either — a durable trail is the wrong place for even a fragment.
    await dispatch_audit(
        db,
        correlation_id=uuid.uuid4(),
        organization_id=org_id,
        actor_id=user.id,
        action="vendor.tin_verified",
        entity_type="vendor",
        entity_id=vendor.id,
        details={
            "is_valid": result.is_valid,
            "provider": adapter.provider_name,
            "tax_id_replaced": submitted is not None,
        },
    )
    await db.commit()
    await db.refresh(vendor)

    return {
        **_vendor_tax_response(vendor),
        "tin_validation": result.to_dict(),
    }


# ---------------------------------------------------------------------------
# 1099 form generation (PDF)
# ---------------------------------------------------------------------------


@router.get(
    "/vendors/{vendor_id}/1099",
    status_code=status.HTTP_200_OK,
    responses=refusal_responses(
        {
            400: "Unsupported form type, or nothing reportable for the year.",
            404: "No such vendor.",
            409: "Some payments have no US-dollar figure on record.",
        }
    ),
)
async def download_vendor_1099(
    vendor_id: uuid.UUID,
    year: int = Query(..., ge=2000, le=2100),
    form_type: str = Query(default=FORM_NEC),
    misc_box: str = Query(default="3"),
    db: AsyncSession = Depends(get_tenant_db),
    org: Organization = Depends(get_tenant),
    user: User = Depends(require_roles(ROLE_ADMIN, ROLE_AP_MANAGER, ROLE_CFO)),
    org_id: uuid.UUID = Depends(get_org_id),
    entity_id: uuid.UUID | None = Depends(get_entity_id),
):
    """Generate + download a vendor's 1099-NEC / 1099-MISC working copy PDF.

    The amount is the vendor's reportable YTD total for the year (from the
    1099 aggregation). Returns 400 if the form type is unsupported or the
    vendor has no reportable payments for the year.
    """
    await ensure_in_entity_scope(
        db, Vendor, vendor_id, entity_id, detail="Vendor not found", include_shared=True
    )
    if form_type not in {FORM_NEC, FORM_MISC}:
        raise HTTPException(status_code=400, detail="Unsupported form type")

    vendor = await _get_vendor_or_404(db, vendor_id)
    report = await build_1099_report(db, org_id, year, org.settings)
    row = next((r for r in report.rows if r.vendor_id == vendor.id), None)
    # Before the "no reportable payments" check: a vendor paid only in another
    # currency reads $0 here, and the honest answer is why, not "nothing paid".
    if row is not None and row.unconverted_payment_count > 0:
        count = row.unconverted_payment_count
        raise HTTPException(
            status_code=409,
            detail=coded_refusal(
                TAX_1099_VENDOR_UNCONVERTED,
                (
                    f"This vendor has {count} completed payment(s) with no US-dollar "
                    "figure on record, so its 1099 amount would be understated. "
                    "It can't be filed until each has a US-dollar figure on record."
                ),
                count=count,
            ),
        )
    if row is None or row.ytd_paid <= 0:
        raise HTTPException(
            status_code=400,
            detail="Vendor has no reportable payments for the requested year",
        )
    # A vendor whose spend is entirely rent has nothing to put on a NEC form,
    # and vice versa. Refusing beats rendering a $0.00 form that looks filable
    # — the box allocation is exactly what tells the two apart.
    if box_total_for_form(row, form_type) <= 0:
        raise HTTPException(
            status_code=400,
            detail=(
                f"Vendor has no {form_type} box amounts for the requested year "
                "— its reportable spend is allocated to the other form's boxes"
            ),
        )

    # The form would print an empty (or masked) recipient TIN box.
    if not _has_usable_tin(vendor.tax_id):
        raise _missing_tin_refusal(1)

    company = _company_profile(org)
    ctx = build_form_context(
        row=row,
        full_tax_id=vendor.tax_id,
        tax_year=year,
        form_type=form_type,
        # The workspace's one name, never `settings.company.name` (§811).
        payer_name=org.name,
        payer_tax_id=company.get("tax_id"),
        payer_address=company.get("address"),
        recipient_address=vendor.address,
        misc_box=misc_box,
        brand=get_brand_context(org.settings),
    )
    pdf = await asyncio.to_thread(render_1099_pdf, ctx)
    filename = f"{form_type}-{year}-{vendor.id}.pdf"
    return Response(
        content=pdf,
        media_type="application/pdf",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


# ---------------------------------------------------------------------------
# 1099 e-filing
# ---------------------------------------------------------------------------


@router.post(
    "/1099/file",
    status_code=status.HTTP_200_OK,
    responses=refusal_responses(
        {
            400: "Unsupported form type.",
            409: "A filing for this key is in progress or was rejected.",
        }
    ),
)
async def file_1099_batch(
    body: FileBatchRequest,
    db: AsyncSession = Depends(get_tenant_db),
    org: Organization = Depends(get_tenant),
    user: User = Depends(require_roles(ROLE_ADMIN, ROLE_AP_MANAGER)),
    org_id: uuid.UUID = Depends(get_org_id),
):
    """Submit a year's 1099 forms for e-filing via the configured adapter.

    Idempotent: keyed on ``(organization_id, idempotency_key)`` — a retried
    submit with the same key returns the previously stored confirmation
    instead of re-filing (filing a duplicate with the IRS is a real
    problem). A batch the partner rejected whole filed nothing, so it does
    not hold the key: the same request files again as a new row and the
    rejected one is kept (decisions §911). Only 1099-eligible vendors over
    the $600 threshold are filed.

    Claims the idempotency slot BEFORE calling the partner: a placeholder
    ``pending`` row is inserted and flushed first, so a concurrent duplicate
    submit (same key) hits the unique constraint immediately and never
    reaches the partner a second time — mirroring the payment-run "claim the
    slot, then act" pattern (``api/payments.py::execute_payment_run``) and the
    PEPPOL inbound claim-before-upload ordering (``services/peppol_receive.py``).
    """
    if body.form_type not in {FORM_NEC, FORM_MISC}:
        raise HTTPException(status_code=400, detail="Unsupported form type")

    idempotency_key = body.idempotency_key or f"{org_id}:{body.year}:{body.form_type}"

    # Fast-path (advisory): if a filing IN FORCE holds this key, return the
    # stored result without calling the partner again. The flush below is the
    # authoritative guarantee for the concurrent race this check can miss. A
    # batch the partner rejected whole filed nothing and holds no key
    # (decisions §911), so it is not read here.
    other_year = await _other_year_for_key(db, org_id, idempotency_key, body.year)
    if other_year is not None:
        raise _key_year_refusal(body.year, other_year)
    prior = await _filing_in_force_for_key(db, org_id, idempotency_key, body.year)
    if prior is not None:
        return await _stored_filing_response(db, prior)
    rejected_at_arrival = len(await _rejected_attempts(db, org_id, idempotency_key, body.year))

    # One filing per (workspace, tax year) at a time, and no recorded dollar
    # figure may change under it: taken BEFORE the report is built and held
    # until this transaction ends, so what is filed is what the report read
    # (`payment_usd_figure.tax_year_lock_sql`, decisions §901). That spans the
    # partner call below, as this transaction already did; a second filing for
    # the same year (the other form) waits here for the first.
    await db.execute(tax_year_lock_sql(org_id, body.year))

    # What an identical send did while this one waited for the lock. One that
    # was filed answers for the key. One the partner rejected whole is NOT
    # followed by an automatic second send from a request made before that
    # verdict existed: the sender is told, and sends again knowing it
    # (decisions §911).
    prior = await _filing_in_force_for_key(db, org_id, idempotency_key, body.year)
    if prior is not None:
        return await _stored_filing_response(db, prior)
    rejected_before = await _rejected_attempts(db, org_id, idempotency_key, body.year)
    if len(rejected_before) > rejected_at_arrival:
        raise HTTPException(
            status_code=409,
            detail=(
                "A concurrent 1099 filing submission for this key was rejected by the "
                "filing partner. Review it and submit again."
            ),
        )

    # The filed box amount comes from the same aggregation the report shows.
    # Built BEFORE the slot is claimed, so a batch refused for an understated
    # vendor leaves the `(org, idempotency_key)` reservation free for the
    # retry once the dollar figures are on record.
    report = await build_1099_report(db, org_id, body.year, org.settings)
    refusal = _batch_unconverted_refusal(report)
    if refusal is not None:
        raise refusal

    # A vendor is filed on THIS form only when one of its boxes on this form
    # reaches that box's own threshold for the year (`row_requires_form`) —
    # not when its combined total across both forms passes one $600 figure.
    # The combined test filed $400 of rent and $300 of contract work as two
    # sub-threshold returns, filed 2026 contractors under OBBBA's $2,000, and
    # never filed $50 of royalties ($10 threshold) at all.
    filable = [
        r for r in report.rows if r.is_1099_eligible and row_requires_form(r, body.form_type)
    ]

    # The filed amount is the part of the vendor's reportable total that
    # belongs on THIS form, not the whole total. A vendor paid for rent
    # (1099-MISC box 1) and contract work (1099-NEC box 1) used to have the
    # combined figure filed on whichever form the batch asked for — an
    # over-report on one form and a missing form on the other side. A vendor
    # with nothing on this form is left out of the batch entirely rather than
    # filed at zero.
    filable_forms: list[tuple] = []
    for r in filable:
        amount = box_total_for_form(r, body.form_type)
        if amount <= 0:
            continue
        filable_forms.append((r, amount))
    # Every vendor this batch would file must carry a TIN: the payload used to
    # send `recipient_tin=""`, a form the IRS cannot match to anyone. Refused
    # whole and before the slot is claimed, for the reason the unconverted
    # refusal is.
    missing_tin = sum(1 for r, _amount in filable_forms if not _has_usable_tin(r.tax_id))
    if missing_tin:
        raise _missing_tin_refusal(missing_tin)

    # Before the slot is claimed: an unresolvable filing partner must not burn
    # the `(org, idempotency_key)` reservation the honest retry needs.
    adapter = _require_filing_adapter(org)

    # Nothing to send is not sent. After every refusal that explains WHY a
    # vendor is missing from the batch (no dollar figure, no TIN, no partner),
    # and before the slot is claimed (decisions §911).
    if not filable_forms:
        raise _nothing_to_file_refusal(body.year, body.form_type)

    # `rejected_before` is the attempts under this key the partner rejected
    # whole, read above under the tax-year lock. They stay as rows (evidence
    # of what was sent and refused) and hold no key:
    # `uq_tax_1099_filing_key_in_force` covers every status but `rejected`,
    # so this request files again as a new row (decisions §911).
    attempt = len(rejected_before) + 1
    replaces_filing_id = rejected_before[-1].id if rejected_before else None

    forms = [
        FilingFormPayload(
            vendor_id=str(r.vendor_id),
            form_type=body.form_type,
            recipient_name=r.vendor_name,
            recipient_tin=r.tax_id or "",
            box_amount=amount,
            box_amounts=sent_box_amounts(r, body.form_type),
            tax_year=body.year,
        )
        for r, amount in filable_forms
    ]

    # Claim the idempotency slot now, before any partner call. status="pending"
    # is a transient marker overwritten with the real outcome once the
    # partner responds (or the row is deleted below if the partner call
    # fails, so a legitimate retry isn't permanently blocked).
    filing = Tax1099Filing(
        organization_id=org_id,
        tax_year=body.year,
        provider=adapter.provider_name,
        idempotency_key=idempotency_key,
        status="pending",
        submitted_by=user.id,
        # What is sent, from the payload itself, in the claim's transaction
        # (decisions §984). The TIN and the name stay out.
        sent_forms=[
            Tax1099FiledForm(
                vendor_id=uuid.UUID(form.vendor_id),
                form_type=form.form_type,
                amount=form.box_amount,
                box_amounts={box: str(amount) for box, amount in form.box_amounts.items()},
            )
            for form in forms
        ],
    )
    db.add(filing)
    try:
        await db.flush()
    except IntegrityError:
        # Lost the race to a concurrent identical submit — the winner already
        # claimed (or has since completed) this idempotency key. Roll back our
        # half-inserted row; never reach the partner a second time.
        await db.rollback()
        other_year = await _other_year_for_key(db, org_id, idempotency_key, body.year)
        if other_year is not None:
            raise _key_year_refusal(body.year, other_year) from None
        winner = await _filing_in_force_for_key(db, org_id, idempotency_key, body.year)
        if winner is not None:
            return await _stored_filing_response(db, winner)
        # The racer's claim is gone between our IntegrityError and this
        # re-read: its submit failed and released the slot, or the partner
        # rejected its batch whole. Surface a clean 409 rather than silently
        # sending again into another race.
        raise HTTPException(
            status_code=409,
            detail="A concurrent 1099 filing submission is in progress for this key",
        ) from None

    # The per-box detail the transmission itself carries only as one total.
    # Persisted + returned so a preparer can see the split behind each filed
    # figure, and so the record of what was filed is not narrower than the
    # calculation that produced it. PII-free: vendor id, box code, amount.
    box_breakdown = [
        {
            "vendor_id": str(r.vendor_id),
            "boxes": [a.to_dict() for a in r.box_allocations if a.form_type == body.form_type],
            "form_total": str(amount),
        }
        for r, amount in filable_forms
    ]
    _box_totals: dict[str, Decimal] = {}
    for _r, _amount in filable_forms:
        for _alloc in _r.box_allocations:
            if _alloc.form_type != body.form_type:
                continue
            _box_totals[_alloc.box] = _box_totals.get(_alloc.box, Decimal("0")) + _alloc.amount
    box_totals = {code: str(total) for code, total in _box_totals.items()}

    # A partner that dedupes on the reference would answer a re-send with the
    # rejection it already gave; each attempt after the first carries its own
    # (`partner_submission_key`, decisions §911). Kept on the row and in the
    # audit details, so a rejected attempt records what was sent.
    partner_reference = partner_submission_key(idempotency_key, attempt)
    try:
        result = await adapter.submit_batch(
            tax_year=body.year,
            forms=forms,
            idempotency_key=partner_reference,
        )
    except Exception:
        # The partner call failed after we claimed the slot. Release the
        # reservation so a legitimate retry (same idempotency key) isn't
        # permanently blocked by our own placeholder row.
        await db.delete(filing)
        await db.commit()
        raise

    # The adapter's verdict, checked: `rejected` frees the key for another
    # send, so it is stored only when the result carries no confirmation
    # number and no accepted or still-open form. Anything else is in force
    # (`status_to_store`, decisions §911). The confirmation number is kept
    # whatever the status.
    filing.status = status_to_store(result)
    if filing.status != result.status:
        logger.warning(
            "[tax] 1099 filing %s: provider %s answered status %r, stored %r",
            filing.id,
            filing.provider,
            result.status,
            filing.status,
        )
    filing.confirmation_number = result.confirmation_number
    filing.submitted_count = result.submitted_count
    filing.accepted_count = result.accepted_count
    filing.rejected_count = result.rejected_count
    filing.result = {
        "forms": result.to_dict()["forms"],
        "box_breakdown": box_breakdown,
        # Why the partner refused (or could not yet answer) the batch, and
        # the reference this attempt carried. Codes, never a name or a TIN.
        "reason_code": result.reason_code,
        "partner_reference": partner_reference,
        # The one form this batch was for. A batch with no per-form answer yet
        # names it nowhere else for certain (decisions §914).
        "form_type": body.form_type,
    }
    # Filing with the IRS is a regulated, externally-visible act — the trail
    # records who submitted what and the partner's verdict. PII-free: counts
    # and the confirmation number, never a recipient name, TIN or box amount.
    await dispatch_audit(
        db,
        correlation_id=uuid.uuid4(),
        organization_id=org_id,
        actor_id=user.id,
        action="tax_1099.filed",
        entity_type="tax_1099_filing",
        entity_id=filing.id,
        details={
            "tax_year": filing.tax_year,
            "form_type": body.form_type,
            "provider": filing.provider,
            "status": filing.status,
            "confirmation_number": filing.confirmation_number,
            "submitted_count": filing.submitted_count,
            "accepted_count": filing.accepted_count,
            "rejected_count": filing.rejected_count,
            # A re-send after a whole-batch rejection says so, and names the
            # rejected filing it follows (decisions §911).
            "attempt": attempt,
            "replaces_filing_id": str(replaces_filing_id) if replaces_filing_id else None,
            "reason_code": result.reason_code,
            "partner_reference": partner_reference,
            # Box CODES + totals, never a recipient name or TIN — the shape of
            # the filing, so an auditor can see which boxes were transmitted.
            "box_totals": box_totals,
        },
    )
    await db.commit()
    await db.refresh(filing)
    return _filing_response(
        filing, already_filed=False, attempt=attempt, replaces_filing_id=replaces_filing_id
    )


@router.post(
    "/1099/filings/{filing_id}/check-status",
    status_code=status.HTTP_200_OK,
    responses=refusal_responses(
        {
            404: "No such 1099 filing.",
            409: "The filing's status cannot be read through the current provider.",
        }
    ),
)
async def check_1099_filing_status(
    filing_id: uuid.UUID,
    db: AsyncSession = Depends(get_tenant_db),
    control_db: AsyncSession = Depends(get_control_db),
    org: Organization = Depends(get_tenant),
    user: User = Depends(require_roles(ROLE_ADMIN, ROLE_AP_MANAGER)),
    org_id: uuid.UUID = Depends(get_org_id),
):
    """Ask the filing partner what became of a ``pending`` 1099 batch and
    record a final answer (decisions §914).

    Reads the partner; never files. ``changed`` is true only for the call that
    moved the filing. A filing already final is answered from the store with
    no partner call, and one the partner has not settled
    (``base.final_answer``) stays ``pending`` with nothing written.

    ``rejected`` lets the same request file the batch again (§911), so it is
    taken only from the partner that holds the batch: a filing made through
    another provider than the one configured now is refused, never asked of
    the wrong one.
    """
    filing = await _get_filing_or_404(db, org_id, filing_id)
    if filing.status != BATCH_PENDING:
        return await _filing_status_response(db, filing, changed=False)

    adapter = _require_filing_adapter(org)
    provider = filing.provider
    if adapter.provider_name != provider:
        raise HTTPException(
            status_code=409,
            detail=coded_refusal(
                TAX_1099_FILING_PROVIDER_CHANGED,
                (
                    f"This batch was filed through '{provider}', which is not the filing "
                    "provider configured now, so its status can't be read."
                ),
                provider=provider,
            ),
        )
    tax_year = filing.tax_year
    sent = forms_sent(filing)
    reference = (filing.result or {}).get("partner_reference") or filing.idempotency_key
    confirmation = filing.confirmation_number

    # Nothing is held while the partner answers: no row, no advisory lock, no
    # open transaction on either database. The rollback also expires what was
    # read, so the locked read below judges the row as it is then; the commit,
    # of nothing, keeps the workspace and the person that were loaded.
    await db.rollback()
    await control_db.commit()
    try:
        answer = await adapter.read_status(
            tax_year=tax_year,
            confirmation_number=confirmation,
            submission_reference=reference,
            forms=sent,
        )
    except FilingStatusUnsupportedError:
        raise HTTPException(
            status_code=409,
            detail=coded_refusal(
                TAX_1099_STATUS_UNSUPPORTED,
                (
                    f"The status of a batch filed through '{provider}' can't be read from here. "
                    "Check it in your account with the filing partner."
                ),
                provider=provider,
            ),
        ) from None
    except Exception as exc:  # noqa: BLE001 — any partner failure is a logged 502; nothing changed
        # The class only: an HTTP error's text carries the request URL.
        logger.warning(
            "[tax] reading 1099 filing %s status from %s failed: %s",
            filing_id,
            provider,
            type(exc).__name__,
        )
        raise HTTPException(
            status_code=502,
            detail=coded_refusal(
                TAX_1099_STATUS_UNAVAILABLE,
                "The filing partner could not be reached. Nothing was changed; try again later.",
            ),
        ) from None

    # The row lock orders two checks of one filing: the second finds it final
    # and records nothing. The tax-year lock is not needed. Every writer that
    # takes it only asks whether a filing is in force, and this can only end
    # one that was: a filing or a dollar figure judged a moment earlier was
    # refused, never wrongly allowed.
    filing = await _get_filing_or_404(db, org_id, filing_id, for_update=True)
    outcome = final_answer(
        answer,
        confirmation_number=filing.confirmation_number,
        sent=sent,
        accepted_before=filing.accepted_count,
    )
    if filing.status != BATCH_PENDING or outcome is None:
        if filing.status == BATCH_PENDING and answer.status != BATCH_PENDING:
            logger.warning(
                "[tax] 1099 filing %s: provider %s answered status %r, not a final answer for "
                "every form sent; left pending",
                filing_id,
                provider,
                answer.status,
            )
        # Releases the row lock; nothing was written.
        await db.rollback()
        filing = await _get_filing_or_404(db, org_id, filing_id)
        return await _filing_status_response(db, filing, changed=False)

    previous = filing.status
    filing.status = outcome.status
    filing.confirmation_number = outcome.confirmation_number
    filing.submitted_count = outcome.submitted_count
    filing.accepted_count = outcome.accepted_count
    filing.rejected_count = outcome.rejected_count
    # A new dict: an in-place change to a JSONB value is not seen as one. The
    # record of what was sent (box_breakdown, partner_reference) stays.
    filing.result = {
        **(filing.result or {}),
        "forms": outcome.to_dict()["forms"],
        "reason_code": outcome.reason_code,
    }
    # PII-free, as on `tax_1099.filed`: codes, counts, the confirmation number.
    await dispatch_audit(
        db,
        correlation_id=uuid.uuid4(),
        organization_id=org_id,
        actor_id=user.id,
        action="tax_1099.status_changed",
        entity_type="tax_1099_filing",
        entity_id=filing.id,
        details={
            "tax_year": filing.tax_year,
            "form_type": sent[0].form_type,
            "provider": filing.provider,
            "previous_status": previous,
            "status": filing.status,
            "confirmation_number": filing.confirmation_number,
            "submitted_count": filing.submitted_count,
            "accepted_count": filing.accepted_count,
            "rejected_count": filing.rejected_count,
            "reason_code": outcome.reason_code,
            "partner_reference": reference,
        },
    )
    await db.commit()
    await db.refresh(filing)
    return await _filing_status_response(db, filing, changed=True)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


async def _get_filing_or_404(
    db: AsyncSession, org_id: uuid.UUID, filing_id: uuid.UUID, *, for_update: bool = False
) -> Tax1099Filing:
    query = select(Tax1099Filing).where(
        Tax1099Filing.id == filing_id, Tax1099Filing.organization_id == org_id
    )
    query = query.options(selectinload(Tax1099Filing.sent_forms))
    if for_update:
        query = query.with_for_update().execution_options(populate_existing=True)
    filing = (await db.execute(query)).scalar_one_or_none()
    if filing is None:
        raise HTTPException(status_code=404, detail="1099 filing not found")
    return filing


async def _filing_status_response(
    db: AsyncSession, filing: Tax1099Filing, *, changed: bool
) -> dict:
    """The filing as the report lists it, plus whether this call moved it."""
    filings = await load_year_filings(db, filing.organization_id, filing.tax_year)
    (summary,) = [s for s in filing_summaries(filings) if s["filing_id"] == str(filing.id)]
    return {**summary, "changed": changed}


def _tin_validation_config(org: Organization) -> dict:
    """Per-org TIN-validation config; falls back to the process-level default
    provider so a tenant without explicit config still validates offline."""
    cfg = dict(_tax_settings(org).get("tin_validation") or {})
    cfg.setdefault("provider", app_settings.tin_validation_provider)
    return cfg


def _filing_config(org: Organization) -> dict:
    cfg = dict(_tax_settings(org).get("filing") or {})
    cfg.setdefault("provider", app_settings.tax_filing_provider)
    return cfg


def _require_tin_adapter(org: Organization) -> TINValidationAdapter:
    """Resolve the TIN-validation provider or 409 naming the bad value.

    ``get_tin_validation_adapter`` refuses a NAMED provider it has no adapter
    for rather than resolving to ``mock``, whose verdict is a format check that
    never reached the IRS (`decisions.md` §29). Refusing here is what keeps
    ``Vendor.tin_verified_at`` honest: an unresolvable provider leaves the stamp
    exactly as it was instead of asserting a TIN match nobody performed — the
    stamp B-notice and 24% backup-withholding decisions are made off.

    409, matching the card dispatcher's refusal: the request is well-formed;
    the org's tax configuration is in a state that cannot service it. The
    provider name is admin-supplied config, not PII, and never a TIN.
    """
    try:
        return get_tin_validation_adapter(_tin_validation_config(org))
    except UnknownTinValidationProviderError as exc:
        logger.warning(
            "[tax] TIN-validation provider %r has no registered adapter for org %s",
            exc.provider,
            org.id,
        )
        raise HTTPException(
            status_code=409,
            detail=(
                f"'{exc.provider}' is not a supported TIN-validation provider "
                f"(one of: {', '.join(list_tin_providers())}). "
                "Fix it in Organization Settings and retry."
            ),
        ) from None


def _require_filing_adapter(org: Organization) -> TaxFilingAdapter:
    """Resolve the 1099 e-filing partner or 409 naming the bad value.

    ``get_tax_filing_adapter`` refuses a NAMED provider it has no adapter for
    rather than resolving to ``mock``, which "accepts" every batch and returns a
    ``MOCK-…`` confirmation (`decisions.md` §29). Refusing before the
    ``Tax1099Filing`` row is inserted keeps the whole record honest: no filing
    row, no fabricated confirmation number, no ``tax_1099.filed`` audit row
    asserting a transmission — and, critically, no ``(org, idempotency_key)``
    slot burned, which would turn the operator's corrected retry into a
    ``already_filed`` no-op.
    """
    try:
        return get_tax_filing_adapter(_filing_config(org))
    except UnknownTaxFilingProviderError as exc:
        logger.warning(
            "[tax] 1099 filing provider %r has no registered adapter for org %s",
            exc.provider,
            org.id,
        )
        raise HTTPException(
            status_code=409,
            detail=(
                f"'{exc.provider}' is not a supported 1099 e-filing provider "
                f"(one of: {', '.join(list_filing_providers())}). "
                "Fix it in Organization Settings and retry."
            ),
        ) from None


def _tin_type_hint(tax_classification: str | None) -> str | None:
    """Map the W-9 entity classification to an EIN/SSN hint. Individuals /
    sole proprietors typically use an SSN; everything else an EIN."""
    if not tax_classification:
        return None
    indiv = {"individual", "sole_proprietor"}
    return "ssn" if tax_classification.lower() in indiv else "ein"


async def _other_year_for_key(
    db: AsyncSession, org_id: uuid.UUID, idempotency_key: str, year: int
) -> int | None:
    """A tax year other than ``year`` that ``idempotency_key`` already has a
    filing for, in any status, else None. The key is one batch's, and the
    filing lock is per tax year (decisions §911)."""
    return (
        await db.execute(
            select(Tax1099Filing.tax_year)
            .where(
                Tax1099Filing.organization_id == org_id,
                Tax1099Filing.idempotency_key == idempotency_key,
                Tax1099Filing.tax_year != year,
            )
            .order_by(Tax1099Filing.tax_year)
            .limit(1)
        )
    ).scalar_one_or_none()


async def _filing_in_force_for_key(
    db: AsyncSession, org_id: uuid.UUID, idempotency_key: str, year: int
) -> Tax1099Filing | None:
    """The one filing of ``year`` that holds ``idempotency_key``: pending,
    accepted or partial. ``uq_tax_1099_filing_key_in_force`` allows at most
    one; a batch the partner rejected whole is never it (decisions §911)."""
    return (
        await db.execute(
            select(Tax1099Filing).where(
                Tax1099Filing.organization_id == org_id,
                Tax1099Filing.idempotency_key == idempotency_key,
                Tax1099Filing.tax_year == year,
                Tax1099Filing.status != BATCH_REJECTED,
            )
        )
    ).scalar_one_or_none()


async def _rejected_attempts(
    db: AsyncSession, org_id: uuid.UUID, idempotency_key: str, year: int
) -> list[Tax1099Filing]:
    """Earlier attempts of ``year`` under ``idempotency_key`` the partner
    rejected whole, oldest first. Kept as history; they never answer for the
    key."""
    rows = await db.execute(
        select(Tax1099Filing)
        .where(
            Tax1099Filing.organization_id == org_id,
            Tax1099Filing.idempotency_key == idempotency_key,
            Tax1099Filing.tax_year == year,
            Tax1099Filing.status == BATCH_REJECTED,
        )
        .order_by(Tax1099Filing.submitted_at, Tax1099Filing.created_at, Tax1099Filing.id)
    )
    return list(rows.scalars().all())


async def _stored_filing_response(db: AsyncSession, filing: Tax1099Filing) -> dict:
    """The ``already_filed`` answer for a filing in force, with the attempt it
    was: nothing is sent under a key once a filing holds it, so every rejected
    row under the key came before it."""
    rejected_before = await _rejected_attempts(
        db, filing.organization_id, filing.idempotency_key, filing.tax_year
    )
    return _filing_response(
        filing,
        already_filed=True,
        attempt=len(rejected_before) + 1,
        replaces_filing_id=rejected_before[-1].id if rejected_before else None,
    )


def _filing_response(
    filing: Tax1099Filing,
    *,
    already_filed: bool,
    attempt: int = 1,
    replaces_filing_id: uuid.UUID | None = None,
) -> dict:
    return {
        "filing_id": str(filing.id),
        "year": filing.tax_year,
        "provider": filing.provider,
        "status": filing.status,
        "confirmation_number": filing.confirmation_number,
        "submitted_count": filing.submitted_count,
        "accepted_count": filing.accepted_count,
        "rejected_count": filing.rejected_count,
        "already_filed": already_filed,
        # 1 for a first send; higher when this filing followed attempts the
        # partner rejected whole, the latest of which it names (decisions §911).
        "attempt": attempt,
        "replaces_filing_id": str(replaces_filing_id) if replaces_filing_id else None,
        "forms": (filing.result or {}).get("forms", []),
        # Per-box split behind each filed form. Empty for a filing made before
        # per-box allocation shipped — a stored record is never back-filled.
        "box_breakdown": (filing.result or {}).get("box_breakdown", []),
    }


async def _get_vendor_or_404(db: AsyncSession, vendor_id: uuid.UUID) -> Vendor:
    q = await db.execute(select(Vendor).where(Vendor.id == vendor_id))
    vendor = q.scalar_one_or_none()
    if not vendor:
        raise HTTPException(status_code=404, detail="Vendor not found")
    return vendor


def _vendor_tax_response(vendor: Vendor) -> dict:
    return {
        "vendor_id": str(vendor.id),
        # Masked (`***<last4>`), as `VendorResponse` returns it; the request
        # models drop a masked value echoed back, so a round trip keeps the TIN.
        "tax_id": mask_tax_id(vendor.tax_id),
        "tax_classification": vendor.tax_classification,
        "is_1099_eligible": vendor.is_1099_eligible,
        "w9_received_date": (
            vendor.w9_received_date.isoformat() if vendor.w9_received_date else None
        ),
        # Shared with W-8 uploads (no separate vendor column) — only an
        # actual W-9 counts as "on file" here. See tax_1099.build_1099_report.
        "w9_on_file": tax_form_type_from_key(vendor.w9_file_key) == "w9",
        "tin_verified_at": (
            vendor.tin_verified_at.isoformat()
            if isinstance(vendor.tin_verified_at, datetime)
            else None
        ),
    }

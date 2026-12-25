"""Pydantic schemas for the GDPR / CCPA privacy endpoints (`/api/privacy`).

Request/response models for DSAR export, erasure / anonymization, and the
request-history list. The DSAR bundle is intentionally loosely typed (``dict``)
— it aggregates heterogeneous PII + related records across the control and
tenant DBs, and the privacy officer wants the raw portable JSON, not a flattened
view. The request-tracking responses are strict and PII-free.
"""

from __future__ import annotations

from datetime import date, datetime

from pydantic import BaseModel, Field, StrictBool, field_validator

from app.models.data_subject_request import (
    REQUEST_TYPES,
    SUBJECT_TYPES,
)
from app.schemas.auth import MFAStepUpRequest
from app.schemas.dates import IsoDate
from app.utils.dates import utc_today

# Surfaced for the OpenAPI docs + validation error messages.
SUBJECT_TYPE_VALUES = list(SUBJECT_TYPES)
REQUEST_TYPE_VALUES = list(REQUEST_TYPES)


class DSARRequest(BaseModel):
    """Identify the data subject to export.

    ``identifier`` is an email for ``user`` / ``vendor_user`` subjects, or a
    Vendor UUID (string) for ``vendor_contact``. The resolver in
    ``services.privacy_export`` interprets it per ``subject_type``.

    ``include_banking`` opts a ``vendor_contact`` bundle out of the default
    masking of ``bank_details`` / ``beneficial_owner_data``. It is not a
    convenience flag: it needs the ``vendor.bank_change.approve`` permission, a
    written ``banking_justification``, a second-factor ``step_up`` proof, and it
    writes its own audit row. See ``backend/docs/privacy.md`` § Banking data in
    a DSAR bundle.
    """

    subject_type: str = Field(..., description=f"One of {SUBJECT_TYPE_VALUES}")
    identifier: str = Field(..., min_length=1, max_length=320)
    include_banking: StrictBool = Field(
        default=False,
        description=(
            "Return bank_details / beneficial_owner_data unmasked. "
            "vendor_contact only; requires the vendor.bank_change.approve "
            "permission and a banking_justification."
        ),
    )
    banking_justification: str | None = Field(
        default=None,
        max_length=500,
        description=(
            "Why an unmasked bundle is needed (legal basis / ticket reference). "
            "Required when include_banking is true. PII-free — it is recorded "
            "in the audit trail."
        ),
    )
    step_up: MFAStepUpRequest | None = Field(
        default=None,
        description=(
            "Second-factor proof for an unmasked export: a current authenticator "
            "`code`, or a passkey `assertion` minted by POST "
            "/api/auth/mfa/step-up/passkey for operation `dsar_unmasked_export`. "
            "A `password` is ignored — it is not a second factor. Unused when "
            "include_banking is false."
        ),
    )


class DSARResponse(BaseModel):
    """The portable DSAR bundle + the request-tracking metadata."""

    request_id: str
    subject_type: str
    subject_id: str
    generated_at: str
    # Whether this bundle's banking fields are masked. Surfaced so a consumer
    # never has to infer it from the shape of the values.
    banking_disclosure: str = "masked"
    # The portable bundle: every PII field + related-record summary held about
    # the subject, grouped by source. Loosely typed by design.
    data: dict
    # Typed per-section record counts of ``data`` (section name → count), from
    # ``privacy_export.bundle_record_counts``. What a client summarises the
    # export from, so it never has to walk the bundle or quote server prose.
    record_counts: dict[str, int] = Field(default_factory=dict)
    # Whether ``data`` is everything held. The response caps each high-volume
    # section at ``privacy_export.MAX_EXPORT_ROWS``; ``complete`` is false when
    # any of them was cut, ``truncated_sections`` names which, and the whole set
    # — every section uncapped — is the download at ``full_bundle_url``
    # (``GET /api/privacy/dsar/{request_id}/bundle``). Art. 15 owes the subject
    # the whole set, so a cut is never the end of the answer (decisions §369).
    complete: bool = True
    truncated_sections: list[str] = Field(default_factory=list)
    full_bundle_url: str | None = None


class ErasureRequest(BaseModel):
    """Identify the subject to erase + an explicit confirmation flag.

    ``confirm`` must be ``true`` — erasure is destructive (irreversible PII
    redaction), so the caller acknowledges intent. ``note`` is an optional,
    PII-free operator note (e.g. the legal basis / ticket reference).
    """

    subject_type: str = Field(..., description=f"One of {SUBJECT_TYPE_VALUES}")
    identifier: str = Field(..., min_length=1, max_length=320)
    confirm: StrictBool = Field(..., description="Must be true to proceed")
    note: str | None = Field(default=None, max_length=500)


def _trimmed_reason(value: str) -> str:
    """A recorded reason, judged and kept trimmed: spaces pad past
    ``min_length`` and say nothing."""
    trimmed = value.strip()
    if len(trimmed) < 10:
        raise ValueError("reason must be at least 10 characters, not counting spaces")
    return trimmed


class ErasureOverrideRequest(BaseModel):
    """An admin's override of a deferred erasure
    (``POST /api/privacy/requests/{request_id}/override``, decisions §859).
    ``reason`` is why the workspace proceeds while records are still open; it
    is kept on the ``privacy.erasure.override`` audit row and as the note of
    the completed request in the history, so it names no one."""

    reason: str = Field(..., min_length=10, max_length=500)
    step_up: MFAStepUpRequest | None = Field(
        default=None,
        description=(
            "A current authenticator `code`, or a passkey `assertion` minted by "
            "/api/auth/mfa/step-up/passkey for operation `erasure_override`."
        ),
    )

    @field_validator("reason")
    @classmethod
    def _reason_says_something(cls, value: str) -> str:
        return _trimmed_reason(value)


#: Characters of an extension's reason, which is also emailed to the person.
EXTENSION_REASON_MAX = 500


class ErasureExtensionRequest(BaseModel):
    """An extension of the time to answer a deferred erasure
    (``POST /api/privacy/requests/{request_id}/extension``, decisions §867)."""

    reason: str = Field(
        ...,
        min_length=10,
        max_length=EXTENSION_REASON_MAX,
        description=(
            "Why more time is needed, written for the person: when the request is "
            "their own, it is emailed to them and their profile card shows it. "
            "Names no one. Kept on the request, not in the audit trail."
        ),
    )
    due: IsoDate = Field(
        ...,
        description=(
            "The new date the answer is due: after the current one, and at most "
            "three calendar months after the request was received."
        ),
    )

    @field_validator("reason")
    @classmethod
    def _reason_says_something(cls, value: str) -> str:
        return _trimmed_reason(value)


class UnattributedChangeRequestOut(BaseModel):
    """A change request an erasure could not attribute (decisions §954)."""

    request_id: str
    vendor_id: str
    change_type: str
    status: str


class ErasureResponse(BaseModel):
    request_id: str
    subject_type: str
    subject_id: str
    status: str  # completed | noop
    already_erased: bool
    fields_redacted: int
    # Non-identifying breakdown: which record kinds were touched + counts.
    record_counts: dict
    completed_at: str
    # Storage leg. `documents_failed > 0` means the erasure is INCOMPLETE and the
    # request should be re-run — surfaced rather than folded into the status, so
    # an operator sees it without reading the audit trail.
    documents_deleted: int = 0
    documents_retained: int = 0
    documents_failed: int = 0
    # Deleted invoices' folders (decisions §592) this pass could not empty, or
    # left to another drain. Not known to be the subject's, but may be: > 0
    # also means re-run.
    orphaned_objects_failed: int = 0
    # Always 0, kept so existing clients still parse the response. How many
    # passkeys a person had is a fact about their account, which a workspace
    # is not told (decisions §730, §732); the passkeys of an account
    # that is erased are still deleted.
    passkeys_deleted: int = 0
    # The subject's sessions in this workspace that the erasure ended.
    sessions_revoked: int = 0
    # An override was recorded with this erasure. False from the override route
    # when nothing was left to proceed past (decisions §876), so the page does
    # not claim a trail row that was not written.
    override_recorded: bool = False
    # A merged duplicate's erasure (decisions §954): change requests on the
    # vendor it was merged into whose origin nothing records (staged before
    # migration 0191), so the erasure left them. A person checks each against
    # the supplier. Ids and codes only, never the proposed value.
    unattributed_change_requests: list[UnattributedChangeRequestOut] = []


class AccountExportRequest(BaseModel):
    """The person's own request for what the platform holds about their
    account (``POST /api/auth/account/export``)."""

    step_up: MFAStepUpRequest | None = Field(
        default=None,
        description=(
            "The account's step-up: `password`, plus a current authenticator "
            "`code` or a passkey `assertion` (minted for operation "
            "`account_export`) when the account has a second factor."
        ),
    )


class AccountErasureRequest(BaseModel):
    """The person's own request to delete their account
    (``POST /api/auth/account/erasure``)."""

    confirm: StrictBool = Field(..., description="Must be true to proceed")
    step_up: MFAStepUpRequest | None = Field(
        default=None,
        description=(
            "The account's step-up: `password`, plus a current authenticator "
            "`code` or a passkey `assertion` (minted for operation "
            "`account_erasure`) when the account has a second factor."
        ),
    )


class AccountErasureResponse(BaseModel):
    """The account is erased. The session that asked is over with it."""

    status: str  # completed
    completed_at: str
    passkeys_deleted: int = 0
    sessions_revoked: int = 0
    # Documents of the last workspace that erasure deletes (the person's own,
    # not transaction evidence) and could not reach. Above zero, that
    # workspace's administrator finishes it by re-running the erasure there.
    documents_failed: int = 0
    orphaned_objects_failed: int = 0


class DataSubjectRequestSummary(BaseModel):
    """One row of the request-history list — strictly PII-free."""

    id: str
    request_type: str
    subject_type: str
    subject_id: str | None
    status: str
    requested_by: str | None
    fields_redacted: int
    record_counts: dict | None
    note: str | None
    created_at: datetime | None
    completed_at: datetime | None
    # A deferred erasure only: the date an answer to the person is due, one
    # calendar month after it was received, or the date an admin extended it
    # to (decisions §866, §867, ``erasure_deferral_notices.answer_term``).
    # None on every other row.
    answer_due: date | None = None
    # A deferred erasure only: one month after receipt, the day by which the
    # person must have been told of an extension.
    extension_tell_by: date | None = None
    # A deferred erasure only: the last day to answer (``answer_due``, on the
    # UTC date) has passed.
    answer_overdue: bool = False
    # A deferred erasure only: the person is no longer a member here (an admin
    # deleted them, they were removed or left, or their account was erased and
    # this workspace's own request was not). No open record holds the erasure
    # any more, but it has NOT been carried out: what the workspace holds of
    # them is still there until it is asked for again (decisions §876).
    subject_removed: bool = False
    # Why an extension recorded now would be refused whatever its date, as the
    # coded refusal ``POST /requests/{id}/extension`` answers with; None when
    # one can be recorded, and on every row that is not a deferred erasure.
    extension_refusal: dict | None = None
    # The latest date an extension recorded now may set; None when none can be.
    extendable_until: date | None = None
    # The extension in force, if one was recorded (kept once answered).
    extended_due: date | None = None
    extended_at: datetime | None = None
    extension_reason: str | None = None
    # When the email telling the person of the extension in force was accepted
    # for sending (decisions §874). None: not known to be sent, so the admin
    # tells them; always None on a workspace's own request, which emails nobody.
    extension_emailed_at: datetime | None = None
    # A merged duplicate's erasure (decisions §954, §964): the change requests
    # it could not attribute, as its response listed them, kept on the row so
    # the history still names them. Ids and codes only. None on a row that
    # stored no list (one written before §964 keeps only its count,
    # ``record_counts.change_requests_origin_unknown``).
    unattributed_change_requests: list[UnattributedChangeRequestOut] | None = None

    @classmethod
    def from_row(
        cls, row, *, account_erased: bool = False, member: bool = True
    ) -> DataSubjectRequestSummary:
        from app.api.refusals import (
            erasure_extension_not_deferred_detail,
            erasure_extension_refusal,
        )
        from app.services.erasure_deferral_notices import answer_term, carried_out_elsewhere
        from app.services.unattributed_change_requests import recorded_on_history

        term = answer_term(row)
        today = utc_today()
        counts, unattributed = recorded_on_history(row.record_counts)
        done = carried_out_elsewhere(row, account_erased=account_erased)
        refusal = None
        if term:
            refusal = (
                erasure_extension_not_deferred_detail()
                if done
                else erasure_extension_refusal(term, today)
            )
        return cls(
            id=str(row.id),
            request_type=row.request_type,
            subject_type=row.subject_type,
            subject_id=str(row.subject_id) if row.subject_id else None,
            status=row.status,
            requested_by=str(row.requested_by) if row.requested_by else None,
            fields_redacted=row.fields_redacted,
            record_counts=counts,
            note=row.note,
            created_at=row.created_at,
            completed_at=row.completed_at,
            answer_due=term.due if term else None,
            extension_tell_by=term.tell_by if term else None,
            answer_overdue=bool(term and not done and term.overdue(today)),
            subject_removed=bool(term and not done and (account_erased or not member)),
            extension_refusal=refusal,
            extendable_until=term.ceiling if term and refusal is None else None,
            extended_due=row.extended_due,
            extended_at=row.extended_at,
            extension_reason=row.extension_reason,
            extension_emailed_at=row.extension_emailed_at,
            unattributed_change_requests=(
                [UnattributedChangeRequestOut(**item) for item in unattributed]
                if unattributed is not None
                else None
            ),
        )


class DataSubjectRequestList(BaseModel):
    total: int
    requests: list[DataSubjectRequestSummary]

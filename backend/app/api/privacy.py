"""GDPR / CCPA privacy endpoints (`/api/privacy`) — DSAR export + erasure.

Two coupled data-subject rights, both **admin-only** (the privacy-officer
privilege) and both audited into the tenant's append-only trail. This router
is a WORKSPACE's surface: for an employee it exports and erases this
workspace's records of the person, never another workspace's and never the
person's sign-in account when other workspaces use it (decisions §730,
§732). The person's own export and account deletion are
``api/account_privacy`` (``/api/auth/account``).

- ``POST /privacy/dsar`` — assemble everything held about a data subject into a
  portable JSON bundle (GDPR Art. 15 / CCPA right-to-know). Audited
  ``privacy.dsar_export``. **Banking fields are masked by default**; an
  unmasked bundle needs ``include_banking`` + the
  ``vendor.bank_change.approve`` permission + a written justification + a
  second-factor step-up proof, and writes its OWN audit row
  (``privacy.dsar_export.unmasked``).
- ``POST /privacy/erasure`` — irreversibly redact the subject's PII while
  PRESERVING the immutable financial + audit record (GDPR Art. 17 / CCPA
  right-to-delete). Legally-required retention wins for transactional rows: we
  redact PII text fields and keep the money trail. Audited ``privacy.erasure``.
  Idempotent — re-running on an already-erased subject is a safe no-op. It also
  deletes the subject's sole-subject documents from object storage and ends
  their sessions here (and, when the account itself is erased, their passkey
  rows and every session); what is deleted vs retained is decided
  in ``services/privacy_documents`` and published in ``backend/docs/privacy.md``.
- ``GET /privacy/dsar/{request_id}/bundle`` — the COMPLETE bundle for an
  export already requested, every section uncapped, streamed as a JSON file.
  The ``POST`` response caps each high-volume section; this is where the rest
  of the subject's data is (GDPR Art. 15 owes all of it). Audited
  ``privacy.dsar_export.full_bundle``. Always masked — see the route.
- ``GET /privacy/requests`` — the privacy officer's request history (PII-free).

Subjects span the control plane (``User``) and the tenant DB (``VendorUser``,
``Vendor`` contacts). Tenant isolation is enforced by the injected ``get_tenant``
/ ``get_tenant_db`` chokepoint (which cross-checks the JWT ``org`` claim) plus
filtering every query by ``organization_id`` — a DSAR / erasure for one subject
can never reach another subject's or another tenant's data.

**PII-out-of-logs:** the audit row and the persisted ``DataSubjectRequest`` row
record only the resolved subject UUID + type + non-identifying counts — never the
raw email / tax-id / bank details. The DSAR bundle itself is returned in the HTTP
response and never written to a log or to the request-tracking table.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Annotated

from fastapi import APIRouter, Depends, Header, HTTPException, status
from fastapi.responses import StreamingResponse
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.auth import require_sensitive_step_up
from app.api.deps import ROLE_ADMIN, require_roles
from app.api.openapi_refusals import refusal_responses
from app.api.permissions import PERM_VENDOR_BANK_CHANGE_APPROVE
from app.api.refusals import (
    ERASURE_OVERRIDE_NOT_DEFERRED,
    ERASURE_OVERRIDE_NOT_DEFERRED_MESSAGE,
    ERASURE_REPORT_BEING_SENT,
    ERASURE_REPORT_BEING_SENT_MESSAGE,
    coded_refusal,
    erasure_extension_date_out_of_range_detail,
    erasure_extension_not_deferred_detail,
    erasure_extension_refusal,
    erasure_open_records_detail,
    erasure_override_blocked_detail,
)
from app.database import get_control_db
from app.models.data_subject_request import (
    REQUEST_DSAR_EXPORT,
    REQUEST_ERASURE,
    STATUS_COMPLETED,
    STATUS_DEFERRED,
    STATUS_NOOP,
    SUBJECT_TYPES,
    SUBJECT_USER,
    SUBJECT_VENDOR_CONTACT,
    DataSubjectRequest,
)
from app.models.membership import Membership
from app.models.organization import Organization
from app.models.user import User
from app.schemas.auth import STEP_UP_OPERATION_DSAR_UNMASKED, STEP_UP_OPERATION_ERASURE_OVERRIDE
from app.schemas.privacy import (
    DataSubjectRequestList,
    DataSubjectRequestSummary,
    DSARRequest,
    DSARResponse,
    ErasureExtensionRequest,
    ErasureOverrideRequest,
    ErasureRequest,
    ErasureResponse,
    UnattributedChangeRequestOut,
)
from app.services import partner_staff
from app.services.admin_lockout import LAST_ADMIN_MESSAGE, LastAdminLockout
from app.services.audit_dispatch import dispatch_audit
from app.services.erasure_deferral_notices import (
    answer_term,
    asked_by_the_person,
    carried_out_elsewhere,
    email_erasure_extended,
)
from app.services.privacy_erasure import (
    OverrideBlocked,
    erase_subject,
    override_blockers_holding,
    record_deferred_erasure,
    settle_deferred_erasures,
)
from app.services.privacy_export import (
    BankingDisclosureNotPermitted,
    SubjectNotFound,
    build_dsar_bundle,
    bundle_record_counts,
    resolve_subject_id,
    stream_full_dsar_bundle,
    truncated_sections,
)
from app.services.scheduled_reports import ReportBeingSent
from app.services.segregation_holds import HeldByOpenRecords
from app.services.unattributed_change_requests import history_record_counts
from app.tenant import get_tenant, get_tenant_db
from app.utils.spooled_export import drain_spool, spool_body

router = APIRouter(prefix="/privacy", tags=["privacy"])

#: An erasure would leave this workspace with no active admin.
ERASURE_LAST_ADMIN = "erasure_last_admin"


def _validate_subject_type(subject_type: str) -> None:
    if subject_type not in SUBJECT_TYPES:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=f"Unknown subject_type '{subject_type}'; valid: {list(SUBJECT_TYPES)}",
        )


def _authorize_banking_disclosure(body: DSARRequest, user: User) -> None:
    """Gate the unmasked-banking variant of a DSAR bundle.

    Three conditions, all checked before any data is read:

    * the caller holds ``vendor.bank_change.approve`` — the granular permission
      that already gates APPROVING a bank-detail change. Reading every payee
      coordinate out into a file is the same asset as redirecting where the money
      goes, so it answers to the same duty. ``require_permission`` is not used as
      a route dependency here because the flag, not the route, is what needs
      gating: a routine masked DSAR must stay available to any admin;
    * a written ``banking_justification``, because an unmasked bundle is meant to
      be a deliberate act with a reason attached, not a default;
    * the subject is a ``vendor_contact`` — nothing else has bank details, and a
      silently-ignored flag would leave the operator unable to tell a masked
      bundle from an unmasked one.

    NOTE ON REACH: ``ROLE_ADMIN`` resolves to every permission in the catalogue,
    so on the four stock system roles the permission admits exactly the callers
    the route already admits — it is what makes the control configurable (an org
    that splits duties with a custom admin-equivalent role can deny this without
    denying DSARs), not what makes it bite. What makes it bite on a stock admin
    is the second-factor proof the route demands next
    (``api/auth.require_sensitive_step_up``): a stolen session, or a password
    alone, cannot produce a full account number.
    """
    if not body.include_banking:
        return
    if body.subject_type != SUBJECT_VENDOR_CONTACT:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="include_banking applies to vendor_contact subjects only",
        )
    if not (body.banking_justification or "").strip():
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="banking_justification is required when include_banking is true",
        )
    held = getattr(user, "effective_permissions", frozenset())
    if PERM_VENDOR_BANK_CHANGE_APPROVE not in held:
        # PII-free, and it names the permission so the caller can ask for it.
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=(
                "An unmasked banking disclosure requires the "
                f"'{PERM_VENDOR_BANK_CHANGE_APPROVE}' permission"
            ),
        )


# A missing proof is the routine first leg of every unmasked export — the SPA
# sends without one and collects it on this refusal — so recording it would
# bury the attempts that matter under every legitimate export.
_UNAUDITED_STEP_UP_REFUSALS = frozenset({"sensitive_step_up_required"})


async def _audit_refused_unmasked_export(
    db: AsyncSession,
    *,
    org: Organization,
    user: User,
    body: DSARRequest,
    exc: HTTPException,
) -> None:
    """Put a refused unmasked-banking export on the TENANT trail.

    A failed proof already writes `auth.mfa.step_up.failure`, but that row lives
    on the account's auth trail with no subject and no tenant, so "who kept
    trying to pull this supplier's full account number" would otherwise leave
    nothing an incident review of this tenant could find. One row per refused
    attempt that reached the second-factor gate — a proof that did not verify,
    an account with no factor, MFA unavailable — never the routine
    proof-not-yet-sent prompt. PII-free: the refusal code and, for the
    `vendor_contact` subject this path is restricted to, the vendor id when it
    parses as one; never the justification's echo of anything else.
    """
    detail = exc.detail if isinstance(exc.detail, dict) else {}
    code = detail.get("code")
    if code in _UNAUDITED_STEP_UP_REFUSALS:
        return
    try:
        vendor_id: uuid.UUID | None = uuid.UUID(body.identifier.strip())
    except ValueError:
        vendor_id = None
    await dispatch_audit(
        db,
        correlation_id=uuid.uuid4(),
        organization_id=org.id,
        actor_id=user.id,
        action="privacy.dsar_export.unmasked_refused",
        # Keyed to the vendor asked about when the identifier names one, so the
        # attempts against one supplier group together; else to the org.
        entity_type="vendor" if vendor_id else "organization",
        entity_id=vendor_id or org.id,
        details={
            "subject_type": body.subject_type,
            "subject_id": str(vendor_id) if vendor_id else None,
            "refusal": code,
        },
    )
    await db.commit()


@router.post(
    "/dsar",
    response_model=DSARResponse,
    responses=refusal_responses(
        {400: "The second factor did not verify.", 404: "No such person in this workspace."}
    ),
)
async def dsar_export(
    body: DSARRequest,
    org: Organization = Depends(get_tenant),
    db: AsyncSession = Depends(get_tenant_db),
    control_db: AsyncSession = Depends(get_control_db),
    user: User = Depends(require_roles(ROLE_ADMIN)),
    host: Annotated[str | None, Header()] = None,
):
    """Assemble a portable bundle of everything held about a data subject.

    Admin only. The request itself is audited (``privacy.dsar_export``) and
    recorded in ``data_subject_requests`` — both PII-free (subject UUID + type +
    counts only). The bundle is returned in the body, never logged or stored.

    Banking fields are MASKED unless ``include_banking`` is set, the caller
    clears ``_authorize_banking_disclosure``, and ``body.step_up`` carries a
    second-factor proof (``require_sensitive_step_up``) — in which case a
    second, separately-actioned audit row records the disclosure, its
    justification and which proof authorized it. Every check runs before any
    subject data is read.
    """
    _validate_subject_type(body.subject_type)
    _authorize_banking_disclosure(body, user)
    step_up_proof: str | None = None
    if body.include_banking:
        try:
            step_up_proof = await require_sensitive_step_up(
                user,
                body.step_up,
                db=control_db,
                operation=STEP_UP_OPERATION_DSAR_UNMASKED,
                host=host,
            )
        except HTTPException as exc:
            await _audit_refused_unmasked_export(db, org=org, user=user, body=body, exc=exc)
            raise
    now = datetime.now(UTC)

    try:
        subject_id = await resolve_subject_id(
            subject_type=body.subject_type,
            identifier=body.identifier,
            organization_id=org.id,
            control_db=control_db,
            tenant_db=db,
        )
        # Recorded before the bundle is read, in the transaction that commits
        # below, because this export is itself a request about the subject:
        # its own `privacy_requests` lists it, as the download made from it
        # does (decisions §879). A bundle that cannot be built rolls it back.
        request_row = DataSubjectRequest(
            id=uuid.uuid4(),
            organization_id=org.id,
            request_type=REQUEST_DSAR_EXPORT,
            subject_type=body.subject_type,
            subject_id=subject_id,
            status=STATUS_COMPLETED,
            requested_by=user.id,
            # Asked and answered in this one call. Left to the column default,
            # `created_at` is the transaction's start, which can fall after `now`.
            created_at=now,
            completed_at=now,
            # The justification rides the request row too, so the privacy officer's
            # own history (`GET /privacy/requests`) shows which exports were
            # unmasked and why without cross-referencing the audit trail.
            note=(
                f"unmasked banking disclosure: {(body.banking_justification or '').strip()[:400]}"
                if body.include_banking
                else None
            ),
        )
        db.add(request_row)
        await db.flush()
        bundle = await build_dsar_bundle(
            subject_type=body.subject_type,
            subject_id=subject_id,
            organization_id=org.id,
            control_db=control_db,
            tenant_db=db,
            include_banking=body.include_banking,
        )
    except BankingDisclosureNotPermitted as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(exc)
        ) from exc
    except SubjectNotFound as exc:
        # Same shape regardless of WHY (wrong tenant vs. truly absent) so the
        # response can't be used to probe which subjects exist in other tenants.
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Subject not found"
        ) from exc

    cut = truncated_sections(bundle)
    request_row.record_counts = bundle.get("counts")

    # Append-only audit row — PII-free: subject UUID + type, never the email /
    # tax-id / bank details that the bundle itself carries.
    await dispatch_audit(
        db,
        correlation_id=uuid.uuid4(),
        organization_id=org.id,
        actor_id=user.id,
        action="privacy.dsar_export",
        entity_type="data_subject_request",
        entity_id=request_row.id,
        details={
            "subject_type": body.subject_type,
            "subject_id": str(subject_id),
            "banking_disclosure": "unmasked" if body.include_banking else "masked",
            # Section NAMES only — whether the inline bundle was the whole set,
            # and which parts the subject has to fetch from the full bundle.
            "complete": not cut,
            "truncated_sections": cut,
        },
    )

    # A SEPARATE, separately-named audit row for the unmasked variant. Folding it
    # into a field of the row above would make "who pulled a supplier's full
    # account number" a JSONB filter rather than an action anyone can grep for,
    # and this is the row an incident review goes looking for. PII-free: the
    # justification is an operator note, never subject data.
    if body.include_banking:
        await dispatch_audit(
            db,
            correlation_id=uuid.uuid4(),
            organization_id=org.id,
            actor_id=user.id,
            action="privacy.dsar_export.unmasked",
            entity_type="data_subject_request",
            entity_id=request_row.id,
            details={
                "subject_type": body.subject_type,
                "subject_id": str(subject_id),
                "disclosed": ["bank_details", "beneficial_owner_data"],
                "justification": (body.banking_justification or "").strip()[:500],
                # Which second factor authorized it — `totp` / `passkey`, or
                # `mfa_off_local` when a non-deployed environment runs with the
                # MFA master switch off and the gate was skipped.
                "step_up": step_up_proof,
            },
        )
    await db.commit()

    return DSARResponse(
        request_id=str(request_row.id),
        subject_type=body.subject_type,
        subject_id=str(subject_id),
        generated_at=now.isoformat(),
        banking_disclosure="unmasked" if body.include_banking else "masked",
        data=bundle,
        record_counts=bundle_record_counts(bundle),
        complete=not cut,
        truncated_sections=cut,
        full_bundle_url=f"/api/privacy/dsar/{request_row.id}/bundle",
    )


@router.get(
    "/dsar/{request_id}/bundle",
    responses=refusal_responses({404: "No such request, or the person is gone."}),
)
async def dsar_full_bundle(
    request_id: uuid.UUID,
    org: Organization = Depends(get_tenant),
    db: AsyncSession = Depends(get_tenant_db),
    control_db: AsyncSession = Depends(get_control_db),
    user: User = Depends(require_roles(ROLE_ADMIN)),
) -> StreamingResponse:
    """The complete DSAR bundle for an export already requested — nothing capped.

    ``POST /privacy/dsar`` caps each high-volume section at
    ``MAX_EXPORT_ROWS`` because it is built whole in memory on the event loop;
    a supplier with years of invoices would otherwise make that response
    unbounded. GDPR Art. 15 owes the subject every row, so this route is where
    the rest is: the same sections, read off server-side cursors and rendered
    in bounded chunks (``privacy_export.stream_full_dsar_bundle``), spooled to
    an anonymous temp file (``utils/spooled_export``) and streamed back as a
    JSON attachment. Nothing is written to object storage: a stored bundle is a
    full copy of a subject's PII in a bucket under Object Lock, which a later
    erasure of the same subject could not remove (decisions §369).

    Admin only, like every privacy route; the request must be a
    ``dsar_export`` in this org (anything else is the same opaque 404). Banking
    is always MASKED here: the ``vendor`` record is the only section carrying
    it and it is never capped, so an unmasked disclosure stays the
    ``POST``'s — behind its permission, justification and second-factor proof —
    and this download unlocks nothing that gate guards.

    Order of operations: the whole body is rendered into the spool, THEN the
    ``privacy.dsar_export.full_bundle`` audit row is committed, THEN both
    sessions are released and the bytes start. A database error while
    rendering is a clean 500 with no audit row and no data sent; no data
    leaves without its audit row.
    """
    request_row = (
        await db.execute(
            select(DataSubjectRequest).where(
                DataSubjectRequest.id == request_id,
                DataSubjectRequest.organization_id == org.id,
                DataSubjectRequest.request_type == REQUEST_DSAR_EXPORT,
            )
        )
    ).scalar_one_or_none()
    if request_row is None or request_row.subject_id is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Request not found")

    generated_at = datetime.now(UTC)
    summary: dict = {}
    chunks = stream_full_dsar_bundle(
        subject_type=request_row.subject_type,
        subject_id=request_row.subject_id,
        organization_id=org.id,
        control_db=control_db,
        tenant_db=db,
        envelope={
            "request_id": str(request_row.id),
            "subject_type": request_row.subject_type,
            "subject_id": str(request_row.subject_id),
            "generated_at": generated_at.isoformat(),
        },
        summary=summary,
    )
    try:
        spool = await spool_body(chunks)
    except SubjectNotFound as exc:
        # The subject was deleted since the export was requested.
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Subject not found"
        ) from exc

    try:
        # PII-free: the subject's UUID + type and per-section tallies.
        await dispatch_audit(
            db,
            correlation_id=uuid.uuid4(),
            organization_id=org.id,
            actor_id=user.id,
            action="privacy.dsar_export.full_bundle",
            entity_type="data_subject_request",
            entity_id=request_row.id,
            details={
                "subject_type": request_row.subject_type,
                "subject_id": str(request_row.subject_id),
                "banking_disclosure": "masked",
                "record_counts": summary.get("record_counts", {}),
            },
        )
        await db.commit()
        await db.close()
        await control_db.close()
    except BaseException:
        spool.close()
        raise

    filename = f"dsar-{request_row.id}.json"
    return StreamingResponse(
        drain_spool(spool),
        media_type="application/json",
        headers={
            "Content-Disposition": f'attachment; filename="{filename}"',
            # A subject's personal data: no shared or browser cache keeps it.
            "Cache-Control": "no-store",
        },
    )


@router.post(
    "/erasure",
    response_model=ErasureResponse,
    responses=refusal_responses(
        {
            404: "No such person in this workspace.",
            409: "Open records, a report being sent or the last-admin rule hold the erasure.",
        }
    ),
)
async def erasure(
    body: ErasureRequest,
    org: Organization = Depends(get_tenant),
    db: AsyncSession = Depends(get_tenant_db),
    control_db: AsyncSession = Depends(get_control_db),
    user: User = Depends(require_roles(ROLE_ADMIN)),
):
    """Irreversibly redact a subject's PII; preserve the financial + audit trail.

    Admin only. ``confirm`` must be true. Redacts PII text fields in place and
    NEVER touches a money field or an ``audit_log`` row (it writes a NEW audit
    row instead). Idempotent — re-running on an already-erased subject returns a
    ``noop`` status with no further change.

    For a ``user`` this is the WORKSPACE's act, and it reaches this workspace
    only (decisions §732). A person whose account no other workspace uses
    has the account erased with it; one whose account other workspaces use
    has this workspace's membership and records erased, by the same rules, and
    the account left as it is. The response and the audit row are the same in
    both cases: neither says which happened. Refused (409) for this
    workspace's owner, for a party to its open backed ownership claim, and
    for its last active admin. Deferred (409 ``erasure_open_records``, with
    counts per kind in ``params.holds``) while open records still rest on the
    person's account id: unpaid invoices they entered or approved, approvals
    waiting on them, a payment run they created, a review waiting for a second
    person (``services/segregation_holds``, decisions §754). The deferral is
    recorded (a ``deferred`` request row and a ``privacy.erasure.deferred``
    audit row); the workspace deactivates the member meanwhile and asks again
    once the records are settled. Deleting the account itself is the person's
    own request (``api/account_privacy``).
    """
    _validate_subject_type(body.subject_type)
    if not body.confirm:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="confirm must be true to perform an erasure",
        )
    now = datetime.now(UTC)

    try:
        subject_id = await resolve_subject_id(
            subject_type=body.subject_type,
            identifier=body.identifier,
            organization_id=org.id,
            control_db=control_db,
            tenant_db=db,
        )
    except SubjectNotFound as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Subject not found"
        ) from exc
    return await _erase_and_record(
        subject_type=body.subject_type,
        subject_id=subject_id,
        note=body.note,
        org=org,
        db=db,
        control_db=control_db,
        user=user,
        now=now,
    )


async def _erase_and_record(
    *,
    subject_type: str,
    subject_id: uuid.UUID,
    note: str | None,
    org: Organization,
    db: AsyncSession,
    control_db: AsyncSession,
    user: User,
    now: datetime,
    override: dict | None = None,
) -> ErasureResponse:
    """Run the erasure and write its request row and audit rows: the body of
    ``POST /privacy/erasure``, shared with an admin's override of a deferral
    (``override``: the deferred request, the reason, what was outstanding and
    the proof, decisions §859), which proceeds past open records an override
    may pass and writes a ``privacy.erasure.override`` row beside the
    erasure's own."""
    try:
        result = await erase_subject(
            subject_type=subject_type,
            subject_id=subject_id,
            organization_id=org.id,
            control_db=control_db,
            tenant_db=db,
            now=now,
            actor_id=user.id,
            override_open_records=override is not None,
        )
    except OverrideBlocked as exc:
        # Something an override may not pass appeared since the route's own
        # read; nothing was changed.
        await control_db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=erasure_override_blocked_detail(exc.blockers),
        ) from None
    except SubjectNotFound as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Subject not found"
        ) from exc
    except LastAdminLockout as exc:
        # The same refusal every other removal of the last admin answers, and
        # about this workspace alone.
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=coded_refusal(ERASURE_LAST_ADMIN, LAST_ADMIN_MESSAGE),
        ) from exc
    except ReportBeingSent:
        # A report that lists the person is mid-send, and its row is not
        # waited for while their account and workspace rows are held. Nothing
        # was erased and nothing is recorded: the admin asks again.
        await control_db.rollback()
        await db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=coded_refusal(ERASURE_REPORT_BEING_SENT, ERASURE_REPORT_BEING_SENT_MESSAGE),
        ) from None
    except HeldByOpenRecords as exc:
        # Deferred, not refused for good (decisions §754). Nothing was
        # changed or deleted; the request and why it waits are recorded, so
        # the workspace can show the person it was received and what it is
        # waiting for.
        # Read before the rollback expires them.
        org_id, admin_id = org.id, user.id
        await control_db.rollback()
        # A hand-over refused late leaves the report lists already changed on
        # this session, which the commit below must not keep.
        await db.rollback()
        await record_deferred_erasure(
            db,
            organization_id=org_id,
            subject_id=subject_id,
            requested_by=admin_id,
            holds=exc.holds,
            note=note,
        )
        await db.commit()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=erasure_open_records_detail(exc.holds),
        ) from None

    if override and await _account_erased_at(control_db, subject_id) not in (None, now):
        # The account was erased before this ran (the person's own deletion
        # from another workspace landed since the route's read): nothing was
        # proceeded past, so this is a plain completion.
        override, note = None, None

    req_status = STATUS_NOOP if result.already_erased else STATUS_COMPLETED

    request_row = DataSubjectRequest(
        id=uuid.uuid4(),
        organization_id=org.id,
        request_type=REQUEST_ERASURE,
        subject_type=subject_type,
        subject_id=subject_id,
        status=req_status,
        requested_by=user.id,
        completed_at=now,
        record_counts=history_record_counts(
            result.record_counts, result.unattributed_change_requests
        ),
        fields_redacted=result.fields_redacted,
        note=note,
    )
    db.add(request_row)
    # An earlier request for this person that was waiting on open records is
    # answered by this one: closed here, in the same transaction, so the
    # history does not go on showing it as waiting (decisions §765).
    deferred_closed = (
        await settle_deferred_erasures(db, organization_id=org.id, subject_id=subject_id, now=now)
        if subject_type == SUBJECT_USER
        else 0
    )

    # Append-only audit row. PII-free: subject UUID + type + counts only. The
    # storage + auth legs are recorded here too — "we deleted N documents and
    # revoked M sessions" is the evidence that an Art. 17 request was honoured
    # beyond the database, and `documents_failed` is what says it was not.
    correlation_id = uuid.uuid4()
    await dispatch_audit(
        db,
        correlation_id=correlation_id,
        organization_id=org.id,
        actor_id=user.id,
        action="privacy.erasure",
        entity_type="data_subject_request",
        entity_id=request_row.id,
        details={
            "subject_type": subject_type,
            "subject_id": str(subject_id),
            "status": req_status,
            "fields_redacted": result.fields_redacted,
            "documents_deleted": result.documents_deleted,
            "documents_retained": result.documents_retained,
            "documents_failed": result.documents_failed,
            "orphaned_objects_failed": result.orphaned_objects_failed,
            # No passkey count: that is a fact about the person's account,
            # which a workspace's trail is not told (decisions §732).
            "sessions_revoked": result.sessions_revoked,
            **({"deferred_requests_closed": deferred_closed} if deferred_closed else {}),
            # Requests on the canonical this merged duplicate's erasure could
            # not attribute, for a person to check (§954): ids and codes only.
            **(
                {
                    "unattributed_change_requests": [
                        r.as_detail() for r in result.unattributed_change_requests
                    ]
                }
                if result.unattributed_change_requests
                else {}
            ),
            **({"override_of": override["request_id"]} if override else {}),
        },
    )
    if override:
        # The override's own row (decisions §859): which deferral it answered,
        # why, what was still open when it proceeded (counts only) and which
        # proof authorized it. The records counted keep the person's id.
        await dispatch_audit(
            db,
            correlation_id=correlation_id,
            organization_id=org.id,
            actor_id=user.id,
            action="privacy.erasure.override",
            entity_type="data_subject_request",
            entity_id=uuid.UUID(override["request_id"]),
            details={
                "subject_type": subject_type,
                "subject_id": str(subject_id),
                "erasure_request_id": str(request_row.id),
                "reason": override["reason"],
                "held_by": override["held_by"],
                "step_up": override["step_up"],
            },
        )
    # A pending bank / tax-ID change the erasure closed gets the SAME audit
    # action an AP rejection writes (`api/vendors.reject_change_request`), on
    # the vendor's own trail, so a reader of that request's history sees it
    # closed and why — not only a count on the erasure's row. The actor is the
    # admin who ran the erasure; `reviewed_by_user_id` stays NULL on the row.
    for request_id, vendor_id, change_type in result.closed_change_requests:
        await dispatch_audit(
            db,
            correlation_id=correlation_id,
            organization_id=org.id,
            actor_id=user.id,
            action=f"vendor.{change_type}_change_rejected",
            entity_type="vendor",
            entity_id=vendor_id,
            details={
                "request_id": str(request_id),
                "change_type": change_type,
                "reason": "privacy_erasure",
                "data_subject_request_id": str(request_row.id),
            },
        )
    # Cross-DB write without 2PC (control plane + tenant DB). Commit the
    # tenant-side audit + request rows FIRST, then the control-plane PII
    # mutation. If the control commit then fails, the subject is NOT yet erased
    # (control rolls back) and a re-run re-attempts cleanly. Committing control
    # first would, on a tenant-commit failure, leave the PII erased with no audit
    # evidence — and the idempotency tombstone would suppress the audit on every
    # retry. An append-only audit row that slightly precedes its
    # (retried-to-success) mutation is the safe trade; the reverse loses the
    # regulated record permanently. For vendor_* subjects control_db has no
    # pending change, so its commit is a harmless no-op.
    await db.commit()
    await control_db.commit()
    # A partner workspace's erasure of its own staffer ended that staffer's
    # memberships in its clients too; their sessions there end now.
    if result.ended_elsewhere:
        await partner_staff.revoke_ended_sessions(result.ended_elsewhere)

    return ErasureResponse(
        request_id=str(request_row.id),
        subject_type=subject_type,
        subject_id=str(subject_id),
        status=req_status,
        already_erased=result.already_erased,
        fields_redacted=result.fields_redacted,
        record_counts=result.record_counts,
        completed_at=now.isoformat(),
        documents_deleted=result.documents_deleted,
        documents_retained=result.documents_retained,
        documents_failed=result.documents_failed,
        orphaned_objects_failed=result.orphaned_objects_failed,
        # Always 0 (see `ErasureResponse.passkeys_deleted`).
        passkeys_deleted=0,
        sessions_revoked=result.sessions_revoked,
        override_recorded=override is not None,
        unattributed_change_requests=[
            UnattributedChangeRequestOut(**r.as_detail())
            for r in result.unattributed_change_requests
        ],
    )


async def _account_erased_at(control_db: AsyncSession, subject_id: uuid.UUID) -> datetime | None:
    """When the account was erased, or None while it stands. A deferral can
    outlive its account: the person deletes it from another workspace, whose
    close of this row is best effort."""
    return (
        await control_db.execute(select(User.erased_at).where(User.id == subject_id))
    ).scalar_one_or_none()


async def _members_among(
    control_db: AsyncSession, organization_id: uuid.UUID, subject_ids: set[uuid.UUID]
) -> set[uuid.UUID]:
    """Which of these ids still hold a membership here, active or ended. One
    that does not was deleted, removed or left: nothing holds its erasure any
    more, and nothing of it has been carried out (decisions §876)."""
    if not subject_ids:
        return set()
    return set(
        (
            await control_db.execute(
                select(Membership.user_id).where(
                    Membership.organization_id == organization_id,
                    Membership.user_id.in_(subject_ids),
                )
            )
        ).scalars()
    )


async def _lock_deferred_erasure(
    db: AsyncSession,
    organization_id: uuid.UUID,
    request_id: uuid.UUID,
    *,
    otherwise: dict,
    lock: bool = True,
) -> DataSubjectRequest:
    """The deferred erasure of a member an admin acts on, locked until the
    caller commits (``lock=False`` only reads it). 404 for a request this
    workspace does not hold; 409 with ``otherwise`` for one that is not (or no
    longer) a deferred erasure."""
    stmt = select(DataSubjectRequest).where(
        DataSubjectRequest.id == request_id,
        DataSubjectRequest.organization_id == organization_id,
    )
    if lock:
        # Fresh: the caller may have read it unlocked first.
        stmt = stmt.with_for_update().execution_options(populate_existing=True)
    row = (await db.execute(stmt)).scalar_one_or_none()
    if row is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Request not found")
    if (
        row.request_type != REQUEST_ERASURE
        or row.subject_type != SUBJECT_USER
        or row.status != STATUS_DEFERRED
    ):
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=otherwise)
    return row


@router.post(
    "/requests/{request_id}/extension",
    response_model=DataSubjectRequestSummary,
    responses=refusal_responses(
        {404: "No such request.", 409: "The request is not deferred, or cannot be extended again."}
    ),
)
async def extend_deferred_erasure(
    request_id: uuid.UUID,
    body: ErasureExtensionRequest,
    org: Organization = Depends(get_tenant),
    db: AsyncSession = Depends(get_tenant_db),
    control_db: AsyncSession = Depends(get_control_db),
    user: User = Depends(require_roles(ROLE_ADMIN)),
):
    """Record that the workspace takes longer to answer a deferred erasure
    (GDPR Art. 12(3), decisions §867).

    Admin only, as the erasure and its override. No second factor, unlike the
    override: this erases and discloses nothing, is bounded by the law's own
    ceiling, and an admin without a factor must not miss the month for it.

    ``due`` is after the date the answer is due now and at most three calendar
    months after receipt (422 ``erasure_extension_date_out_of_range``). Refused
    (409 ``erasure_extension_too_late``) once the first month is over: the
    person has to be told of an extension, and why, within that month, so a
    later one is not an extension the workspace can rely on. Refused too
    (409 ``erasure_extension_at_limit``) once it is at the ceiling.

    When the request is the person's own, they are emailed the new date and the
    reason once the extension has committed (decisions §874). The send is
    awaited, so the answer says whether the mail service took it
    (``extension_emailed_at``); one that fails leaves the extension standing
    and the field null, and the workspace tells them itself. A workspace's own
    request emails nobody.

    The audit row carries the dates and never the reason, which is written for
    the person and may address them; the reason stays on the request.
    """
    not_deferred = erasure_extension_not_deferred_detail()
    row = await _lock_deferred_erasure(db, org.id, request_id, otherwise=not_deferred)
    erased = await _account_erased_at(control_db, row.subject_id) is not None
    if carried_out_elsewhere(row, account_erased=erased):
        # The person's own request, carried out from another workspace, this
        # row not closed yet: there is no answer left to put off. This
        # workspace's own request still has its records to erase (§869).
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=not_deferred)
    # Read after the lock, so a request that waited past midnight, or behind
    # another extension, is judged on what is true now.
    now = datetime.now(UTC)
    term = answer_term(row)
    if refusal := erasure_extension_refusal(term, now.date()):
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=refusal)
    if not term.due < body.due <= term.ceiling:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=erasure_extension_date_out_of_range_detail(after=term.due, latest=term.ceiling),
        )
    row.extended_due = body.due
    row.extension_reason = body.reason
    row.extended_at = now
    row.extended_by = user.id
    # The email is about the extension in force: this one is not told yet.
    row.extension_emailed_at = None
    row.extension_email_message_id = None
    theirs = asked_by_the_person(row)
    members = await _members_among(control_db, org.id, {row.subject_id})
    summary = DataSubjectRequestSummary.from_row(
        row, account_erased=erased, member=row.subject_id in members
    )
    await dispatch_audit(
        db,
        correlation_id=uuid.uuid4(),
        organization_id=org.id,
        actor_id=user.id,
        action="privacy.erasure.extended",
        entity_type="data_subject_request",
        entity_id=row.id,
        details={
            "subject_type": row.subject_type,
            "subject_id": str(row.subject_id),
            "previous_due": term.due.isoformat(),
            "due": body.due.isoformat(),
            "tell_by": term.tell_by.isoformat(),
        },
    )
    await db.commit()
    if theirs:
        # Nothing is pending here; ending the read gives its connection back
        # before the wait on the mail service.
        await control_db.commit()
        summary.extension_emailed_at = await email_erasure_extended(
            organization_id=org.id, db_name=org.db_name, request_id=request_id, extended_at=now
        )
    return summary


@router.post(
    "/requests/{request_id}/override",
    response_model=ErasureResponse,
    responses=refusal_responses(
        {
            400: "The second factor did not verify.",
            404: "No such request, or the person is gone.",
            409: "The request is not deferred, or something still holds the erasure.",
        }
    ),
)
async def override_deferred_erasure(
    request_id: uuid.UUID,
    body: ErasureOverrideRequest,
    org: Organization = Depends(get_tenant),
    db: AsyncSession = Depends(get_tenant_db),
    control_db: AsyncSession = Depends(get_control_db),
    user: User = Depends(require_roles(ROLE_ADMIN)),
    host: Annotated[str | None, Header()] = None,
):
    """Proceed with an erasure deferred by open records (decisions §859).

    Admin only, the same role as the erasure, and behind a second-factor
    step-up (``erasure_override``): it does what the deferral held back. It
    names the ``deferred`` request it answers and carries a reason. Refused
    (409 ``erasure_override_blocked``, ``params.blockers``) while work still
    waits on the person (an invoice assigned to them or awaiting their
    seat, an approval step, an active workflow naming them) or a payment run
    they created can still move money; a ``partial`` or ``failed`` run does
    not refuse it. Every other open record keeps the person's id, as a
    settled one does under the erasure, so each segregation set still holds
    the id. The erasure then runs as ``POST /privacy/erasure`` does, closes
    the deferral, and writes a ``privacy.erasure.override`` audit row with
    the reason, the counts that were outstanding and the proof.

    When the account is already erased (from another workspace, this row not
    closed yet), or the person is no longer a member (deleted, removed or
    left, decisions §876), there is nothing to proceed past: the erasure
    completes as a plain one, closes the deferral, and no override is recorded.
    """
    not_deferred = coded_refusal(
        ERASURE_OVERRIDE_NOT_DEFERRED, ERASURE_OVERRIDE_NOT_DEFERRED_MESSAGE
    )
    deferred = await _lock_deferred_erasure(
        db, org.id, request_id, otherwise=not_deferred, lock=False
    )
    subject_id = deferred.subject_id
    # The account before the request row, the order every erasure takes them in
    # (decisions §872). The other way round, this and an erasure of the same
    # person could each hold what the other waits for, in two databases, which
    # neither would see. A second override waits here, then finds the deferral
    # closed (`superseded`) and is refused: one deferral, one erasure.
    # Before the step-up, so a double submit is told that, not that the code it
    # shares with the first was wrong.
    await control_db.execute(select(User.id).where(User.id == subject_id).with_for_update())
    await _lock_deferred_erasure(db, org.id, request_id, otherwise=not_deferred)
    step_up_proof = await require_sensitive_step_up(
        user,
        body.step_up,
        db=control_db,
        operation=STEP_UP_OPERATION_ERASURE_OVERRIDE,
        host=host,
    )
    if await _account_erased_at(control_db, subject_id) is not None or not await _members_among(
        control_db, org.id, {subject_id}
    ):
        return await _erase_and_record(
            subject_type=SUBJECT_USER,
            subject_id=subject_id,
            note=None,
            org=org,
            db=db,
            control_db=control_db,
            user=user,
            now=datetime.now(UTC),
        )
    holds, blockers = await override_blockers_holding(control_db, org.id, subject_id)
    if blockers:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=erasure_override_blocked_detail(blockers),
        )
    return await _erase_and_record(
        subject_type=SUBJECT_USER,
        subject_id=subject_id,
        # The override's reason is the new request's note, so the history
        # shows why the workspace proceeded.
        note=body.reason,
        org=org,
        db=db,
        control_db=control_db,
        user=user,
        now=datetime.now(UTC),
        override={
            "request_id": str(request_id),
            "reason": body.reason,
            "held_by": holds,
            "step_up": step_up_proof,
        },
    )


@router.get("/requests", response_model=DataSubjectRequestList)
async def list_requests(
    db: AsyncSession = Depends(get_tenant_db),
    org: Organization = Depends(get_tenant),
    control_db: AsyncSession = Depends(get_control_db),
    user: User = Depends(require_roles(ROLE_ADMIN)),
):
    """The privacy officer's request history for this tenant (PII-free)."""
    rows = (
        (
            await db.execute(
                select(DataSubjectRequest)
                .where(DataSubjectRequest.organization_id == org.id)
                .order_by(DataSubjectRequest.created_at.desc())
            )
        )
        .scalars()
        .all()
    )
    # An extension of a person's own request whose account is gone is refused,
    # so it is not offered either (`carried_out_elsewhere`).
    waiting = {r.subject_id for r in rows if r.status == STATUS_DEFERRED and r.subject_id}
    erased = (
        set(
            (
                await control_db.execute(
                    select(User.id).where(User.id.in_(waiting), User.erased_at.is_not(None))
                )
            ).scalars()
        )
        if waiting
        else set()
    )
    members = await _members_among(control_db, org.id, waiting)
    return DataSubjectRequestList(
        total=len(rows),
        requests=[
            DataSubjectRequestSummary.from_row(
                r, account_erased=r.subject_id in erased, member=r.subject_id in members
            )
            for r in rows
        ],
    )

"""Ownership disputes put to platform support (decisions §709).

An ownership claim is settled by evidence from outside the two people
(``services/owner_claims``): proof of the owner's company domain, or a
majority of the workspace's independent admins. When neither is possible,
an admin who could claim asks platform support instead:

* **Filing** is in the app (``POST /api/organization/owner/dispute``), with
  the account step-up, a written statement and up to
  :data:`MAX_DOCUMENTS` documents; one open dispute per workspace. It is
  audited in the workspace's trail, the owner is emailed that it was filed,
  and the requester is told when to expect an answer (:func:`respond_by`,
  :data:`RESPONSE_BUSINESS_DAYS` business days).
* **Deciding** is platform support's, on its admin screen
  (``/admin/ownership-disputes``), never a script: support is an admin in
  force of the workspace ``FEOH_PLATFORM_SUPPORT_ORG_SLUG`` names
  (:func:`is_platform_support`), signed in there, with the account step-up.
  A grant makes the requester the owner (confirmed, the handover ended, an
  open claim closed); a denial leaves ownership as it is. Either way the
  requester and the owner are emailed the decision and its reason, and the
  workspace's audit trail records it.
* A dispute ends without a decision when the requester withdraws it, or
  when ownership changes some other way first (:func:`close_open_dispute`).
"""

from __future__ import annotations

import logging
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from fastapi import UploadFile
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.refusals import coded_refusal
from app.config import settings
from app.models.membership import Membership
from app.models.organization import Organization
from app.models.ownership_dispute import (
    STATUS_CLOSED,
    STATUS_DENIED,
    STATUS_GRANTED,
    STATUS_OPEN,
    STATUS_WITHDRAWN,
    OwnershipDispute,
    OwnershipDisputeDocument,
)
from app.models.user import User
from app.services.member_names import member_names

logger = logging.getLogger(__name__)

#: The stated response time: support answers within this many business days.
RESPONSE_BUSINESS_DAYS = 5
MAX_DOCUMENTS = 5
MAX_DOCUMENT_BYTES = 10 * 1024 * 1024
DOCUMENT_CONTENT_TYPES = frozenset({"application/pdf", "image/png", "image/jpeg"})
MAX_STATEMENT_CHARS = 4000

OWNERSHIP_DISPUTE_UNAVAILABLE = "ownership_dispute_unavailable"
OWNERSHIP_DISPUTE_OPEN = "ownership_dispute_open"
OWNERSHIP_DISPUTE_NONE = "ownership_dispute_none"
OWNERSHIP_DISPUTE_NOT_ALLOWED = "ownership_dispute_not_allowed"
OWNERSHIP_DISPUTE_CLAIM_BACKED = "ownership_dispute_claim_backed"
OWNERSHIP_DISPUTE_DOCUMENT_LIMIT = "ownership_dispute_document_limit"
OWNERSHIP_DISPUTE_DOCUMENT_TYPE = "ownership_dispute_document_type"
OWNERSHIP_DISPUTE_DECIDED = "ownership_dispute_decided"
OWNERSHIP_DISPUTE_STALE = "ownership_dispute_stale"
OWNERSHIP_DISPUTE_CONFLICT = "ownership_dispute_conflict"
PLATFORM_SUPPORT_ONLY = "platform_support_only"

UNAVAILABLE_MESSAGE = "Ownership disputes cannot be sent to support from this installation."
OPEN_MESSAGE = "An ownership dispute is already open for this workspace."
NONE_MESSAGE = "There is no open ownership dispute on this workspace."
NOT_ALLOWED_MESSAGE = (
    "Only one of the workspace's own admins, other than its owner, can ask support to "
    "decide who owns it."
)
CLAIM_BACKED_MESSAGE = (
    "A backed ownership claim is already running, so there is nothing for support to decide."
)
DOCUMENT_LIMIT_MESSAGE = f"A dispute takes at most {MAX_DOCUMENTS} documents."
DOCUMENT_TYPE_MESSAGE = "Attach a PDF, PNG or JPEG file of at most 10 MB."
DECIDED_MESSAGE = "This dispute has already been decided or closed."
STALE_MESSAGE = (
    "The requester is no longer one of the workspace's own admins, or its owner has "
    "changed, so ownership cannot be granted. Deny the request instead."
)
SUPPORT_ONLY_MESSAGE = "Only platform support can do this."
CONFLICT_MESSAGE = (
    "You asked for this dispute, or own the workspace it is about, so another member of "
    "support must decide it."
)

DECISION_GRANT = "grant"
DECISION_DENY = "deny"


class DisputeRefused(Exception):
    """An HTTP refusal: ``status`` and a coded ``detail``."""

    def __init__(self, status: int, code: str, message: str, **params: object) -> None:
        self.status = status
        self.detail = coded_refusal(code, message, **params)
        super().__init__(message)


def _now() -> datetime:
    return datetime.now(UTC)


def respond_by(filed_at: datetime) -> datetime:
    """``filed_at`` plus :data:`RESPONSE_BUSINESS_DAYS` business days
    (Monday to Friday, in UTC)."""
    at, left = filed_at, RESPONSE_BUSINESS_DAYS
    while left:
        at += timedelta(days=1)
        if at.weekday() < 5:
            left -= 1
    return at


def support_configured() -> bool:
    return bool((settings.platform_support_org_slug or "").strip())


async def is_platform_support(db: AsyncSession, org: Organization | None, user: User) -> bool:
    """Whether ``user``, signed in on ``org``, is platform support: ``org`` is
    the workspace ``FEOH_PLATFORM_SUPPORT_ORG_SLUG`` names and the caller's
    ``admin`` grant there is in force (``admin_independence.admin_in_force``:
    active, not held). Fails closed when the setting is empty."""
    from app.models.user import Role, UserRole
    from app.services.admin_independence import admin_in_force

    slug = (settings.platform_support_org_slug or "").strip().lower()
    membership = getattr(user, "membership", None)
    if not slug or org is None or membership is None or org.slug.lower() != slug:
        return False
    row = (
        await db.execute(
            select(Membership.id)
            .join(User, User.id == Membership.user_id)
            .join(UserRole, UserRole.membership_id == Membership.id)
            .join(Role, Role.id == UserRole.role_id)
            .where(Membership.id == membership.id, Membership.organization_id == org.id)
            .where(*admin_in_force())
        )
    ).first()
    return row is not None


async def open_dispute(db: AsyncSession, org_id: uuid.UUID) -> OwnershipDispute | None:
    return (
        await db.execute(
            select(OwnershipDispute)
            .where(
                OwnershipDispute.organization_id == org_id,
                OwnershipDispute.status == STATUS_OPEN,
            )
            .execution_options(populate_existing=True)
        )
    ).scalar_one_or_none()


async def latest_dispute(db: AsyncSession, org_id: uuid.UUID) -> OwnershipDispute | None:
    """The workspace's newest dispute, open or not, for the claim panel."""
    return (
        await db.execute(
            select(OwnershipDispute)
            .where(OwnershipDispute.organization_id == org_id)
            .order_by(OwnershipDispute.filed_at.desc())
            .limit(1)
        )
    ).scalar_one_or_none()


async def may_file(db: AsyncSession, org: Organization, membership_id: uuid.UUID) -> bool:
    """Whoever may claim ownership may ask support instead (an independent
    admin who is not the owner, or over a stale handover any admin who is
    not the partner's staff)."""
    from app.services.owner_claims import _claimant_eligible

    return await _claimant_eligible(db, org, membership_id)


async def file_refusal(
    db: AsyncSession, org: Organization, membership_id: uuid.UUID
) -> DisputeRefused | None:
    """Why the caller may not file a dispute now, or None."""
    from app.services.owner_claims import open_claim

    if not support_configured():
        return DisputeRefused(409, OWNERSHIP_DISPUTE_UNAVAILABLE, UNAVAILABLE_MESSAGE)
    if not await may_file(db, org, membership_id):
        return DisputeRefused(403, OWNERSHIP_DISPUTE_NOT_ALLOWED, NOT_ALLOWED_MESSAGE)
    if await open_dispute(db, org.id) is not None:
        return DisputeRefused(409, OWNERSHIP_DISPUTE_OPEN, OPEN_MESSAGE)
    claim = await open_claim(db, org.id)
    if claim is not None and claim.backing is not None:
        return DisputeRefused(409, OWNERSHIP_DISPUTE_CLAIM_BACKED, CLAIM_BACKED_MESSAGE)
    return None


async def file_dispute(
    db: AsyncSession,
    org: Organization,
    *,
    user_id: uuid.UUID,
    membership_id: uuid.UUID,
    statement: str,
    proofs,
) -> OwnershipDispute:
    """Open a dispute (the caller verified the account step-up). Under the
    org row lock; audited ``workspace.ownership_dispute_filed``; commits."""
    from app.services.audit_dispatch import record_auth_audit_or_raise
    from app.tenant import lock_organization

    org = await lock_organization(db, org)
    refusal = await file_refusal(db, org, membership_id)
    if refusal is not None:
        raise refusal
    now = _now()
    dispute = OwnershipDispute(
        organization_id=org.id,
        requester_user_id=user_id,
        requester_membership_id=membership_id,
        owner_membership_id=org.owner_membership_id,
        statement=statement.strip(),
        status=STATUS_OPEN,
        filed_at=now,
        respond_by=respond_by(now),
    )
    db.add(dispute)
    try:
        await db.flush()
    except IntegrityError:
        await db.rollback()
        raise DisputeRefused(409, OWNERSHIP_DISPUTE_OPEN, OPEN_MESSAGE) from None
    from app.services.workspace_owner import owner_user_id

    owner = await owner_user_id(db, org.id)
    await record_auth_audit_or_raise(
        organization_id=org.id,
        actor_id=user_id,
        action="workspace.ownership_dispute_filed",
        entity_type="organization",
        entity_id=org.id,
        details={
            "dispute_id": str(dispute.id),
            "owner_user_id": str(owner) if owner else None,
            "respond_by": dispute.respond_by.isoformat(),
            "step_up": list(proofs),
        },
    )
    await db.commit()
    return dispute


async def _document_count(db: AsyncSession, dispute_id: uuid.UUID) -> int:
    return len(
        (
            await db.execute(
                select(OwnershipDisputeDocument.id).where(
                    OwnershipDisputeDocument.dispute_id == dispute_id
                )
            )
        )
        .scalars()
        .all()
    )


def _require_requester(dispute: OwnershipDispute | None, user_id: uuid.UUID) -> OwnershipDispute:
    if dispute is None:
        raise DisputeRefused(404, OWNERSHIP_DISPUTE_NONE, NONE_MESSAGE)
    if dispute.requester_user_id != user_id:
        raise DisputeRefused(403, OWNERSHIP_DISPUTE_NOT_ALLOWED, NOT_ALLOWED_MESSAGE)
    return dispute


async def add_document(
    db: AsyncSession, org: Organization, *, user_id: uuid.UUID, file: UploadFile
) -> OwnershipDisputeDocument:
    """The requester attaches a document to their open dispute. Stored under
    the workspace's own storage prefix (so its deletion removes it). The
    object is written before the row; if the row cannot be, the object is
    removed again. Audited; commits."""
    from app.services import storage
    from app.services.audit_dispatch import record_auth_audit_or_raise
    from app.tenant import lock_organization
    from app.utils.body_limits import read_upload_capped

    dispute = _require_requester(await open_dispute(db, org.id), user_id)
    content_type = (file.content_type or "").lower()
    if content_type not in DOCUMENT_CONTENT_TYPES:
        raise DisputeRefused(415, OWNERSHIP_DISPUTE_DOCUMENT_TYPE, DOCUMENT_TYPE_MESSAGE)
    try:
        content = await read_upload_capped(file, MAX_DOCUMENT_BYTES, what="Document")
    except ValueError:
        raise DisputeRefused(413, OWNERSHIP_DISPUTE_DOCUMENT_TYPE, DOCUMENT_TYPE_MESSAGE) from None
    safe_name = storage._safe_filename(file.filename)[:200]
    doc_id = uuid.uuid4()
    if await _document_count(db, dispute.id) >= MAX_DOCUMENTS:
        raise DisputeRefused(409, OWNERSHIP_DISPUTE_DOCUMENT_LIMIT, DOCUMENT_LIMIT_MESSAGE)
    # The object first, with no lock held across the upload (every ownership
    # write in the workspace takes the org row lock); then everything is
    # re-checked under the lock, and the object removed again on a refusal.
    file_key = await storage.put_ownership_dispute_document(
        org.id, dispute.id, doc_id, safe_name, content, content_type
    )
    dispute_id = dispute.id
    try:
        org = await lock_organization(db, org)
        dispute = _require_requester(await open_dispute(db, org.id), user_id)
        if dispute.id != dispute_id:
            raise DisputeRefused(404, OWNERSHIP_DISPUTE_NONE, NONE_MESSAGE)
        if await _document_count(db, dispute.id) >= MAX_DOCUMENTS:
            raise DisputeRefused(409, OWNERSHIP_DISPUTE_DOCUMENT_LIMIT, DOCUMENT_LIMIT_MESSAGE)
    except BaseException:
        await db.rollback()
        await storage.delete_file(file_key)
        raise
    doc = OwnershipDisputeDocument(
        id=doc_id,
        dispute_id=dispute.id,
        organization_id=org.id,
        filename=safe_name,
        content_type=content_type,
        size_bytes=len(content),
        file_key=file_key,
        uploaded_by_id=user_id,
    )
    db.add(doc)
    try:
        await db.flush()
        await record_auth_audit_or_raise(
            organization_id=org.id,
            actor_id=user_id,
            action="workspace.ownership_dispute_document_added",
            entity_type="organization",
            entity_id=org.id,
            details={
                "dispute_id": str(dispute.id),
                "document_id": str(doc_id),
                "filename": safe_name,
                "size_bytes": len(content),
            },
        )
        await db.commit()
    except Exception:
        await db.rollback()
        await storage.delete_file(file_key)
        raise
    return doc


async def withdraw(db: AsyncSession, org: Organization, *, user_id: uuid.UUID) -> None:
    """The requester withdraws their open dispute. Audited; commits."""
    from app.services.audit_dispatch import record_auth_audit_or_raise
    from app.tenant import lock_organization

    org = await lock_organization(db, org)
    dispute = _require_requester(await open_dispute(db, org.id), user_id)
    dispute.status = STATUS_WITHDRAWN
    dispute.decided_at = _now()
    await db.flush()
    await record_auth_audit_or_raise(
        organization_id=org.id,
        actor_id=user_id,
        action="workspace.ownership_dispute_withdrawn",
        entity_type="organization",
        entity_id=org.id,
        details={"dispute_id": str(dispute.id)},
    )
    await db.commit()


async def close_open_dispute(db: AsyncSession, org_id: uuid.UUID, *, reason: str) -> bool:
    """Ownership changed some other way (a transfer, a completed claim): the
    open dispute is moot and closes, audited. In the caller's transaction."""
    from app.services.audit_dispatch import record_auth_audit_or_raise

    dispute = await open_dispute(db, org_id)
    if dispute is None:
        return False
    dispute.status = STATUS_CLOSED
    dispute.decided_at = _now()
    dispute.decision_note = reason
    await db.flush()
    await record_auth_audit_or_raise(
        organization_id=org_id,
        actor_id=None,
        action="workspace.ownership_dispute_closed",
        entity_type="organization",
        entity_id=org_id,
        details={"dispute_id": str(dispute.id), "reason": reason},
    )
    return True


async def decide(
    db: AsyncSession,
    *,
    dispute_id: uuid.UUID,
    support_user_id: uuid.UUID,
    decision: str,
    note: str,
    proofs,
) -> OwnershipDispute:
    """Platform support decides (the caller verified support's standing and
    account step-up). Under the disputed workspace's row lock. A grant makes
    the requester the owner, confirmed, and closes an open claim; it is
    refused when the requester is no longer an active member or the owner
    changed since filing. Audited in the workspace's trail; commits."""
    from app.services import owner_claims
    from app.services import workspace_owner as owner_svc
    from app.services.audit_dispatch import record_auth_audit_or_raise
    from app.tenant import lock_organization

    dispute = await db.get(OwnershipDispute, dispute_id)
    if dispute is None:
        raise DisputeRefused(404, OWNERSHIP_DISPUTE_NONE, NONE_MESSAGE)
    org = await db.get(Organization, dispute.organization_id)
    if org is None:
        raise DisputeRefused(404, OWNERSHIP_DISPUTE_NONE, NONE_MESSAGE)
    org = await lock_organization(db, org)
    dispute = await db.get(OwnershipDispute, dispute_id, populate_existing=True)
    if dispute.status != STATUS_OPEN:
        raise DisputeRefused(409, OWNERSHIP_DISPUTE_DECIDED, DECIDED_MESSAGE)
    if await support_conflicted(db, dispute, support_user_id):
        raise DisputeRefused(403, OWNERSHIP_DISPUTE_CONFLICT, CONFLICT_MESSAGE)
    now = _now()
    details: dict = {"dispute_id": str(dispute.id), "decision": decision, "support": True}
    if decision == DECISION_GRANT:
        requester = (
            await db.execute(
                select(Membership)
                .join(User, User.id == Membership.user_id)
                .where(
                    Membership.id == dispute.requester_membership_id,
                    Membership.organization_id == org.id,
                    Membership.is_active.is_(True),
                    User.is_active.is_(True),
                )
                .with_for_update(of=Membership)
            )
        ).scalar_one_or_none()
        if (
            requester is None
            or org.owner_membership_id != dispute.owner_membership_id
            or not await may_file(db, org, requester.id)
        ):
            raise DisputeRefused(409, OWNERSHIP_DISPUTE_STALE, STALE_MESSAGE)
        from_user = await owner_svc.owner_user_id(db, org.id)
        await owner_claims.cancel_open_claim(
            db,
            org.id,
            actor_id=support_user_id,
            reason=owner_claims.REASON_DISPUTE_DECIDED,
            # Support sided with the claimant: their claim's hold on the old
            # owner's roles stays, as on a completed claim.
            keep_hold_for=dispute.requester_user_id,
        )
        if requester.roles_held_at is not None:
            # Support verified this person, as the operator's owner script
            # does: an owner's roles are not held (§703).
            from app.services.partner_staff import release_held_roles

            release_held_roles(requester, released_by_id=support_user_id)
            details["held_roles_released"] = True
        owner_svc.set_owner(org, requester.id, confirmed=True)
        owner_svc.end_handover(org)
        dispute.status = STATUS_GRANTED
        details["from_user_id"] = str(from_user) if from_user else None
        details["to_user_id"] = str(dispute.requester_user_id)
    else:
        dispute.status = STATUS_DENIED
    dispute.decided_at = now
    dispute.decided_by_id = support_user_id
    dispute.decision_note = note.strip()
    await db.flush()
    await record_auth_audit_or_raise(
        organization_id=org.id,
        actor_id=support_user_id,
        action="workspace.ownership_dispute_decided",
        entity_type="organization",
        entity_id=org.id,
        details={**details, "step_up": list(proofs)},
    )
    if decision == DECISION_GRANT:
        await record_auth_audit_or_raise(
            organization_id=org.id,
            actor_id=support_user_id,
            action="workspace.owner_set_by_support",
            entity_type="organization",
            entity_id=org.id,
            details=details,
        )
    await db.commit()
    return dispute


async def support_conflicted(
    db: AsyncSession, dispute: OwnershipDispute, support_user_id: uuid.UUID
) -> bool:
    """Whether ``support_user_id`` is a party to ``dispute``: its requester,
    or the owner it is about. Accounts span workspaces (#614), so a support
    admin can be either; they never decide their own case (§709)."""
    if dispute.requester_user_id == support_user_id:
        return True
    if dispute.owner_membership_id is None:
        return False
    owner_user = (
        await db.execute(
            select(Membership.user_id).where(Membership.id == dispute.owner_membership_id)
        )
    ).scalar_one_or_none()
    return owner_user == support_user_id


# --- reading -------------------------------------------------------------------


@dataclass
class DisputeDocumentView:
    id: uuid.UUID
    filename: str
    content_type: str
    size_bytes: int
    uploaded_at: datetime


@dataclass
class DisputeView:
    id: uuid.UUID
    organization_id: uuid.UUID
    organization_name: str
    organization_slug: str
    requester_user_id: uuid.UUID
    requester_name: str
    requester_email: str
    owner_name: str | None
    owner_email: str | None
    statement: str
    status: str
    filed_at: datetime
    respond_by: datetime
    decided_at: datetime | None
    decision_note: str | None
    documents: list[DisputeDocumentView]


async def _documents(db: AsyncSession, dispute_id: uuid.UUID) -> list[DisputeDocumentView]:
    rows = (
        (
            await db.execute(
                select(OwnershipDisputeDocument)
                .where(OwnershipDisputeDocument.dispute_id == dispute_id)
                .order_by(OwnershipDisputeDocument.uploaded_at)
            )
        )
        .scalars()
        .all()
    )
    return [
        DisputeDocumentView(
            id=d.id,
            filename=d.filename,
            content_type=d.content_type,
            size_bytes=d.size_bytes,
            uploaded_at=d.uploaded_at,
        )
        for d in rows
    ]


async def view(db: AsyncSession, dispute: OwnershipDispute) -> DisputeView:
    org = await db.get(Organization, dispute.organization_id)
    # Named as a member of the disputed workspace (`services/member_names`,
    # decisions §734): its admins read this, and a requester who has left
    # it since is shown without the account's name.
    requester = (await member_names(db, dispute.organization_id, [dispute.requester_user_id])).get(
        dispute.requester_user_id
    )
    owner = None
    if dispute.owner_membership_id is not None:
        owner = (
            await db.execute(
                select(User)
                .join(Membership, Membership.user_id == User.id)
                .where(Membership.id == dispute.owner_membership_id)
            )
        ).scalar_one_or_none()
    return DisputeView(
        id=dispute.id,
        organization_id=dispute.organization_id,
        organization_name=org.name if org else "",
        organization_slug=org.slug if org else "",
        requester_user_id=dispute.requester_user_id,
        requester_name=requester.full_name if requester else "",
        requester_email=requester.email if requester else "",
        owner_name=owner.full_name if owner else None,
        owner_email=owner.email if owner else None,
        statement=dispute.statement,
        status=dispute.status,
        filed_at=dispute.filed_at,
        respond_by=dispute.respond_by,
        decided_at=dispute.decided_at,
        decision_note=dispute.decision_note,
        documents=await _documents(db, dispute.id),
    )


async def list_for_support(db: AsyncSession, *, status: str | None) -> list[DisputeView]:
    """Every dispute (``status`` narrows it), oldest answer due first."""
    stmt = select(OwnershipDispute).order_by(OwnershipDispute.respond_by)
    if status:
        stmt = stmt.where(OwnershipDispute.status == status)
    disputes = (await db.execute(stmt.limit(200))).scalars().all()
    return [await view(db, d) for d in disputes]


async def document_for(
    db: AsyncSession, document_id: uuid.UUID, *, dispute_id: uuid.UUID
) -> OwnershipDisputeDocument | None:
    return (
        await db.execute(
            select(OwnershipDisputeDocument).where(
                OwnershipDisputeDocument.id == document_id,
                OwnershipDisputeDocument.dispute_id == dispute_id,
            )
        )
    ).scalar_one_or_none()


# --- emails --------------------------------------------------------------------


def _when(at: datetime) -> str:
    return at.astimezone(UTC).strftime("%Y-%m-%d")


def dispute_filed_owner_email(
    *, to: str, full_name: str, org_name: str, requester_name: str, respond_by: datetime
):
    from app.services.email_adapters.base import EmailMessage
    from app.services.email_text import name_for_email

    full_name = name_for_email(full_name, fallback="there")
    org_name = name_for_email(org_name, fallback="your workspace")
    requester_name = name_for_email(requester_name, fallback="An admin")
    return EmailMessage(
        to=to,
        subject=f"Ownership of {org_name} has been put to FeohLedger support",
        body_text=(
            f"Hi {full_name},\n\n"
            f"{requester_name}, an admin of {org_name}, has asked FeohLedger support to "
            "decide who owns the workspace, which you own today. Support reviews the "
            f"request and the documents sent with it and answers by {_when(respond_by)}. "
            "Support may contact you at this address before deciding.\n\n"
            "Nothing changes until support decides. You will be told the decision and "
            "its reason.\n"
        ),
    )


def dispute_decided_email(
    *, to: str, full_name: str, org_name: str, granted: bool, note: str, for_requester: bool
):
    from app.services.email_adapters.base import EmailMessage
    from app.services.email_text import MAX_REASON_LENGTH, free_text_for_email, name_for_email

    full_name = name_for_email(full_name, fallback="there")
    org_name = name_for_email(org_name, fallback="the workspace")
    if granted:
        outcome = (
            f"Support has made you the owner of {org_name}."
            if for_requester
            else f"Support has moved ownership of {org_name} to the admin who asked. "
            "Your roles did not change."
        )
    else:
        outcome = f"Support has decided that ownership of {org_name} stays as it is."
    # A sentence, not a name: every word is kept, only its links are defanged
    # (decisions §882).
    reason = free_text_for_email(note, max_length=MAX_REASON_LENGTH)
    return EmailMessage(
        to=to,
        subject=f"Support's decision on the ownership of {org_name}",
        body_text=(
            f"Hi {full_name},\n\n{outcome}\n\n"
            + (f"Support's reason: {reason}\n\n" if reason else "")
            + "The decision is recorded in the workspace's audit log.\n"
        ),
    )


async def _send(message, log_ref: str) -> bool:
    from app.services.email_adapters import get_email_adapter

    try:
        await get_email_adapter().send(message)
        return True
    except Exception as exc:  # noqa: BLE001 — best-effort after the commit
        logger.error("Ownership-dispute email failed (%s): %s", log_ref, type(exc).__name__)
        return False


async def notify_filed(dispute_id: uuid.UUID) -> bool:
    """After the commit, best-effort: the owner hears that a dispute was filed."""
    from app.database import control_session_factory
    from app.services.workspace_owner import active_owner_account

    try:
        async with control_session_factory() as db:
            dispute = await db.get(OwnershipDispute, dispute_id)
            org = await db.get(Organization, dispute.organization_id) if dispute else None
            if dispute is None or org is None:
                return False
            owner = await active_owner_account(db, org)
            requester = await db.get(User, dispute.requester_user_id)
            if owner is None or requester is None:
                return False
            return await _send(
                dispute_filed_owner_email(
                    to=owner.email,
                    full_name=owner.full_name,
                    org_name=org.name,
                    requester_name=requester.full_name,
                    respond_by=dispute.respond_by,
                ),
                f"dispute_filed={dispute_id}",
            )
    except Exception:  # noqa: BLE001 — best-effort after the commit
        logger.exception("Ownership-dispute filed notice failed")
        return False


async def notify_decided(dispute_id: uuid.UUID) -> int:
    """After the commit, best-effort: the requester and the owner as it was
    when the dispute was filed hear the decision."""
    from app.database import control_session_factory

    sent = 0
    try:
        async with control_session_factory() as db:
            dispute = await db.get(OwnershipDispute, dispute_id)
            org = await db.get(Organization, dispute.organization_id) if dispute else None
            if dispute is None or org is None:
                return 0
            granted = dispute.status == STATUS_GRANTED
            recipients: list[tuple[User, bool]] = []
            requester_id = dispute.requester_user_id
            requester = await db.get(User, requester_id)
            if requester is not None and requester.is_active:
                recipients.append((requester, True))
            old_owner_user_id = (
                await db.execute(
                    select(Membership.user_id).where(Membership.id == dispute.owner_membership_id)
                )
            ).scalar_one_or_none()
            if old_owner_user_id is not None and old_owner_user_id != requester_id:
                old = await db.get(User, old_owner_user_id)
                if old is not None and old.is_active:
                    recipients.append((old, False))
            for user, for_requester in recipients:
                if await _send(
                    dispute_decided_email(
                        to=user.email,
                        full_name=user.full_name,
                        org_name=org.name,
                        granted=granted,
                        note=dispute.decision_note or "",
                        for_requester=for_requester,
                    ),
                    f"dispute_decided={dispute_id} user={user.id}",
                ):
                    sent += 1
    except Exception:  # noqa: BLE001 — best-effort after the commit
        logger.exception("Ownership-dispute decision notices failed")
    return sent


__all__ = [
    "DECISION_DENY",
    "DECISION_GRANT",
    "STATUS_DENIED",
    "STATUS_GRANTED",
]

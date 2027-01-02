"""Right-to-erasure / anonymization (GDPR Art. 17 / CCPA right-to-delete).

Irreversibly redact a data subject's PII **while preserving the immutable
financial + audit record**. Legally-required retention (tax, SOX, AP records)
wins over erasure for transactional rows: we redact the PII *text* fields and
keep the money trail (amounts, statuses, dates) and the append-only
``audit_log`` completely intact.

What is redacted vs. preserved, per subject type:

  * ``user`` (control plane) — the ACCOUNT is erased when this workspace is
    the only one it belongs to, or at the person's own request; when a
    workspace asks and other workspaces share the account, only this
    workspace's membership and records go (:func:`_erase_membership`,
    decisions §732, §733), and someone no longer a member has what
    the workspace still holds erased (:func:`_erase_former_member`). For the
    account: redact ``email`` / ``full_name`` / ``sso_*``,
    null the MFA secret + password + ``locale``, empty ``device_tokens`` (the
    push registrations of the subject's phone), deactivate, **delete every
    ``WebAuthnCredential`` row** and **revoke every live session**. **Preserve**
    the row id, ``organization_id``, role assignments, and every ``audit_log``
    row the user authored (the actor_id link stays — non-repudiation). Empty
    ``notification_prefs``; in the tenant, DELETE the subject's in-app
    notifications and their assistant conversations, clear ``author_name`` on
    the chat messages they wrote, and take their address off the scheduled
    reports' recipient lists.
    The membership's ``delegate_to_id`` / ``delegate_until`` are cleared, and
    so is every delegation in the workspace that names the person (audited
    ``auth.delegation.cleared``), whichever of the two is erased.
  * ``vendor_user`` (tenant) — redact ``email`` / ``full_name``, null
    ``hashed_password`` + MFA secret + ``locale`` + ``last_login_at``, empty
    ``notification_prefs``, deactivate, revoke live portal sessions; redact the
    body / name / mentions of every chat message they wrote, and the proposed
    value + review note of every change request they staged.
    ``provisioned_by_user_id`` is kept (it names the employee, and dual
    control reads it).
  * ``vendor_contact`` (tenant Vendor) — redact contact PII (``email`` /
    ``phone`` / ``address`` / ``tax_id`` / ``bank_details`` /
    ``beneficial_owner_data``), every portal user of the vendor as above, the
    vendor's change requests, and the provider payload of its sanctions
    screens (the verdict stays). **Preserve** ``vendor.name`` (the legal payee
    on every invoice's ``vendor_name`` money field) and every related Invoice /
    Payment amount + status. Supplier-chat message *bodies* the supplier wrote
    are also redacted (free-text PII) but the thread + audit timeline stay.

Three things the DB-row redaction above does not by itself reach, and how each
is handled:

  * **Stored documents.** Objects in storage are walked by
    ``services/privacy_documents``, which decides per document whether erasure
    deletes it (sole subject, not transaction evidence — a W-9/W-8, a
    supplier-authored chat attachment, a Positive Pay file) or the money trail
    retains it (an invoice PDF, a contract document, an expense receipt, an
    archived vendor statement). That module's docstring carries the reasoning;
    ``backend/docs/privacy.md`` carries the published policy.
  * **Passkey material.** ``WebAuthnCredential`` rows are DELETED, not redacted.
    A credential row is authenticator material, not a financial record — there
    is nothing in it the money trail needs and every byte of it is a handle to
    the erased person's device.
  * **Terms / Privacy acceptances.** ``legal_acceptances`` rows are KEPT
    (decisions §495). They are the evidence a contract was formed — retained
    for the establishment or defence of legal claims (GDPR Art. 17(3)(e)) —
    and hold only the user id, organisation id, document, version, time and
    control — no name, address or IP of their own. A supplier-portal user's
    ``vendor_user_legal_acceptances`` rows (tenant, the Privacy Policy
    acknowledgement, decisions §499) are kept on the same footing: the
    evidence the notice was shown. Neither is anonymous after erasure: each
    keeps the subject's id, and the audit row written for the same event
    (``portal.legal.accepted`` on the portal) keeps ``actor_id`` and the
    client IP in ``details`` — erasure does not touch the audit trail. Whether
    it should null that IP is an open CISO decision (``docs/followups.md``).
  * **Live sessions.** Access already stops on the next request (``is_active``
    is re-read by ``get_current_user``), but the issued JTI stays valid in Redis
    until its TTL. Erasure calls the EXISTING revocation path,
    ``services/session_management.revoke_user_sessions`` — the same one admin
    deactivation and password reset use — rather than growing a second.

**Object deletion happens BEFORE the caller commits, deliberately.** The DB row
is the only thing that knows a document's storage key, so committing the null
first and then failing the delete would orphan the object beyond any future
reach — the same ordering argument ``services/tenant_deletion`` makes for the
whole-tenant case. A pointer is nulled only for a key that actually went, so a
partial failure is simply re-run.

Hard guarantees (project invariants):
  * **No money field is ever touched** — only PII text columns are nulled /
    tombstoned. Amounts, statuses, currencies, dates are untouched.
  * **``audit_log`` is append-only** — erasure NEVER updates or deletes an audit
    row; it writes a NEW one (done by the caller via ``dispatch_audit``).
  * **Idempotent** — re-running erasure on an already-erased subject is a safe
    no-op (detected via the ``erased_at`` tombstone marker).

Pure-ish: these mutate the passed ORM objects / session but never commit — the
API layer owns the transaction, the audit write, and the request-row insert.
"""

from __future__ import annotations

import logging
import uuid
from collections.abc import Collection
from datetime import UTC, datetime

from sqlalchemy import delete as sa_delete
from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm.attributes import flag_modified

from app.config import settings
from app.models.assistant import AssistantUserUsage, Conversation
from app.models.data_subject_request import (
    SUBJECT_USER,
    SUBJECT_VENDOR_CONTACT,
    SUBJECT_VENDOR_USER,
)
from app.models.email_change import EmailChangeRequest
from app.models.membership import Membership
from app.models.membership_invitation import MembershipInvitation
from app.models.notification import Notification
from app.models.positive_pay import PositivePayFile
from app.models.sanctions_check import SanctionsCheck
from app.models.supplier_chat import ChatAuthorRole, SupplierChatMessage, SupplierChatThread
from app.models.user import User
from app.models.vendor import Vendor
from app.models.vendor_change_request import VendorChangeRequest
from app.models.vendor_user import VendorUser
from app.models.webauthn_credential import WebAuthnCredential
from app.services import invoice_objects
from app.services.erp_field_origin import forget_values
from app.services.memberships import (
    home_after_leaving,
    membership_count_any_state,
    membership_in,
    remove_membership,
)
from app.services.privacy_contact import forget_contact
from app.services.privacy_documents import (
    DELETE,
    KIND_CHAT_ATTACHMENT,
    KIND_POSITIVE_PAY,
    KIND_TAX_FORM,
    collect_subject_documents,
    delete_subject_documents,
)
from app.services.report_leavers import settle_in_erasure, without_members
from app.services.sanctions_adjudication import SCREENED_INPUTS_KEY
from app.services.sanctions_categories import RAW_RESPONSE_CATEGORIES_KEY
from app.services.scheduled_reports import remove_recipients
from app.services.screened_vendor import SUPERSEDED_KEY, on_or_screened
from app.services.session_management import revoke_membership_sessions, revoke_user_sessions
from app.services.signup_verifications import forget_address
from app.services.unattributed_change_requests import (
    UnattributedChangeRequest,
    unattributed_change_requests,
)
from app.services.workspace_locks import hold_workspaces
from app.utils.emails import email_matches, is_reserved_erasure_address, normalize_email

# Redaction tombstones. Distinct, recognisable, and PII-free. The id suffix
# keeps formerly-unique columns unique after redaction (email has a UNIQUE
# constraint) and lets an operator correlate the row to its erasure request
# without revealing the original value.
REDACTED = "[redacted]"

logger = logging.getLogger(__name__)


def _redacted_email(subject_id: uuid.UUID) -> str:
    # Stays unique (email is UNIQUE on both User + VendorUser) and obviously
    # non-deliverable so it can never be used to re-contact the subject.
    return f"erased+{subject_id}@redacted.invalid"


class ErasureResult:
    """The non-PII outcome of an erasure run."""

    def __init__(self) -> None:
        self.already_erased: bool = False
        self.fields_redacted: int = 0
        self.record_counts: dict[str, int] = {}
        # Storage leg. `documents_failed` is surfaced rather than swallowed:
        # an erasure that could not reach an object is not complete, and the
        # operator needs to know to re-run rather than to read "completed".
        self.documents_deleted: int = 0
        self.documents_retained: int = 0
        self.documents_failed: int = 0
        # Deleted invoices' folders no live row owns (decisions §592): a
        # subject's document can sit in one, and no row leads the walk to it.
        self.orphaned_objects_deleted: int = 0
        self.orphaned_objects_failed: int = 0
        # Auth material (the `user` leg only).
        self.passkeys_deleted: int = 0
        self.sessions_revoked: int = 0
        # Per-user assistant token meter rows (control plane, decisions §629).
        self.assistant_usage_rows_deleted: int = 0
        # Tenant-side content of the `user` leg.
        self.notifications_deleted: int = 0
        self.chat_names_cleared: int = 0
        self.conversations_deleted: int = 0
        # Scheduled reports whose recipient list named the subject.
        self.report_recipient_entries_removed: int = 0
        # The workspace's privacy contact was the subject's address (§950).
        self.privacy_contact_removed: bool = False
        # Pending vendor change requests the erasure closed, as
        # ``(request_id, vendor_id, change_type)``. The route writes one
        # ``vendor.<change_type>_change_rejected`` audit row per entry — the
        # same action an AP rejection writes — so each closure is on the
        # request's own trail, not only a count on the erasure's row.
        self.closed_change_requests: list[tuple[uuid.UUID, uuid.UUID, str]] = []
        # A merged duplicate's erasure (decisions §954): the requests on the
        # vendor it went into that nothing records the origin of, so the
        # erasure could not tell whether they were the duplicate's. Listed,
        # not cleared, for a person to check. Ids and codes only.
        self.unattributed_change_requests: list[UnattributedChangeRequest] = []
        # A partner workspace's erasure of its own staffer also ended the
        # memberships that staffer held in its clients through it
        # (`partner_staff.offboard_partner_staff`). The route revokes those
        # sessions after it commits. Never part of a response or an audit row.
        self.ended_elsewhere: list = []


#: The keys of a stored screen's ``raw_response`` that erasure KEEPS. Each is
#: ours or an opaque list-entry handle, and each is read later: the PII-free
#: category taxonomy (``vendor_risk_scoring``), the hash of what was screened,
#: the mark that those inputs were superseded (``services/screened_vendor``)
#: and the adapter's declared entry fingerprint (that and the hash folded into
#: ``sanctions_adjudication.screen_fingerprint``). Everything else is the
#: provider's payload — match details, aliases, dates of birth, beneficial
#: owners as the provider echoed them — and goes.
_SCREEN_KEYS_KEPT = (
    RAW_RESPONSE_CATEGORIES_KEY,
    SCREENED_INPUTS_KEY,
    SUPERSEDED_KEY,
    "match_fingerprint",
)
#: Marks a screen whose provider payload erasure removed (and why), so the row
#: does not read as a provider that sent nothing, and a re-run skips it.
SCREEN_ERASED_KEY = "_provider_payload_erased_at"


def vendor_user_is_erased(vu: VendorUser) -> bool:
    """Has an erasure taken this portal login?

    ``vendor_users.erased_at`` is the mark (decisions §839, as
    ``users.erased_at`` is for an account, §829): only
    :func:`_redact_vendor_user` writes it. The tombstone address is not read:
    an address is something an invite can write, and a login AP merely
    deactivated must stay one AP can bring back. Read by the AP-side
    reactivation and the portal-user list (`api/vendors.py`), which must not
    hand an erased identity back its access.
    """
    return vu.erased_at is not None


def _redact_vendor_user(vu: VendorUser, *, now: datetime | None = None) -> bool:
    """Tombstone one portal user's PII and credentials. False if already done.

    Shared by the ``vendor_user`` and ``vendor_contact`` legs so the two can
    never disagree about what a portal identity's erasure clears.
    ``provisioned_by_user_id`` is KEPT: it names the employee who held this
    credential, not the supplier, and the segregation-of-duties check on bank
    changes reads it (``models/vendor_user``).
    """
    if vendor_user_is_erased(vu):
        changed = False
    else:
        vu.email = _redacted_email(vu.id)
        vu.full_name = REDACTED
        vu.hashed_password = None
        vu.mfa_secret = None
        vu.mfa_enabled = False
        vu.is_active = False
        # The one writer of the column (decisions §839). Set once: a re-run
        # takes the branch above and leaves the first erasure's time.
        vu.erased_at = now or datetime.now(UTC)
        changed = True
    # Checked apart from the tombstone, so a subject erased before these were
    # covered is reached by a re-run.
    if vu.locale is not None or vu.notification_prefs or vu.last_login_at is not None:
        changed = True
    if vu.mfa_enrolled_at is not None:
        changed = True
    vu.locale = None
    vu.notification_prefs = {}
    vu.last_login_at = None
    vu.mfa_enrolled_at = None
    return changed


async def _revoke_sessions(subject_id: uuid.UUID, result: ErasureResult) -> None:
    """Revoke every live session of ``subject_id`` through the EXISTING path.

    Employee and supplier-portal sessions share one Redis keyspace
    (``api/portal_auth._mint_portal_session``), so the same call serves both.
    Best-effort: Redis being unreachable must not fail an erasure whose DB half
    is the regulated part — the account is already deactivated, so the
    sessions 401 on their next request regardless.
    """
    try:
        revoked = await revoke_user_sessions(subject_id)
        result.sessions_revoked += len(revoked)
    except Exception as exc:  # noqa: BLE001 — Redis must not fail the erasure
        logger.warning(
            "[privacy] erasure could not revoke sessions for a subject: %s",
            exc.__class__.__name__,
        )


async def _redact_supplier_chat(tenant_db: AsyncSession, *where) -> int:
    """Redact the body, author name and mentions of supplier-authored messages
    matching ``where``. Keeps the row, its thread and ``author_role`` so the
    AP timeline stays coherent. Returns how many messages changed."""
    msgs = (
        (
            await tenant_db.execute(
                select(SupplierChatMessage).where(
                    SupplierChatMessage.author_role == ChatAuthorRole.supplier, *where
                )
            )
        )
        .scalars()
        .all()
    )
    changed = 0
    for m in msgs:
        if m.body != REDACTED or m.author_name is not None or m.mentions is not None:
            m.body = REDACTED
            m.author_name = None
            m.mentions = None
            changed += 1
    return changed


async def _redact_change_requests(
    tenant_db: AsyncSession, *where, now: datetime, result: ErasureResult
) -> tuple[int, int]:
    """Clear the proposed banking / tax value and the reviewer's note on the
    vendor change requests matching ``where``.

    ``change_type``, ``status``, the requester / reviewer ids and the dates
    stay: they are the dual-control record of who changed a payee's bank
    account (decisions — see ``backend/docs/privacy.md``). A request still
    ``pending`` is closed as ``rejected`` — with its value gone there is
    nothing left to approve, and approving an empty proposal would be a
    meaningless state change on the payee. ``reviewed_by_user_id`` stays NULL,
    so the closure is never attributed to a reviewer; each closed request is
    appended to ``result.closed_change_requests`` for the route's per-request
    audit row. Returns ``(redacted, closed)``.

    The rows are locked ``FOR UPDATE`` — the same lock
    ``api/vendors.approve_change_request`` takes — and re-read under it
    (``populate_existing``), so an approval committing concurrently is either
    seen as ``approved`` (left approved, value cleared) or waits for the
    erasure. Without the lock a stale ``pending`` read would overwrite a bank
    change that had just been applied to the vendor as ``rejected``.
    """
    rows = (
        (
            await tenant_db.execute(
                select(VendorChangeRequest)
                .where(*where)
                .order_by(VendorChangeRequest.id)
                .with_for_update()
                .execution_options(populate_existing=True)
            )
        )
        .scalars()
        .all()
    )
    changed = closed = 0
    for r in rows:
        dirty = False
        if r.proposed_value:
            r.proposed_value = {}
            dirty = True
        if r.review_note is not None and r.review_note != REDACTED:
            r.review_note = REDACTED
            dirty = True
        if r.supplier_message is not None and r.supplier_message != REDACTED:
            r.supplier_message = REDACTED
            dirty = True
        if r.status == "pending":
            r.status = "rejected"
            r.reviewed_at = now
            r.review_note = REDACTED
            closed += 1
            result.closed_change_requests.append((r.id, r.vendor_id, r.change_type))
            dirty = True
        changed += int(dirty)
    return changed, closed


async def _redact_sanctions_payloads(
    tenant_db: AsyncSession, vendor_id: uuid.UUID, organization_id: uuid.UUID, now: datetime
) -> int:
    """Strip the provider payload from the vendor's stored screens.

    The verdict (``result``, ``risk_score``, ``matched_list``, ``check_type``,
    ``checked_at``) is KEPT — screening is a legal obligation and the payment
    gate and auditors read it (GDPR Art. 17(3)(b)) — and so are the
    :data:`_SCREEN_KEYS_KEPT` keys. The rest of ``raw_response`` is the
    provider's match detail about natural persons and goes. Only this and a
    vendor merge update ``sanctions_checks`` (``models/sanctions_check``).
    """
    rows = (
        (
            await tenant_db.execute(
                select(SanctionsCheck).where(
                    # A merge moves them, so also the ones that screened it.
                    on_or_screened(vendor_id),
                    SanctionsCheck.organization_id == organization_id,
                )
            )
        )
        .scalars()
        .all()
    )
    changed = 0
    for row in rows:
        raw = row.raw_response if isinstance(row.raw_response, dict) else None
        if raw is None or SCREEN_ERASED_KEY in raw:
            continue
        kept = {k: raw[k] for k in _SCREEN_KEYS_KEPT if k in raw}
        if kept == raw:
            continue  # nothing of the provider's to remove
        kept[SCREEN_ERASED_KEY] = now.isoformat()
        row.raw_response = kept
        flag_modified(row, "raw_response")
        changed += 1
    return changed


async def _erase_documents(
    *,
    subject_type: str,
    subject_id: uuid.UUID,
    organization_id: uuid.UUID,
    tenant_db: AsyncSession,
    result: ErasureResult,
    now: datetime,
) -> int:
    """Run the storage leg for one subject. Returns how many objects went.

    Deletes every :data:`DELETE`-dispositioned object the shared traversal finds,
    then nulls the DB pointer for each key that actually went — and only for
    those, so a failed delete stays discoverable and the next run retries it.

    This runs on EVERY erasure, including one whose DB fields are already
    tombstoned. That is what makes the fix retroactive: a subject erased before
    this leg existed still has their documents reachable, and asking again now
    removes them rather than returning ``noop`` over the gap.
    """
    # First the folders of deleted invoices: no row leads the per-subject walk
    # to them, and one may hold this subject's document. The queued ones, then
    # one bounded page of orphans; both refuse a folder a live invoice owns.
    # Both inside the erasure's own transaction on its one connection: the
    # erasure commits its tombstones, request row and audit row together, so
    # nothing here may commit them early (`drain_pending` § own_transactions).
    queued = await invoice_objects.drain_pending(
        tenant_db, organization_id=organization_id, limit=settings.retention_batch_size
    )
    orphans = await invoice_objects.sweep_orphaned_invoice_objects(
        tenant_db, organization_id=organization_id, now=now, trigger="erasure"
    )
    result.orphaned_objects_deleted += queued.objects_deleted + orphans.objects_deleted
    # Counted apart from `documents_failed`: a folder of some deleted invoice is
    # not known to be one of this subject's documents. It may be, though, so
    # the response surfaces it (`orphaned_objects_failed > 0`: re-run). A
    # queued row another drain holds (`skipped_claimed`) was not reached by this
    # pass either, and counts the same as a failure (decisions §592).
    result.orphaned_objects_failed += queued.failed + queued.skipped_claimed + orphans.failed

    docs = await collect_subject_documents(
        subject_type=subject_type,
        subject_id=subject_id,
        organization_id=organization_id,
        tenant_db=tenant_db,
    )
    if not docs:
        return 0

    outcome = await delete_subject_documents(docs)
    result.documents_deleted += outcome.deleted
    result.documents_retained += outcome.retained
    result.documents_failed += outcome.failed

    gone = {
        d.file_key
        for d in docs
        if d.disposition == DELETE and d.file_key not in set(outcome.failed_keys)
    }
    if not gone:
        return 0

    # --- null the pointers, per record kind --------------------------------
    vendor_ids = {d.record_id for d in docs if d.kind == KIND_TAX_FORM and d.file_key in gone}
    for vid in vendor_ids:
        vendor = (
            await tenant_db.execute(select(Vendor).where(Vendor.id == uuid.UUID(vid)))
        ).scalar_one_or_none()
        if vendor is not None:
            vendor.w9_file_key = None

    pp_ids = {d.record_id for d in docs if d.kind == KIND_POSITIVE_PAY and d.file_key in gone}
    for pid in pp_ids:
        row = (
            await tenant_db.execute(
                select(PositivePayFile).where(PositivePayFile.id == uuid.UUID(pid))
            )
        ).scalar_one_or_none()
        if row is not None:
            row.file_key = None
            meta = dict(row.meta or {})
            # PII-free marker: the file is gone and WHY, so an auditor reading
            # the row later is not left inferring a lost upload.
            meta["file_erased_at"] = now.isoformat()
            meta["file_erased_reason"] = "data_subject_erasure"
            row.meta = meta

    msg_ids = {d.record_id for d in docs if d.kind == KIND_CHAT_ATTACHMENT and d.file_key in gone}
    for mid in msg_ids:
        msg = (
            await tenant_db.execute(
                select(SupplierChatMessage).where(SupplierChatMessage.id == uuid.UUID(mid))
            )
        ).scalar_one_or_none()
        if msg is None:
            continue
        remaining = [
            a
            for a in (msg.attachments or [])
            if not (isinstance(a, dict) and a.get("file_key") in gone)
        ]
        msg.attachments = remaining or None
        flag_modified(msg, "attachments")

    return len(gone)


async def _erase_auth_material(
    *,
    subject_id: uuid.UUID,
    control_db: AsyncSession,
    result: ErasureResult,
) -> int:
    """Delete the subject's passkeys and per-user assistant meter rows, and
    revoke their live sessions.

    The assistant meter (``assistant_user_usage``) links token counts to the
    person, so it goes. The org-level ``assistant_usage`` meter keeps the same
    tokens without the person, so the org's budget and billing are untouched.

    Like the storage leg, this runs unconditionally so it reaches a subject
    erased before it existed. Session revocation goes through the existing
    ``revoke_user_sessions`` — the same path admin deactivation and password
    reset use — and is best-effort: Redis being unreachable must not fail an
    erasure whose DB half is the regulated part. The account is already
    deactivated, so the sessions 401 on their next request regardless.
    """
    deleted = (
        await control_db.execute(
            sa_delete(WebAuthnCredential).where(WebAuthnCredential.user_id == subject_id)
        )
    ).rowcount or 0
    result.passkeys_deleted += int(deleted)
    meter_rows = (
        await control_db.execute(
            sa_delete(AssistantUserUsage).where(AssistantUserUsage.user_id == subject_id)
        )
    ).rowcount or 0
    result.assistant_usage_rows_deleted += int(meter_rows)
    await _revoke_sessions(subject_id, result)
    return int(deleted)


async def _forget_credential_state(subject_id: uuid.UUID) -> None:
    """Drop what the session store still holds for an erased account beyond
    its sessions: a TOTP enrolment in flight, an emailed code, passkey
    challenges, unspent reset links (``credential_cleanup.forget_users``, the
    path a workspace closure uses). Best-effort, as the session revoke is:
    every one of them expires on its own within minutes."""
    from app.services.credential_cleanup import forget_users

    try:
        await forget_users([subject_id])
    except Exception as exc:  # noqa: BLE001 — Redis must not fail the erasure
        logger.warning(
            "[privacy] erasure could not clear an account's pending credential state: %s",
            exc.__class__.__name__,
        )


async def open_records_holding(
    control_db: AsyncSession, organization_id: uuid.UUID, subject_id: uuid.UUID
) -> dict[str, int]:
    """What in this workspace still rests on ``subject_id``'s account id, as
    ``{kind: count}`` (``services/segregation_holds``); empty when nothing
    does. The workspace's own database is read on a session of its own, so
    this needs no tenant session from the caller and never fails open for
    want of one."""
    from app.models.organization import Organization
    from app.services.segregation_holds import open_records_for

    db_name = (
        await control_db.execute(
            select(Organization.db_name).where(Organization.id == organization_id)
        )
    ).scalar_one()
    return await open_records_for(db_name, subject_id)


async def open_records_holding_elsewhere(
    control_db: AsyncSession, organization_id: uuid.UUID, subject_id: uuid.UUID
) -> list[tuple[uuid.UUID, str, str, str, dict[str, int]]]:
    """Open records that rest on the account id in every OTHER workspace the
    account has a membership in, in any state, as ``(organization_id, name,
    slug, db_name, holds)`` for those that hold something.

    Read only when the ACCOUNT is about to go at the person's own request.
    The id is the account's, not one workspace's: a workspace that deactivated
    the person to wait for their open invoice (what the refusal tells it to
    do) still relies on the id, and an ended membership does not stop the
    person asking from another workspace. A workspace's own request never
    reads this: it reaches the account only when no other workspace holds a
    membership row at all, and what another workspace holds is not its to be
    told."""
    from app.models.organization import Organization
    from app.services.segregation_holds import open_records_for

    others = (
        await control_db.execute(
            select(Organization.id, Organization.name, Organization.slug, Organization.db_name)
            .join(Membership, Membership.organization_id == Organization.id)
            .where(Membership.user_id == subject_id, Organization.id != organization_id)
            .order_by(Organization.slug)
        )
    ).all()
    held = []
    for org_id, name, slug, db_name in others:
        holds = await open_records_for(db_name, subject_id)
        if holds:
            held.append((org_id, name, slug, db_name, holds))
    return held


async def record_deferred_erasure_in(db_name: str, **record) -> uuid.UUID | None:
    """:func:`record_deferred_erasure` in the workspace whose database is
    ``db_name``, on a session of its own, committed. For a workspace other
    than the one the request is made in. Returns what it does."""
    from sqlalchemy.ext.asyncio import async_sessionmaker

    from app.database import get_tenant_engine

    factory = async_sessionmaker(get_tenant_engine(db_name), expire_on_commit=False)
    async with factory() as session:
        request_id = await record_deferred_erasure(session, **record)
        await session.commit()
    return request_id


async def refuse_while_open_records_hold(
    control_db: AsyncSession, organization_id: uuid.UUID, subject_id: uuid.UUID
) -> dict[str, int]:
    """Raise ``segregation_holds.HeldByOpenRecords`` while any does, except
    work someone else put on the person, which is returned for
    :func:`hand_over_or_refuse` to move once every other refusal has been
    asked (decisions §868)."""
    from app.services.segregation_holds import HeldByOpenRecords, may_be_handed_over

    holds = await open_records_holding(control_db, organization_id, subject_id)
    if holds and not may_be_handed_over(holds):
        raise HeldByOpenRecords(holds)
    return holds


#: ``reason`` on a handover's audit rows.
HANDOVER_REASON_ERASURE = "erasure"


async def hand_over_or_refuse(
    tenant_db: AsyncSession | None,
    control_db: AsyncSession,
    *,
    organization_id: uuid.UUID,
    subject_id: uuid.UUID,
    actor_id: uuid.UUID | None,
    holds: dict[str, int],
    elsewhere: list[tuple[uuid.UUID, str, str, str, dict[str, int]]] | None = None,
    held: frozenset[uuid.UUID],
) -> None:
    """Hand what waits on the person to each workspace's owner
    (``services/approval_handover``, decisions §868), or raise
    ``HeldByOpenRecords`` having moved nothing anywhere.

    ``holds`` is this workspace's, moved in ``tenant_db``'s own transaction,
    so it lands with the erasure. ``elsewhere`` is the other workspaces that
    hold the person's own account deletion
    (:func:`open_records_holding_elsewhere`): each is moved on a session of
    its own, none is committed until all of them and this one can be, and they
    are committed here, before the erasure's first irreversible step, rather
    than keep another workspace's invoices locked through it. If a commit
    fails, or the erasure after it does, what has moved stays with an owner
    who can act on it, nothing of the person is erased, and asking again finds
    only what is left.

    The email and push to each workspace's admins say the person is gone,
    which is true only once the caller commits ``control_db``, its last
    commit: they go with that commit, for every workspace, and not at all if
    it never lands. The in-app rows commit with the move they describe
    (decisions §992).

    ``held`` is the workspace rows ``control_db`` holds
    (``workspace_locks.hold_workspaces``, decisions §872), which keep each
    owner in place until it commits. One that is not among them is refused,
    not locked now: a later lock is out of order."""
    from app.services.approval_handover import (
        CannotHandOver,
        Handover,
        prepare,
        prepare_in,
    )
    from app.services.segregation_holds import HeldByOpenRecords, may_be_handed_over

    elsewhere = elsewhere or []
    if not holds and not elsewhere:
        return
    refused = HeldByOpenRecords(holds, elsewhere=elsewhere)
    if any(not may_be_handed_over(there[4]) for there in elsewhere) or (
        holds and tenant_db is None
    ):
        raise refused
    if not held.issuperset({organization_id, *(there[0] for there in elsewhere)}):
        raise refused
    others: list[Handover] = []
    try:
        for other_id, _name, _slug, db_name, _holds in elsewhere:
            others.append(
                await prepare_in(
                    db_name,
                    organization_id=other_id,
                    person_id=subject_id,
                    requested_by=actor_id,
                )
            )
        # Last, so a refusal anywhere leaves the caller's session untouched.
        here = (
            await prepare(
                tenant_db,
                organization_id=organization_id,
                person_id=subject_id,
                requested_by=actor_id,
            )
            if holds
            else None
        )
        for handover in [*others, *([here] if here else [])]:
            await handover.record(actor_id=actor_id, reason=HANDOVER_REASON_ERASURE)
            # Before any of these sessions commits (decisions §992).
            handover.send_admin_notice_with(control_db)
        for handover in others:
            await handover.session.commit()
    except CannotHandOver:
        raise refused from None
    finally:
        for handover in others:
            await handover.session.close()


class OverrideBlocked(Exception):
    """An override of a deferred erasure met a kind it may not proceed past
    (``segregation_holds.override_blockers``, decisions §859). ``blockers``
    is ``{kind: count}``."""

    def __init__(self, blockers: dict[str, int]) -> None:
        self.blockers = dict(blockers)
        super().__init__("open records an override may not proceed past")


async def override_blockers_holding(
    control_db: AsyncSession, organization_id: uuid.UUID, subject_id: uuid.UUID
) -> tuple[dict[str, int], dict[str, int]]:
    """``(holds, blockers)`` for an override of ``subject_id``'s deferred
    erasure in this workspace: everything still resting on the id, and the
    part of it an override may not proceed past."""
    from app.models.organization import Organization
    from app.services.segregation_holds import open_records_for, override_blockers

    db_name = (
        await control_db.execute(
            select(Organization.db_name).where(Organization.id == organization_id)
        )
    ).scalar_one()
    holds = await open_records_for(db_name, subject_id)
    return holds, await override_blockers(db_name, subject_id, holds)


async def refuse_override_blockers(
    control_db: AsyncSession, organization_id: uuid.UUID, subject_id: uuid.UUID
) -> None:
    """Raise :class:`OverrideBlocked` while a kind an override may not
    proceed past holds the person."""
    _holds, blockers = await override_blockers_holding(control_db, organization_id, subject_id)
    if blockers:
        raise OverrideBlocked(blockers)


async def settle_deferred_erasures(
    tenant_db: AsyncSession,
    *,
    organization_id: uuid.UUID,
    subject_id: uuid.UUID,
    now: datetime,
) -> int:
    """Close every ``deferred`` erasure request of the person in this
    workspace, because the erasure has now been carried out: status
    ``superseded``, ``completed_at`` the moment it was. Returns how many.

    Called in the transaction that writes the completed request row and its
    audit row, so the history never shows a request as waiting beside the
    erasure that answered it (decisions §765). What had held each
    one stays in its ``record_counts``. The caller commits, and names the
    count on the erasure's own audit row; a closed request gets no row of
    its own, since the erasure's row is the event.
    """
    return len(
        await _close_deferred(
            tenant_db, organization_id=organization_id, subject_id=subject_id, now=now
        )
    )


async def settle_own_deferred_erasures(
    tenant_db: AsyncSession,
    *,
    organization_id: uuid.UUID,
    subject_id: uuid.UUID,
    now: datetime,
) -> list[uuid.UUID]:
    """Close the ``deferred`` requests the person made THEMSELVES in this
    workspace, because their account was erased from another one. Returns the
    ids it closed; the caller commits.

    A deferral this workspace's own admin asked for is left standing: it asks
    for this workspace's records of the person, and an erasure run elsewhere
    reaches none of them (decisions §733, §869). The admin's retry carries it
    out, for an erased account too."""
    return await _close_deferred(
        tenant_db,
        organization_id=organization_id,
        subject_id=subject_id,
        now=now,
        requested_by=subject_id,
    )


async def _close_deferred(
    tenant_db: AsyncSession,
    *,
    organization_id: uuid.UUID,
    subject_id: uuid.UUID,
    now: datetime,
    requested_by: uuid.UUID | None = None,
) -> list[uuid.UUID]:
    from sqlalchemy import update

    from app.models.data_subject_request import (
        REQUEST_ERASURE,
        STATUS_DEFERRED,
        STATUS_SUPERSEDED,
        DataSubjectRequest,
    )

    stmt = update(DataSubjectRequest).where(
        DataSubjectRequest.organization_id == organization_id,
        DataSubjectRequest.request_type == REQUEST_ERASURE,
        DataSubjectRequest.subject_type == SUBJECT_USER,
        DataSubjectRequest.subject_id == subject_id,
        DataSubjectRequest.status == STATUS_DEFERRED,
    )
    if requested_by is not None:
        stmt = stmt.where(DataSubjectRequest.requested_by == requested_by)
    result = await tenant_db.execute(
        # An extension's reason was written for the person (decisions §867):
        # once they are erased nothing needs it. The dates stay.
        stmt.values(status=STATUS_SUPERSEDED, completed_at=now, extension_reason=None)
        .returning(DataSubjectRequest.id)
        .execution_options(synchronize_session=False)
    )
    return list(result.scalars().all())


async def settle_deferred_erasures_in(db_name: str, **settle) -> int:
    """:func:`settle_own_deferred_erasures` in the workspace whose database is
    ``db_name``, on a session of its own, committed. For a workspace other
    than the one the erasure ran in (the person's own account deletion).
    Returns how many it closed. One that raises is closed later by
    ``services/erasure_deferral_sweep`` (decisions §869)."""
    from sqlalchemy.ext.asyncio import async_sessionmaker

    from app.database import get_tenant_engine

    factory = async_sessionmaker(get_tenant_engine(db_name), expire_on_commit=False)
    async with factory() as session:
        closed = await settle_own_deferred_erasures(session, **settle)
        await session.commit()
        return len(closed)


#: The ``reason`` a deferred erasure's audit row carries: the refusal code of
#: ``api/refusals.ERASURE_OPEN_RECORDS``, restated here so the service does
#: not import the API layer (the web's refusal test pins the two together).
DEFERRED_BY_OPEN_RECORDS = "erasure_open_records"


async def record_deferred_erasure(
    tenant_db: AsyncSession,
    *,
    organization_id: uuid.UUID,
    subject_id: uuid.UUID,
    requested_by: uuid.UUID,
    holds: dict[str, int],
    note: str | None,
    requested_by_subject: bool = False,
) -> uuid.UUID | None:
    """Record an erasure that was asked for and is waiting on open records: a
    ``deferred`` row in the request history and a ``privacy.erasure.deferred``
    audit row, both PII-free (the subject's id and counts per kind). The caller
    commits. Shared by the workspace's erasure and the person's own request, so
    the two leave the same record.

    **One standing deferral per requester and subject** (decisions §866).
    Asked again by the same requester while their request still waits, it is
    the same request: with the same things holding it nothing more is written;
    with different counts the standing row's ``held_by`` is updated in place
    and a ``privacy.erasure.deferred`` audit row (``updated: true``) records
    the new counts. Its ``created_at`` is never moved, because the month an
    answer is due in runs from the first receipt (GDPR Art. 12(3)).

    Returns the new request's id when one was created, or None when the request
    already stood (so the caller announces a deferral once)."""
    from app.models.data_subject_request import (
        REQUEST_ERASURE,
        STATUS_DEFERRED,
        DataSubjectRequest,
    )
    from app.services.audit_dispatch import dispatch_audit

    counts = {"held_by": dict(holds)}
    # The requester's standing deferral of this person: the earliest, if rows
    # written before §866 left several. Locked, so two concurrent re-requests
    # update it one after the other.
    standing = (
        await tenant_db.execute(
            select(DataSubjectRequest)
            .where(
                DataSubjectRequest.organization_id == organization_id,
                DataSubjectRequest.request_type == REQUEST_ERASURE,
                DataSubjectRequest.subject_id == subject_id,
                DataSubjectRequest.requested_by == requested_by,
                DataSubjectRequest.status == STATUS_DEFERRED,
            )
            .order_by(DataSubjectRequest.created_at.asc())
            .limit(1)
            .with_for_update()
        )
    ).scalar_one_or_none()
    details: dict = {
        "subject_type": SUBJECT_USER,
        "subject_id": str(subject_id),
        "status": STATUS_DEFERRED,
        "reason": DEFERRED_BY_OPEN_RECORDS,
        "held_by": dict(holds),
    }
    if requested_by_subject:
        details["requested_by_subject"] = True
    if standing is not None:
        if standing.record_counts == counts:
            # Asked again with nothing changed: the standing row already says it.
            return None
        # Asked again and what holds it changed: the same request, its counts
        # brought up to date, its receipt date kept.
        standing.record_counts = counts
        details["updated"] = True
        await dispatch_audit(
            tenant_db,
            correlation_id=uuid.uuid4(),
            organization_id=organization_id,
            actor_id=requested_by,
            action="privacy.erasure.deferred",
            entity_type="data_subject_request",
            entity_id=standing.id,
            details=details,
        )
        return None
    request_row = DataSubjectRequest(
        id=uuid.uuid4(),
        organization_id=organization_id,
        request_type=REQUEST_ERASURE,
        subject_type=SUBJECT_USER,
        subject_id=subject_id,
        status=STATUS_DEFERRED,
        requested_by=requested_by,
        completed_at=None,
        record_counts=counts,
        fields_redacted=0,
        note=note,
    )
    tenant_db.add(request_row)
    await dispatch_audit(
        tenant_db,
        correlation_id=uuid.uuid4(),
        organization_id=organization_id,
        actor_id=requested_by,
        action="privacy.erasure.deferred",
        entity_type="data_subject_request",
        entity_id=request_row.id,
        details=details,
    )
    return request_row.id


class AccountStillInWorkspaces(Exception):
    """The person asked for their account to be erased while still an active
    member of another workspace (decisions §733)."""


async def _revoke_workspace_sessions(
    subject_id: uuid.UUID, organization_id: uuid.UUID, result: ErasureResult
) -> None:
    """Revoke the subject's sessions that act in ONE workspace, through the
    existing per-membership path (``revoke_membership_sessions``, what a
    workspace's removal of a member uses). Best-effort for the reason
    :func:`_revoke_sessions` is: the membership is gone, so its tokens are
    refused on their next request regardless."""
    try:
        revoked = await revoke_membership_sessions(subject_id, organization_id)
        result.sessions_revoked += len(revoked)
    except Exception as exc:  # noqa: BLE001 — Redis must not fail the erasure
        logger.warning(
            "[privacy] erasure could not revoke a workspace's sessions for a subject: %s",
            exc.__class__.__name__,
        )


async def _erase_user_tenant_content(
    *,
    subject_id: uuid.UUID,
    organization_id: uuid.UUID,
    tenant_db: AsyncSession,
    result: ErasureResult,
) -> None:
    """ONE workspace's tenant-side content about an employee that is not a
    financial record. Shared by the account's erasure and a membership's, so
    the two apply the same rules to the workspace they run in.

    Their in-app notifications are deleted outright (a copy of events the
    audit trail already holds, addressed to a person who can no longer read
    them), and the display name stamped on the chat messages they wrote is
    cleared. The message bodies stay — they are the AP team's correspondence
    with a supplier about an invoice, which the supplier is also party to —
    and `author_user_id` stays, as `audit_log.actor_id` does.

    Their conversations with the assistant are deleted with every message:
    nobody else can open one, and the figures in them are copies of records
    the workspace keeps. Their address on its scheduled reports is not here:
    that step can refuse, so each caller runs it before its first irreversible
    one (:func:`_take_off_address_lists`).
    """
    # The messages go by the foreign key's ON DELETE CASCADE.
    result.conversations_deleted = int(
        (
            await tenant_db.execute(
                sa_delete(Conversation)
                .where(
                    Conversation.user_id == subject_id,
                    Conversation.organization_id == organization_id,
                )
                .execution_options(synchronize_session=False)
            )
        ).rowcount
        or 0
    )
    result.notifications_deleted = int(
        (
            await tenant_db.execute(
                sa_delete(Notification).where(
                    Notification.recipient_user_id == subject_id,
                    Notification.organization_id == organization_id,
                )
            )
        ).rowcount
        or 0
    )
    msgs = (
        (
            await tenant_db.execute(
                select(SupplierChatMessage).where(
                    SupplierChatMessage.author_role == ChatAuthorRole.ap_team,
                    SupplierChatMessage.author_user_id == subject_id,
                    SupplierChatMessage.author_name.is_not(None),
                )
            )
        )
        .scalars()
        .all()
    )
    for m in msgs:
        m.author_name = None
    result.chat_names_cleared = len(msgs)


async def _take_off_address_lists(
    control_db: AsyncSession,
    tenant_db: AsyncSession | None,
    *,
    subject_id: uuid.UUID,
    organization_id: uuid.UUID,
    addresses: Collection[str],
    actor_id: uuid.UUID | None,
    result: ErasureResult,
) -> None:
    """Take ``addresses`` (what this workspace knows the person by) off its
    scheduled reports' recipient lists (decisions §888), with any address an
    ended membership or a changed address still owes them (§947, §952), and
    clear its privacy contact
    when it is one of them (§950). Nothing is queued for later.

    Raises ``scheduled_reports.ReportBeingSent`` when one of them is being
    sent, so it runs before anything is deleted from storage, any session is
    ended or another workspace's hand-over is committed: the caller rolls both
    sessions back and the whole erasure is asked for again. It is never
    reported done with the address still listed. The privacy contact is on the
    organization row, which is locked before any tenant row, so it goes first.
    """
    owed: set[str] = set()
    if tenant_db is not None:
        owed = await without_members(
            control_db,
            organization_id,
            await settle_in_erasure(
                control_db, organization_id=organization_id, user_id=subject_id
            ),
        )
    gone = {*addresses, *owed}
    result.privacy_contact_removed = await forget_contact(
        control_db,
        tenant_db,
        organization_id=organization_id,
        addresses=gone,
        actor_id=actor_id,
    )
    if tenant_db is not None:
        result.report_recipient_entries_removed = await remove_recipients(
            tenant_db,
            organization_id=organization_id,
            addresses=gone,
            actor_id=actor_id,
        )


async def _erase_former_member(
    *,
    subject_id: uuid.UUID,
    organization_id: uuid.UUID,
    control_db: AsyncSession,
    tenant_db: AsyncSession | None,
    result: ErasureResult,
    now: datetime,
    actor_id: uuid.UUID | None,
) -> ErasureResult:
    """What ONE workspace still holds about an employee who is no longer a
    member of it (decisions §732): someone who left
    (``POST /api/auth/memberships/leave``), or whom an admin removed while
    other workspaces used the account. Either ended the membership and its
    settings and left this workspace's records of the person in place; this
    erases them by the same rules a member's erasure applies here.

    The storage leg, the notifications, the assistant conversations and the
    chat author name in this tenant, and this workspace's own control-plane
    rows keyed by the id: its invitations of the person and its rows of the
    per-user assistant meter.
    The account row is neither read nor written: whoever the id is now, their
    identity is not this workspace's. So the only address known here, to take
    off the scheduled reports, is the one this workspace invited them at, and
    not if a member has it now (a shared mailbox handed on); with no
    invitation an admin removes it on the report itself. A no-op when nothing
    is left.
    """
    invited_at = (
        (
            await control_db.execute(
                select(MembershipInvitation.email).where(
                    MembershipInvitation.organization_id == organization_id,
                    or_(
                        MembershipInvitation.accepted_user_id == subject_id,
                        MembershipInvitation.invited_user_id == subject_id,
                    ),
                )
            )
        )
        .scalars()
        .all()
    )
    addresses = {normalize_email(a) for a in invited_at if not is_reserved_erasure_address(a)}
    if addresses:
        addresses -= set(
            (
                await control_db.execute(
                    select(func.lower(User.email))
                    .join(Membership, Membership.user_id == User.id)
                    .where(
                        Membership.organization_id == organization_id,
                        func.lower(User.email).in_(addresses),
                    )
                )
            ).scalars()
        )
    await _take_off_address_lists(
        control_db,
        tenant_db,
        subject_id=subject_id,
        organization_id=organization_id,
        addresses=addresses,
        actor_id=actor_id,
        result=result,
    )
    if tenant_db is not None:
        await _erase_documents(
            subject_type=SUBJECT_USER,
            subject_id=subject_id,
            organization_id=organization_id,
            tenant_db=tenant_db,
            result=result,
            now=now,
        )
        await _erase_user_tenant_content(
            subject_id=subject_id,
            organization_id=organization_id,
            tenant_db=tenant_db,
            result=result,
        )
    result.assistant_usage_rows_deleted += int(
        (
            await control_db.execute(
                sa_delete(AssistantUserUsage).where(
                    AssistantUserUsage.user_id == subject_id,
                    AssistantUserUsage.organization_id == organization_id,
                )
            )
        ).rowcount
        or 0
    )
    invitations = int(
        (
            await control_db.execute(
                sa_delete(MembershipInvitation).where(
                    MembershipInvitation.organization_id == organization_id,
                    or_(
                        MembershipInvitation.accepted_user_id == subject_id,
                        MembershipInvitation.invited_user_id == subject_id,
                    ),
                )
            )
        ).rowcount
        or 0
    )
    result.fields_redacted = invitations
    result.already_erased = not (
        result.documents_deleted
        or result.notifications_deleted
        or result.chat_names_cleared
        or result.conversations_deleted
        or result.report_recipient_entries_removed
        or result.privacy_contact_removed
        or result.assistant_usage_rows_deleted
        or invitations
    )
    if not result.already_erased:
        result.record_counts = _user_record_counts(result, users=0)
    return result


async def _erase_membership(
    *,
    user: User,
    membership: Membership,
    organization_id: uuid.UUID,
    control_db: AsyncSession,
    tenant_db: AsyncSession | None,
    result: ErasureResult,
    now: datetime,
    actor_id: uuid.UUID | None,
    new_home: uuid.UUID | None,
) -> ErasureResult:
    """A WORKSPACE's erasure of a person whose account other workspaces also
    use (decisions §732): this workspace's membership and this
    workspace's records of the person go, by exactly the rules the account's
    erasure applies to the workspace it runs in; the account, its credentials
    and every other workspace are untouched.

    What it does here: the storage leg, the notifications and the chat author
    name in this tenant; this workspace's rows of the per-user assistant meter
    and its invitations of the person; the membership itself, and with it its
    roles, notification preferences, push devices and out-of-office (they are
    columns on the row; ``memberships.remove_membership`` also clears every
    delegation in this workspace that names the person, and re-homes the
    account when this was its home); and this workspace's sessions. A partner
    workspace's removal of its own staffer also ends the memberships that
    staffer held in its clients through it, as every other removal does.

    What it deliberately does not do: touch ``users`` (the address, name,
    password, second factor, passkeys, language and identity-provider link
    are the person's, #614 hard design rule 5), another workspace's
    invitations, another workspace's meter rows, or a session that acts in
    another workspace.

    What it reports is what the account's erasure reports, so that neither
    the response nor the audit row says whether the account is used
    elsewhere: for an employee, ``fields_redacted`` is six (the identity
    and credential fields the workspace no longer holds about the person)
    plus the settings of this membership and this workspace's invitations
    that went, counted by one formula in both branches.
    """
    subject_id = user.id
    if tenant_db is not None:
        await _erase_documents(
            subject_type=SUBJECT_USER,
            subject_id=subject_id,
            organization_id=organization_id,
            tenant_db=tenant_db,
            result=result,
            now=now,
        )
        await _erase_user_tenant_content(
            subject_id=subject_id,
            organization_id=organization_id,
            tenant_db=tenant_db,
            result=result,
        )

    meter_rows = (
        await control_db.execute(
            sa_delete(AssistantUserUsage).where(
                AssistantUserUsage.user_id == subject_id,
                AssistantUserUsage.organization_id == organization_id,
            )
        )
    ).rowcount or 0
    result.assistant_usage_rows_deleted += int(meter_rows)

    # Counted by the account erasure's own formula, so the number is the
    # same for the same person whichever branch ran: the settings THIS
    # membership held and this workspace's invitations. Nothing of the
    # account enters it (whether a language or a second factor was set is
    # not this workspace's to be told, any more than a passkey count is).
    dropped = int(bool(membership.device_tokens)) + int(bool(membership.notification_prefs))
    # This workspace's own invitations of the person, pending or settled.
    # Another workspace's invitation still waiting for the account is that
    # workspace's and the person's, and stays.
    dropped += int(
        (
            await control_db.execute(
                sa_delete(MembershipInvitation).where(
                    MembershipInvitation.organization_id == organization_id,
                    or_(
                        MembershipInvitation.accepted_user_id == subject_id,
                        MembershipInvitation.invited_user_id == subject_id,
                        email_matches(MembershipInvitation.email, user.email),
                    ),
                )
            )
        ).rowcount
        or 0
    )

    # The same two steps every removal of a member takes (`api/admin`,
    # `api/memberships`): a partner invitation that brought them in no longer
    # lets the partner bring them back, and when this workspace is a partner
    # its leaver keeps nothing in its clients. Each client's own trail gets
    # its row before the caller commits; the caller revokes those sessions
    # after (`ErasureResult.ended_elsewhere`).
    from app.services import partner_staff

    await partner_staff.mark_ended_by_workspace(
        control_db, organization_id=organization_id, user_ids=[subject_id]
    )
    result.ended_elsewhere = await partner_staff.offboard_partner_staff(
        control_db, partner_id=organization_id, user_ids=[subject_id], actor_id=actor_id
    )

    await remove_membership(control_db, user, membership, new_home=new_home)
    await _revoke_workspace_sessions(subject_id, organization_id, result)

    result.fields_redacted = 6 + dropped
    result.record_counts = _user_record_counts(result, users=1)
    return result


async def erase_user(
    *,
    subject_id: uuid.UUID,
    organization_id: uuid.UUID,
    control_db: AsyncSession,
    tenant_db: AsyncSession | None = None,
    now: datetime | None = None,
    actor_id: uuid.UUID | None = None,
    account_request: bool = False,
    override_open_records: bool = False,
) -> ErasureResult:
    """Erase an employee from ``organization_id``.

    Two outcomes, chosen by who is asking and what the account is
    (decisions §732, §733):

    * **The account** is erased (identity tombstoned, credentials and
      passkeys gone, every session ended) when this workspace is the only one
      it belongs to, or when the PERSON asked (``account_request``, set only
      by the self-service route, which has already refused while they are
      still an active member of any other workspace).
    * **The membership** is erased (:func:`_erase_membership`) when a
      workspace asks and other workspaces share the account: no workspace's
      request reaches an account another workspace relies on.

    Either way this workspace's records of the person follow the same rules,
    and the same refusals apply first, each about THIS workspace only so
    that none of them says anything of another: its owner is not erased out of
    it (``WorkspaceOwnerProtected``), nor a party to its open backed ownership
    claim by anyone else (``ClaimPartyProtected``), nor its last active admin
    (``LastAdminLockout``), nor anyone open records still rest on
    (``segregation_holds.HeldByOpenRecords``, decisions §754): the erasure is
    deferred until those records are settled, and the workspace deactivates
    the member meanwhile. Nor while a report that lists their address is being
    sent (``scheduled_reports.ReportBeingSent``): that one is not recorded, the
    request is simply made again. When all that holds them is work someone else put on
    them, it goes to the workspace's owner and the erasure proceeds (§868).
    Someone already erased, or no longer a member, is never held: nothing
    about their id changes.
    """
    now = now or datetime.now(UTC)
    result = ErasureResult()
    # The subject must be a MEMBER of this workspace (#614 Phase 2), current
    # or removed: an account whose only tie is another workspace's never
    # resolves here.
    user = (
        await control_db.execute(
            select(User)
            .join(Membership, Membership.user_id == User.id)
            .where(User.id == subject_id, Membership.organization_id == organization_id)
        )
    ).scalar_one_or_none()
    if user is None:
        # Not a member. A former member's records in THIS workspace are still
        # erased (`_erase_former_member`); with nothing left it is the
        # idempotent no-op.
        return await _erase_former_member(
            subject_id=subject_id,
            organization_id=organization_id,
            control_db=control_db,
            tenant_db=tenant_db,
            result=result,
            now=now,
            actor_id=actor_id,
        )
    # The account row is locked before its memberships are counted, the lock
    # every write that changes how many workspaces an account is in takes
    # first (`api/admin._lock_account`, `membership_invitations.accept`): an
    # invitation accepted at the same moment either lands first and is seen,
    # or waits for this erasure.
    await control_db.execute(select(User.id).where(User.id == subject_id).with_for_update())
    membership = await membership_in(control_db, subject_id, organization_id, active_only=False)
    if membership is None:
        # It ended between the read above and the lock (they left, or another
        # request removed them).
        return await _erase_former_member(
            subject_id=subject_id,
            organization_id=organization_id,
            control_db=control_db,
            tenant_db=tenant_db,
            result=result,
            now=now,
            actor_id=actor_id,
        )
    shared = await membership_count_any_state(control_db, subject_id) > 1

    # An account already erased has nothing of its own left to protect,
    # whatever memberships other workspaces had ended: a workspace asking
    # again takes the account branch below, whose legs reach that
    # workspace's records and whose answer is the idempotent no-op.
    #
    # Erased means `users.erased_at` is set (`member_names.is_erased_member`,
    # decisions §829), which only this erasure writes; never the address,
    # which a write path could otherwise be talked into accepting.
    from app.services.member_names import is_erased_member

    tombstoned = is_erased_member(user)
    membership_only = shared and not account_request and not tombstoned

    # Every workspace row this erasure will need, at once and before anything
    # is locked in a tenant (`services/workspace_locks`, decisions §872).
    new_home: uuid.UUID | None = None
    if membership_only:
        new_home = await home_after_leaving(control_db, user, membership)
        held = await hold_workspaces(
            control_db,
            organization_id,
            leaving=[subject_id],
            also=[new_home] if new_home else [],
        )
    else:
        # The person's own request may hand approvals over in any workspace
        # that still has a row for them. All of those, not only the ones that
        # hold something now: that can change until the lock, and the rows
        # cannot, because adding one takes the account lock above.
        others = (
            select(Membership.organization_id).where(
                Membership.user_id == subject_id, Membership.organization_id != organization_id
            )
            if account_request
            else None
        )
        held = await hold_workspaces(
            control_db,
            organization_id,
            also=[] if others is None else (await control_db.execute(others)).scalars().all(),
        )

    # Not the owner of THIS workspace: ownership is transferred first
    # (decisions §703, Owner model). Nor, by anyone else's act, the claimant
    # or a co-signer of its open backed ownership claim (decisions §709):
    # erasing them would undo the evidence against the owner, who may be the
    # admin asking. Asked of this workspace alone: "owns some workspace" would
    # tell this one's admin about another.
    from app.services.admin_lockout import guard_against_last_admin_lockout
    from app.services.workspace_owner import guard_owner, refuse_if_owns_any

    await guard_owner(
        control_db,
        organization_id,
        target_user_id=subject_id,
        actor_user_id=actor_id,
        ends_membership=True,
        drops_admin=True,
        workspaces_held=True,
    )
    # Nor its last active admin: a workspace with none cannot recover on its
    # own (decisions §293). An account already tombstoned is not active, so a
    # re-run is never refused here.
    await guard_against_last_admin_lockout(
        control_db,
        org_id=organization_id,
        target_id=subject_id,
        was_active=bool(user.is_active and membership.is_active),
        previous_role_names=[r.name for r in membership.roles],
        new_is_active=False,
        new_role_names=[],
    )

    to_hand_over: dict[str, int] = {}
    if override_open_records and not tombstoned:
        # An admin's audited override of a deferral (decisions §859): the
        # route has already refused every kind that may not be proceeded
        # past (`segregation_holds.override_blockers`) and recorded what was
        # outstanding. The records keep the person's id, as settled ones do.
        # Asked again here, under the account lock, so a kind that appeared
        # since the route's read is refused too.
        await refuse_override_blockers(control_db, organization_id, subject_id)
    elif not tombstoned:
        # Not while open records still rest on this account id (decisions
        # §754). Asked identically whether the account or only the membership
        # would go, so the answer says nothing of which: the account branch
        # would retire the id the segregation-of-duties sets hold (adding the
        # address again makes a new one, free to approve its own invoice), and
        # either branch would strand what is assigned to the person. Before
        # any leg has changed or deleted anything. Work someone else put on
        # them goes to the owner instead (§868), below, once nothing else can
        # refuse.
        to_hand_over = await refuse_while_open_records_hold(control_db, organization_id, subject_id)
    if membership_only:
        await _take_off_address_lists(
            control_db,
            tenant_db,
            subject_id=subject_id,
            organization_id=organization_id,
            addresses=[user.email],
            actor_id=actor_id,
            result=result,
        )
        await hand_over_or_refuse(
            tenant_db,
            control_db,
            organization_id=organization_id,
            subject_id=subject_id,
            actor_id=actor_id,
            holds=to_hand_over,
            held=held,
        )
        return await _erase_membership(
            user=user,
            membership=membership,
            organization_id=organization_id,
            control_db=control_db,
            tenant_db=tenant_db,
            result=result,
            now=now,
            actor_id=actor_id,
            new_home=new_home,
        )

    # From here on the ACCOUNT is erased.
    held_elsewhere: list[tuple[uuid.UUID, str, str, str, dict[str, int]]] = []
    if account_request:
        # The person's own request. Each workspace is the controller of its
        # own records of them, so the account goes only once they are an
        # active member of no OTHER workspace (they leave each one first,
        # `POST /api/auth/memberships/leave`). Re-read here, under the account
        # lock: the route's own check ran before it.
        elsewhere = (
            await control_db.execute(
                select(func.count())
                .select_from(Membership)
                .where(
                    Membership.user_id == subject_id,
                    Membership.organization_id != organization_id,
                    Membership.is_active.is_(True),
                )
            )
        ).scalar_one()
        if elsewhere:
            raise AccountStillInWorkspaces()
        # Nor while another workspace's open records rest on the id, whatever
        # the state of the membership there (decisions §754), unless every one
        # of them can hand them to its owner (§868).
        held_elsewhere = await open_records_holding_elsewhere(
            control_db, organization_id, subject_id
        )
    # The backstop that keeps a workspace from ever being left without its
    # owner's account: this workspace's owner was refused above, and an owner
    # is an active member, so nothing should reach this line owning one.
    await refuse_if_owns_any(control_db, user.id)
    # Before the hand-over, which commits in other workspaces.
    await _take_off_address_lists(
        control_db,
        tenant_db,
        subject_id=subject_id,
        organization_id=organization_id,
        addresses=[] if tombstoned else [user.email],
        actor_id=actor_id,
        result=result,
    )
    await hand_over_or_refuse(
        tenant_db,
        control_db,
        organization_id=organization_id,
        subject_id=subject_id,
        actor_id=actor_id,
        holds=to_hand_over,
        elsewhere=held_elsewhere,
        held=held,
    )

    # An out-of-office another member of this workspace set naming this person
    # is cleared and audited (`auth.delegation.cleared`, after the commit),
    # exactly as `memberships.remove_membership` does when the membership is
    # what goes: a delegation to an erased account covers nothing, and the
    # workspace's trail must read the same whichever branch ran. A re-run
    # finds none and writes nothing.
    from app.services.delegation import (
        clear_delegations_naming_stmt,
        lock_workspace_delegations,
        queue_delegate_ended_audits,
    )

    await lock_workspace_delegations(control_db, organization_id)
    delegators = (
        (await control_db.execute(clear_delegations_naming_stmt(organization_id, subject_id)))
        .scalars()
        .all()
    )
    queue_delegate_ended_audits(control_db, organization_id, subject_id, delegators)

    # The storage + auth legs run before the tombstone check, so they reach a
    # subject erased before those legs existed (see `_erase_documents`).
    if tenant_db is not None:
        await _erase_documents(
            subject_type=SUBJECT_USER,
            subject_id=subject_id,
            organization_id=organization_id,
            tenant_db=tenant_db,
            result=result,
            now=now,
        )
    await _erase_auth_material(subject_id=subject_id, control_db=control_db, result=result)

    await _forget_credential_state(subject_id)

    # The push registrations are a persistent identifier of the subject's own
    # phone, not a financial record — dropped outright, like passkeys. Locale is
    # a preference of a person who no longer has an account. Both run before
    # the tombstone check for the same reason the legs above do: a subject
    # erased before these columns were covered still holds them.
    #
    # `device_fields` is what the WORKSPACE is told went (with the six
    # identity fields, `fields_redacted`): this membership's settings and
    # this workspace's invitations, the same formula `_erase_membership`
    # reports. `account_fields` is what was cleared of the account itself;
    # it makes a re-run real work but is never reported, because whether a
    # person had set a language or enrolled a second factor is a fact about
    # their account, not this workspace's (decisions §732).
    device_fields = 0
    account_fields = 0
    # Per membership since migration 0178 (#614 Phase 5); the account-level
    # columns they were copied from are blanked too until they are dropped.
    # Every membership the account still has: this workspace's, and, on the
    # person's own request, any that another workspace had already ended.
    own_memberships = (
        (await control_db.execute(select(Membership).where(Membership.user_id == user.id)))
        .scalars()
        .all()
    )
    device_fields += int(bool(membership.device_tokens))
    if user.legacy_device_tokens or any(m.device_tokens for m in own_memberships):
        user.legacy_device_tokens = {}
        for m in own_memberships:
            m.device_tokens = {}
        account_fields += 1
    if user.locale is not None:
        user.locale = None
        account_fields += 1
    # When a second factor was enrolled is a fact about a credential that no
    # longer exists.
    if user.mfa_enrolled_at is not None:
        user.mfa_enrolled_at = None
        account_fields += 1
    # Notification preferences are a setting of a person who no longer has an
    # account; nothing reads them for an inactive user.
    device_fields += int(bool(membership.notification_prefs))
    if user.legacy_notification_prefs or any(m.notification_prefs for m in own_memberships):
        user.legacy_notification_prefs = {}
        for m in own_memberships:
            m.notification_prefs = {}
        account_fields += 1
    # The stale account-level copy of the out-of-office (read by nothing
    # since migration 0178) goes with the other legacy columns.
    if user.legacy_delegate_to_id is not None or user.legacy_delegate_until is not None:
        user.legacy_delegate_to_id = None
        user.legacy_delegate_until = None
        account_fields += 1
    # The person's own out-of-office in this workspace ends with them, as it
    # does when the membership is what goes. Nothing in flight needs it: an
    # approval still assigned to this person, or a seat that names them, was
    # settled or handed to the workspace's owner above (decisions §754, §868).
    # Not counted, so a re-run answers as the other branch's does.
    membership.delegate_to_id = None
    membership.delegate_until = None
    # The role grants go too, as they do when the membership is what goes
    # (`remove_membership`). The tombstone keeps its membership so the trail
    # can still resolve the id, but it is on no roster and cannot be edited
    # by id (decisions §738), so a grant left on it would hold a custom role
    # ("assigned to 1 user") with nobody to detach it from. Not counted, so
    # the answer reads the same as the other branch's; a re-run finds none.
    from app.models.user import UserRole

    await control_db.execute(
        sa_delete(UserRole).where(UserRole.membership_id.in_([m.id for m in own_memberships]))
    )

    # Tenant-side content about the subject that is not a financial record
    # (`_erase_user_tenant_content`).
    if tenant_db is not None:
        await _erase_user_tenant_content(
            subject_id=subject_id,
            organization_id=organization_id,
            tenant_db=tenant_db,
            result=result,
        )

    # The workspace's invitations of this person (#614 Phase 3, decisions
    # §703): each holds their address and the name the inviter typed, and none
    # is a financial record. Deleted outright, pending or settled; counted with
    # the other dropped fields so a re-run that found one is not a no-op.
    device_fields += int(
        (
            await control_db.execute(
                sa_delete(MembershipInvitation).where(
                    MembershipInvitation.organization_id == organization_id,
                    or_(
                        MembershipInvitation.accepted_user_id == subject_id,
                        MembershipInvitation.invited_user_id == subject_id,
                        email_matches(MembershipInvitation.email, user.email),
                    ),
                )
            )
        ).rowcount
        or 0
    )
    # Any OTHER workspace's invitation still waiting for this account: it can
    # never be accepted by a person who no longer has one (security review
    # L2). Deleted, and deliberately not counted: the number this workspace
    # is told must not say that another workspace had invited the person.
    await control_db.execute(
        sa_delete(MembershipInvitation).where(
            MembershipInvitation.invited_user_id == subject_id,
            MembershipInvitation.accepted_at.is_(None),
        )
    )
    # One it ACCEPTED there stays, because rules read it by account id (who a
    # partner brought in, which admins are independent), but no longer says who
    # the person was. Not counted, for the same reason. Locked by id, last, the
    # order every other writer of these rows takes (decisions §884, §888).
    accepted_elsewhere = (
        (
            await control_db.execute(
                select(MembershipInvitation)
                .where(
                    MembershipInvitation.accepted_user_id == subject_id,
                    MembershipInvitation.full_name != REDACTED,
                )
                .order_by(MembershipInvitation.id)
                .with_for_update()
            )
        )
        .scalars()
        .all()
    )
    for invitation in accepted_elsewhere:
        invitation.email = _redacted_email(subject_id)
        invitation.full_name = REDACTED
    # What they configured here while dependent is suspended, and the payment
    # controls they set are flagged, as when the membership is what goes
    # (`partner_staff.mark_ended_by_workspace`): erasing the writer is no review
    # of what they wrote (§703, §948). After the invitations, that function's
    # order, under this workspace's row, held above. A workspace that had
    # already ended them did this then.
    from app.services.config_suspension import suspend_writes_of

    await suspend_writes_of(control_db, org_id=organization_id, user_ids=[subject_id])
    # A change of address they asked for and never confirmed (§952). Not counted.
    await control_db.execute(
        sa_delete(EmailChangeRequest).where(EmailChangeRequest.user_id == subject_id)
    )
    # What they typed to sign up: address, name, company and IP. Not counted.
    if not tombstoned:
        await forget_address(control_db, user.email)

    # Idempotency: a prior erasure is detected by `users.erased_at`, which
    # the last run stamped (decisions §829). Deleting a leftover
    # passkey, revoking a live session or dropping a device registration is
    # real work, so a re-run that found any of them is NOT a no-op.
    if tombstoned:
        result.fields_redacted = device_fields
        result.already_erased = not (
            result.passkeys_deleted
            or result.assistant_usage_rows_deleted
            or result.sessions_revoked
            or result.documents_deleted
            or device_fields
            or account_fields
            or result.notifications_deleted
            or result.chat_names_cleared
            or result.conversations_deleted
            or result.report_recipient_entries_removed
        )
        if not result.already_erased:
            result.record_counts = _user_record_counts(result, users=0)
        return result

    user.erased_at = now
    user.email = _redacted_email(subject_id)
    user.full_name = REDACTED
    user.sso_provider = None
    user.sso_provider_id = None
    user.hashed_password = None
    user.mfa_secret = None
    user.mfa_enabled = False
    user.is_active = False
    result.fields_redacted = 6 + device_fields
    result.record_counts = _user_record_counts(result, users=1)
    return result


def _user_record_counts(result: ErasureResult, *, users: int) -> dict[str, int]:
    """PII-free breakdown for the `user` leg — counts only, never identifiers."""
    # No passkey count: how many passkeys a person had is a fact about their
    # account, which a workspace is not told (decisions §730, §732).
    counts = {"users": users}
    if result.assistant_usage_rows_deleted:
        counts["assistant_usage_rows_deleted"] = result.assistant_usage_rows_deleted
    if result.sessions_revoked:
        counts["sessions_revoked"] = result.sessions_revoked
    if result.notifications_deleted:
        counts["notifications_deleted"] = result.notifications_deleted
    if result.chat_names_cleared:
        counts["chat_author_names_cleared"] = result.chat_names_cleared
    if result.conversations_deleted:
        counts["assistant_conversations_deleted"] = result.conversations_deleted
    if result.report_recipient_entries_removed:
        counts["report_recipient_entries_removed"] = result.report_recipient_entries_removed
    if result.privacy_contact_removed:
        counts["privacy_contact_removed"] = 1
    return _with_document_counts(counts, result)


def _with_document_counts(counts: dict[str, int], result: ErasureResult) -> dict[str, int]:
    """Append the storage-leg counters when the leg found anything."""
    if result.documents_deleted:
        counts["documents_deleted"] = result.documents_deleted
    if result.documents_retained:
        counts["documents_retained"] = result.documents_retained
    if result.documents_failed:
        counts["documents_failed"] = result.documents_failed
    if result.orphaned_objects_deleted:
        counts["orphaned_objects_deleted"] = result.orphaned_objects_deleted
    if result.orphaned_objects_failed:
        counts["orphaned_objects_failed"] = result.orphaned_objects_failed
    return counts


async def erase_vendor_user(
    *,
    subject_id: uuid.UUID,
    organization_id: uuid.UUID,
    tenant_db: AsyncSession,
    now: datetime | None = None,
) -> ErasureResult:
    now = now or datetime.now(UTC)
    result = ErasureResult()
    vu = (
        await tenant_db.execute(select(VendorUser).where(VendorUser.id == subject_id))
    ).scalar_one_or_none()
    if vu is None:
        result.already_erased = True
        return result

    await _erase_documents(
        subject_type=SUBJECT_VENDOR_USER,
        subject_id=subject_id,
        organization_id=organization_id,
        tenant_db=tenant_db,
        result=result,
        now=now,
    )
    # Like the storage leg, these run before the tombstone check so a re-run
    # reaches a subject erased before they existed.
    await _revoke_sessions(subject_id, result)
    chat_redacted = await _redact_supplier_chat(
        tenant_db, SupplierChatMessage.author_user_id == subject_id
    )
    requests_redacted, requests_closed = await _redact_change_requests(
        tenant_db,
        VendorChangeRequest.requested_by_vendor_user_id == subject_id,
        VendorChangeRequest.organization_id == organization_id,
        now=now,
        result=result,
    )

    was_tombstoned = vendor_user_is_erased(vu)
    profile_changed = _redact_vendor_user(vu, now=now)
    if not (
        profile_changed
        or chat_redacted
        or requests_redacted
        or result.documents_deleted
        or result.sessions_revoked
    ):
        result.already_erased = True
        return result

    result.fields_redacted = 0 if was_tombstoned else 5
    counts = {"vendor_users": 0 if was_tombstoned else 1}
    if result.sessions_revoked:
        counts["sessions_revoked"] = result.sessions_revoked
    if chat_redacted:
        counts["chat_messages_redacted"] = chat_redacted
    if requests_redacted:
        counts["change_requests_redacted"] = requests_redacted
    if requests_closed:
        counts["change_requests_closed"] = requests_closed
    result.record_counts = _with_document_counts(counts, result)
    return result


async def erase_vendor_contact(
    *,
    subject_id: uuid.UUID,
    organization_id: uuid.UUID,
    tenant_db: AsyncSession,
    now: datetime | None = None,
) -> ErasureResult:
    """Redact a vendor's contact PII; preserve the legal payee + money trail.

    ``vendor.name`` is preserved — it's denormalised onto every Invoice's
    ``vendor_name`` (a record we must legally retain), and nulling it would
    orphan the financial trail. Only the *contact* fields a data subject can
    demand erased are redacted. We also redact the supplier-authored chat
    message bodies (free-text PII) but keep the thread + the AP side.

    The Vendor model has no generic ``meta`` JSONB, so a prior run is detected
    by whether the contact fields are already all NULL (and no portal user / chat
    body still needs redacting).
    """
    now = now or datetime.now(UTC)
    result = ErasureResult()
    vendor = (
        await tenant_db.execute(
            select(Vendor).where(Vendor.id == subject_id, Vendor.organization_id == organization_id)
        )
    ).scalar_one_or_none()
    if vendor is None:
        result.already_erased = True
        return result

    # Storage leg first — see `_erase_documents` for why it precedes the
    # idempotency check and why the objects go before the caller commits.
    await _erase_documents(
        subject_type=SUBJECT_VENDOR_CONTACT,
        subject_id=subject_id,
        organization_id=organization_id,
        tenant_db=tenant_db,
        result=result,
        now=now,
    )

    # Idempotency: if every contact PII field is already cleared, this is a
    # re-run — no-op.
    contact_fields_cleared = (
        vendor.email is None
        and vendor.phone is None
        and vendor.address is None
        and vendor.tax_id is None
        and vendor.bank_details is None
        and vendor.beneficial_owner_data is None
    )

    fields_redacted = 0
    if not contact_fields_cleared:
        if vendor.email is not None:
            vendor.email = None
            fields_redacted += 1
        if vendor.phone is not None:
            vendor.phone = None
            fields_redacted += 1
        if vendor.address is not None:
            vendor.address = None
            fields_redacted += 1
        if vendor.tax_id is not None:
            vendor.tax_id = None
            fields_redacted += 1
        if vendor.bank_details is not None:
            vendor.bank_details = None
            fields_redacted += 1
        if vendor.beneficial_owner_data is not None:
            vendor.beneficial_owner_data = None
            fields_redacted += 1

    # What a sync recorded as typed there before it is a second copy (§1040).
    forget_values(vendor, ("email", "phone", "address", "tax_id"))

    # Redact any portal users for this vendor too (their email/name is the same
    # natural person's PII).
    portal_users = (
        (await tenant_db.execute(select(VendorUser).where(VendorUser.vendor_id == subject_id)))
        .scalars()
        .all()
    )
    portal_redacted = 0
    for vu in portal_users:
        await _revoke_sessions(vu.id, result)
        portal_redacted += int(_redact_vendor_user(vu, now=now))

    # Redact supplier-authored chat on this vendor's invoices (free-text PII
    # the supplier wrote): the threads reach the vendor through its invoices.
    from app.models.invoice import Invoice

    vendor_invoice_ids = select(Invoice.id).where(
        Invoice.vendor_id == subject_id, Invoice.organization_id == organization_id
    )
    vendor_thread_ids = select(SupplierChatThread.id).where(
        SupplierChatThread.invoice_id.in_(vendor_invoice_ids)
    )
    chat_redacted = await _redact_supplier_chat(
        tenant_db, SupplierChatMessage.thread_id.in_(vendor_thread_ids)
    )

    # The bank / tax-ID proposals staged for this vendor, from the portal or
    # by AP, carry the same banking PII the vendor row did. A merge moves them
    # to another vendor, so one is this vendor's if it is on it, was raised for
    # it, or was applied to it (decisions §917).
    requests_redacted, requests_closed = await _redact_change_requests(
        tenant_db,
        or_(
            VendorChangeRequest.vendor_id == subject_id,
            VendorChangeRequest.raised_for_vendor_id == subject_id,
            VendorChangeRequest.applied_to_vendor_id == subject_id,
        ),
        VendorChangeRequest.organization_id == organization_id,
        now=now,
        result=result,
    )
    screens_redacted = await _redact_sanctions_payloads(tenant_db, subject_id, organization_id, now)
    # A request staged before migration 0191 and moved here by a merge has no
    # trace of this vendor; list those on the vendor it went into (§954).
    result.unattributed_change_requests = await unattributed_change_requests(
        tenant_db, vendor_id=subject_id, organization_id=organization_id
    )
    unattributed = len(result.unattributed_change_requests)

    if (
        contact_fields_cleared
        and portal_redacted == 0
        and chat_redacted == 0
        and requests_redacted == 0
        and screens_redacted == 0
        and result.documents_deleted == 0
        and result.sessions_revoked == 0
    ):
        result.already_erased = True
        if unattributed:
            result.record_counts = {"change_requests_origin_unknown": unattributed}
        return result

    result.fields_redacted = fields_redacted
    result.record_counts = _with_document_counts(
        {
            "vendors": 1,
            "vendor_contact_fields": fields_redacted,
            "portal_users_redacted": portal_redacted,
            "chat_messages_redacted": chat_redacted,
            "change_requests_redacted": requests_redacted,
            "change_requests_closed": requests_closed,
            "sanctions_payloads_redacted": screens_redacted,
        },
        result,
    )
    if result.sessions_revoked:
        result.record_counts["sessions_revoked"] = result.sessions_revoked
    if unattributed:
        result.record_counts["change_requests_origin_unknown"] = unattributed
    return result


async def erase_subject(
    *,
    subject_type: str,
    subject_id: uuid.UUID,
    organization_id: uuid.UUID,
    control_db: AsyncSession,
    tenant_db: AsyncSession,
    now: datetime | None = None,
    actor_id: uuid.UUID | None = None,
    override_open_records: bool = False,
) -> ErasureResult:
    """Dispatch erasure to the per-subject-type redactor.

    ``override_open_records`` is an admin's override of a deferral (decisions
    §859); it reaches only the ``user`` leg, the only one open records hold.

    ``actor_id`` is the admin asking; the ``user`` leg's guards read it (an
    owner or a claim party is protected from everyone but themselves).

    Never commits and never touches a money field or an ``audit_log`` row. It
    DOES delete storage objects (irreversibly, before the caller commits) and,
    for a ``user`` subject, passkey rows + live sessions — see the module
    docstring for why each is ordered where it is.
    """
    if subject_type == SUBJECT_USER:
        return await erase_user(
            subject_id=subject_id,
            organization_id=organization_id,
            control_db=control_db,
            tenant_db=tenant_db,
            now=now,
            actor_id=actor_id,
            override_open_records=override_open_records,
        )
    if subject_type == SUBJECT_VENDOR_USER:
        return await erase_vendor_user(
            subject_id=subject_id,
            organization_id=organization_id,
            tenant_db=tenant_db,
            now=now,
        )
    if subject_type == SUBJECT_VENDOR_CONTACT:
        return await erase_vendor_contact(
            subject_id=subject_id,
            organization_id=organization_id,
            tenant_db=tenant_db,
            now=now,
        )
    raise ValueError(f"Unknown subject_type: {subject_type}")

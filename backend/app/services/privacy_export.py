"""DSAR export — assemble everything held about a data subject (GDPR Art. 15 /
CCPA right-to-know) into a portable JSON bundle.

Three subject types, each living in a different place:

  * ``user``           — a control-plane :class:`User` (AP-team member) AS A
                         MEMBER OF THIS WORKSPACE: the identity the workspace
                         holds, the membership and its settings and roles from
                         the control DB; the tenant DB contributes the CONTENT
                         of their activity (the audit actions they authored,
                         their in-app notifications, their assistant
                         conversations, their expenses).
                         Never another workspace's data, and never a fact that
                         belongs to the person's account (passkeys, IdP link,
                         second-factor state, language, acceptances given
                         elsewhere): those are in the person's own export,
                         :func:`build_account_export` (decisions §730,
                         §731). Art. 15 is a right to the data, not to a
                         tally of it — the legacy ``activity`` counts are
                         still returned beside it so nothing that read them
                         breaks.
  * ``vendor_user``    — a tenant :class:`VendorUser` (supplier-portal login).
  * ``vendor_contact`` — the contact PII on a tenant :class:`Vendor` (the
                         supplier company's own contact details), plus a
                         summary of the business records tied to that vendor
                         (invoices, payments, portal users, chat).

The bundle is the subject's data only. Every query is filtered by the resolved
subject id AND the caller's ``organization_id`` so a DSAR for one subject can
never surface another subject's — or another tenant's — data. Money fields in
the related-records summary are serialised as **string-Decimal** (never float),
and only field *values that belong to this subject* are included.

**Banking data is masked by default and unmasking is a separate, gated act.**
``vendor.bank_details`` and ``vendor.beneficial_owner_data`` were returned
verbatim here, which made a routine admin-only DSAR the one surface in the
product that emits a full account / routing number / IBAN into a downloadable
file — the same asset the dual-control change queue exists to protect, with none
of the ceremony. Every bundle now reduces them through
``utils/bank_masking``; ``include_banking=True`` returns them whole and is
gated on the ``vendor.bank_change.approve`` permission and separately audited by
the router. See ``docs/decisions.md`` § 182.

**Stored documents are enumerated, not inlined.** The manifest comes from the
shared traversal in ``services/privacy_documents`` — the same walk the erasure
leg deletes through — so the two can never disagree about what is held.

**Every high-volume collection is capped in the response, and the complete set
is one download away.** The collections that can grow without bound for a
single subject — audit events, notifications, expense reports and their
expenses, chat messages, contracts, virtual cards, a vendor's invoices and
payments, the privacy requests about the subject, and the document manifest —
are cut at :data:`MAX_EXPORT_ROWS` in the ``POST /privacy/dsar`` response and
wrapped by :func:`_capped` with a ``truncated`` flag and the true total beside
them. That response is built on the event loop and held in memory whole, so it
has to be bounded. A cap is not a completeness answer on its own, though: GDPR
Art. 15 owes the subject the whole set, not a tally of what was left out. So
every capped section is declared once as a :class:`_Section` (a column select
plus its serialiser), and the same declaration drives both readers —
:func:`build_dsar_bundle` reads the first :data:`MAX_EXPORT_ROWS` of it, and
:func:`stream_full_dsar_bundle` streams all of it off a server-side cursor,
uncapped, for ``GET /privacy/dsar/{id}/bundle``.
One declaration means the preview and the complete bundle cannot disagree about
what a section holds (``docs/decisions.md`` §369). The few small,
naturally-bounded lists — a user's roles and push devices, a vendor's
portal users — are returned whole in both.

Pure-ish: the gather functions take the sessions and return plain dicts; the API
layer owns the session lifecycle, the audit write, and the request-row insert.
"""

from __future__ import annotations

import json
import uuid
from collections.abc import AsyncIterator, Callable
from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import ColumnElement, Select, and_, case, exists, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased, selectinload

from app.models.assistant import AssistantUserUsage, Conversation, ConversationMessage
from app.models.contract import Contract
from app.models.data_subject_request import (
    SUBJECT_USER,
    SUBJECT_VENDOR_CONTACT,
    SUBJECT_VENDOR_USER,
    DataSubjectRequest,
)
from app.models.email_change import EmailChangeRequest
from app.models.expense import Expense, ExpenseReport
from app.models.invoice import Invoice
from app.models.legal_acceptance import LegalAcceptance
from app.models.membership import Membership
from app.models.membership_invitation import MembershipInvitation
from app.models.notification import Notification
from app.models.organization import Organization
from app.models.owner_claim import OwnerClaim, OwnerClaimCosignature
from app.models.ownership_dispute import OwnershipDispute, OwnershipDisputeDocument
from app.models.payment import Payment
from app.models.sanctions_adjudication import SanctionsAdjudication
from app.models.sanctions_check import SanctionsCheck
from app.models.supplier_chat import ChatAuthorRole, SupplierChatMessage, SupplierChatThread
from app.models.user import User
from app.models.vendor import Vendor
from app.models.vendor_change_request import VendorChangeRequest
from app.models.vendor_user import VendorUser
from app.models.vendor_user_legal_acceptance import VendorUserLegalAcceptance
from app.models.virtual_card import VirtualCard
from app.models.webauthn_credential import WebAuthnCredential
from app.models.webauthn_credential_workspace import WebAuthnCredentialWorkspace
from app.models.workflow import AuditLog
from app.services.erasure_deferral_notices import answer_term, asked_by_the_person
from app.services.erp_field_origin import VENDOR_FIELDS, replaced_values
from app.services.member_names import is_erased_account, is_erased_member, not_erased
from app.services.memberships import load_member
from app.services.owner_claims import REASON_OWNER_CANCELLED, REASON_TRANSFERRED
from app.services.privacy_contact import stored_contact
from app.services.privacy_documents import collect_subject_documents, documents_manifest
from app.services.sanctions_categories import categories_from_raw_response
from app.services.screened_vendor import own_screen_clause
from app.utils.bank_masking import mask_bank_details, mask_beneficial_owner_data
from app.utils.emails import email_matches, normalize_email


class SubjectNotFound(Exception):
    """The requested subject could not be resolved within this tenant/org."""


class BankingDisclosureNotPermitted(Exception):
    """``include_banking`` was asked for where it cannot apply."""


#: Per-collection row cap of the INLINE response (``POST /privacy/dsar``). Large
#: enough that a normal subject's export is complete inline, small enough that a
#: pathological one cannot build an unbounded response on the event loop. A
#: truncated collection says so, reports its true total, and the response points
#: at the complete bundle (:func:`stream_full_dsar_bundle`), which has no cap.
MAX_EXPORT_ROWS = 1000

#: Rows fetched per server-side cursor round trip, and rows rendered per emitted
#: chunk, when the complete bundle is streamed.
STREAM_CHUNK_ROWS = 500


def _capped(rows: list, total: int) -> dict:
    """Wrap a capped collection with its true total, so a tally is never silent."""
    return {
        "total": total,
        "returned": len(rows),
        "truncated": total > len(rows),
        "items": rows,
    }


#: The bundle sections counted into the response's typed ``record_counts``.
#: The admin page builds its "what this bundle holds" summary from these, in
#: the reader's language, rather than from anything the server wrote in prose
#: (docs/decisions.md §360). A new list-shaped section must be added here —
#: ``tests/test_privacy_record_counts.py`` fails on one that is not — and the
#: frontend label map (``frontend/src/lib/types/privacy.ts``) reads this tuple.
DSAR_COUNTED_SECTIONS: tuple[str, ...] = (
    "roles",
    "push_devices",
    "passkeys",
    "legal_acceptances",
    "assistant_usage",
    "ownership_disputes",
    "ownership_claims",
    "audit_events",
    "notifications",
    "assistant_conversations",
    "assistant_messages",
    "expense_reports",
    "expenses",
    "related_invoices",
    "related_payments",
    "portal_users",
    "contracts",
    "virtual_cards",
    "chat_messages",
    "vendor_change_requests",
    "sanctions_checks",
    "sanctions_adjudications",
    "privacy_requests",
    "documents",
)


def bundle_record_counts(bundle: dict) -> dict[str, int]:
    """How many records each counted section of a DSAR bundle holds.

    A list counts its length; a capped collection or the document manifest
    counts its true ``total`` (not the returned page, so a truncated section
    still reports what is held). Sections a subject type does not have are
    absent rather than zero.
    """
    counts: dict[str, int] = {}
    for section in DSAR_COUNTED_SECTIONS:
        value = bundle.get(section)
        if isinstance(value, list):
            counts[section] = len(value)
        elif isinstance(value, dict) and isinstance(value.get("total"), int):
            counts[section] = value["total"]
    return counts


def truncated_sections(bundle: dict) -> list[str]:
    """The counted sections of a bundle that the inline response cut short.

    Empty means the inline bundle is the whole of what is held, and the
    response says ``complete: true``. Anything listed is held in full in the
    streamed bundle (``GET /privacy/dsar/{id}/bundle``).
    """
    return [
        section
        for section in DSAR_COUNTED_SECTIONS
        if isinstance(bundle.get(section), dict) and bundle[section].get("truncated") is True
    ]


def _jsonable(value: Any) -> Any:
    """Coerce a column value to something JSON-serialisable.

    Decimals → string (money-exact, never float); datetimes/dates → ISO; UUIDs →
    str. Everything else passes through.
    """
    if isinstance(value, Decimal):
        return str(value)
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    if isinstance(value, uuid.UUID):
        return str(value)
    return value


def _json_default(value: Any) -> Any:
    """``json.dumps`` fallback for the streamed bundle: the same coercions as
    :func:`_jsonable`, and a ``TypeError`` for anything else rather than a
    silent ``str()`` of an object nobody meant to export."""
    coerced = _jsonable(value)
    if coerced is value:
        raise TypeError(f"not JSON-serialisable in a DSAR bundle: {type(value).__name__}")
    return coerced


def _dumps(value: Any) -> str:
    return json.dumps(value, default=_json_default, separators=(",", ":"), ensure_ascii=False)


# ---------------------------------------------------------------------------
# Section declarations — one per high-volume collection, shared by the capped
# inline reader and the uncapped streamed one.
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class _Section:
    """One high-volume bundle section.

    ``query`` selects plain COLUMNS (never an ORM entity), filtered to the
    subject and the org, ordered, and unlimited. Columns because the streamed
    reader walks it off a server-side cursor, and a streamed entity would pile
    up in the session's identity map — the same reason the audit export selects
    columns (``api/audit._stream_entries``). ``serialize`` turns one row into
    the bundle entry; both readers call it, so the inline preview and the
    complete bundle render a row identically.
    """

    name: str
    query: Select
    serialize: Callable[[Any], dict]


async def _section_total(db: AsyncSession, section: _Section) -> int:
    counted = select(func.count()).select_from(section.query.order_by(None).subquery())
    return int((await db.execute(counted)).scalar_one())


async def _read_capped(db: AsyncSession, section: _Section) -> dict:
    """The inline reader: the first :data:`MAX_EXPORT_ROWS` rows + the true total."""
    total = await _section_total(db, section)
    rows = (await db.execute(section.query.limit(MAX_EXPORT_ROWS))).all()
    return _capped([section.serialize(r) for r in rows], total)


@dataclass
class _BundlePlan:
    """Everything one subject's bundle is made of.

    ``head`` holds the small, naturally-bounded parts, already read (profile,
    roles, passkeys, the vendor record, portal users). ``documents`` is the
    stored-object traversal, kept apart because the inline response caps its
    listing and the streamed bundle does not. ``sections`` are the high-volume
    collections, not yet read. ``tail`` derives any trailing tallies from the
    sections' true totals (the vendor bundle's legacy ``counts``).
    """

    head: dict
    documents: list
    sections: list[_Section]
    tail: Callable[[dict[str, int]], dict] = field(default=lambda totals: {})


def _documents_view(docs: list, *, cap: int | None) -> dict:
    """The document manifest, its listing cut at ``cap`` when one is given.

    ``total`` is always the whole traversal; ``returned`` / ``truncated`` say
    whether the listing below it is all of it.
    """
    manifest = documents_manifest(docs)
    listing = manifest["documents"]
    if cap is not None and len(listing) > cap:
        listing = listing[:cap]
    manifest["documents"] = listing
    manifest["returned"] = len(listing)
    manifest["truncated"] = manifest["total"] > len(listing)
    return manifest


# ---------------------------------------------------------------------------
# privacy requests — the same section for every subject type
# ---------------------------------------------------------------------------

# The marker that stands where a staff note on a privacy request was withheld:
# an override's reason (decisions §859), an erasure's note, an unmasked
# export's justification. It says a note exists and who to ask. It names no
# legal basis, unlike `FRAUD_CONTROL_NOTE_WITHHELD`: these notes are about how
# a request was handled, not about payment fraud (decisions §879).
PRIVACY_REQUEST_NOTE_WITHHELD = (
    "Withheld: an internal note about how this request was handled. "
    "Ask the organization that gave you this file if you want it reviewed."
)


def _privacy_request_entry(r: Any) -> dict:
    """One privacy request about the subject. ``r`` is a column row carrying
    every column :data:`_PRIVACY_REQUEST_COLUMNS` names.

    Who recorded it and who extended it name employees and are left out, as
    a reviewer's id is elsewhere (Art. 15(4)); what is said is whether the
    subject made it in the app themselves. An extension's reason is owed to
    the person (Art. 12(3), decisions §867). A note is staff's and withheld,
    except on a request the subject made, where no one else wrote it.
    """
    own = asked_by_the_person(r)
    term = answer_term(r)
    return {
        "id": str(r.id),
        "request": r.request_type,
        "status": r.status,
        "requested_at": _jsonable(r.created_at),
        "requested_in_app_by_subject": own,
        "answered_at": _jsonable(r.completed_at),
        # The date in force while the request waits; None once it is answered.
        "answer_due": _jsonable(term.due) if term else None,
        # What an erasure waits, or waited, on: counts per kind, no record.
        "held_by": (r.record_counts or {}).get("held_by"),
        "extension": (
            {
                "due": _jsonable(r.extended_due),
                # None once the erasure is done, which clears it.
                "reason": r.extension_reason,
                "recorded_at": _jsonable(r.extended_at),
                # None: not known to have been emailed.
                "emailed_at": _jsonable(r.extension_emailed_at),
            }
            if r.extended_due
            else None
        ),
        "note": r.note if own or not r.note else PRIVACY_REQUEST_NOTE_WITHHELD,
    }


#: `requested_by` is read to tell the subject's own request from the
#: workspace's and is never returned.
_PRIVACY_REQUEST_COLUMNS = (
    DataSubjectRequest.id,
    DataSubjectRequest.request_type,
    DataSubjectRequest.subject_id,
    DataSubjectRequest.status,
    DataSubjectRequest.requested_by,
    DataSubjectRequest.created_at,
    DataSubjectRequest.completed_at,
    DataSubjectRequest.record_counts,
    DataSubjectRequest.note,
    DataSubjectRequest.extended_due,
    DataSubjectRequest.extension_reason,
    DataSubjectRequest.extended_at,
    DataSubjectRequest.extension_emailed_at,
)


def _privacy_requests_section(
    subject_type: str, subject_id: uuid.UUID, organization_id: uuid.UUID
) -> _Section:
    """The privacy requests THIS workspace recorded about the subject, newest
    first, the export being generated included: the route records it before
    it builds the bundle, so the inline view and the download list the same."""
    return _Section(
        name="privacy_requests",
        query=select(*_PRIVACY_REQUEST_COLUMNS)
        .where(
            DataSubjectRequest.subject_type == subject_type,
            DataSubjectRequest.subject_id == subject_id,
            DataSubjectRequest.organization_id == organization_id,
        )
        .order_by(DataSubjectRequest.created_at.desc(), DataSubjectRequest.id),
        serialize=_privacy_request_entry,
    )


# ---------------------------------------------------------------------------
# Subject resolution
# ---------------------------------------------------------------------------


async def resolve_subject_id(
    *,
    subject_type: str,
    identifier: str,
    organization_id: uuid.UUID,
    control_db: AsyncSession,
    tenant_db: AsyncSession,
) -> uuid.UUID:
    """Resolve the subject identifier to a UUID, scoped to this org/tenant.

    Raises :class:`SubjectNotFound` if no matching subject exists *in this
    tenant* — which is also the cross-tenant guard: a User from another org, or
    a Vendor/VendorUser in another tenant's DB, never resolves here.
    """
    if subject_type == SUBJECT_USER:
        # A MEMBER of this workspace (#614 Phase 2), current or removed: an
        # account whose only tie to it is another workspace's never resolves.
        # An ERASED account is not a member for this purpose (decisions
        # §756). An erased person whose account was this workspace's
        # alone keeps a tombstoned row and its membership; one whose account
        # other workspaces use keeps neither here. Both resolve the same way,
        # as a former member below.
        member = (
            select(User.id)
            .join(Membership, Membership.user_id == User.id)
            .where(Membership.organization_id == organization_id, not_erased())
        )
        try:
            account_id: uuid.UUID | None = uuid.UUID(identifier.strip())
        except ValueError:
            account_id = None
        if account_id is None:
            # A member's address first, whatever it looks like: a live member
            # an admin or an IdP gave a tombstone-shaped address is still
            # found by it, and is never taken for the account it spells.
            row = (
                await control_db.execute(
                    member.where(func.lower(User.email) == identifier.strip().lower())
                )
            ).scalar_one_or_none()
            if row is not None:
                return row
            account_id = _tombstone_account_id(identifier)
            if account_id is None:
                raise SubjectNotFound("No user with that email in this organization")
        # By account id: a member, or a FORMER member (decisions §732).
        # Someone who left, was removed while other workspaces used their
        # account, or was erased, has no membership here that this workspace
        # may read and no address it may look up any more, but the workspace
        # still holds what they did in it. They are addressed by the id its
        # own audit trail names them by, and resolve only on THIS workspace's
        # evidence of them, so an id from anywhere else is the same "not
        # found" as an id that names nobody.
        row = (await control_db.execute(member.where(User.id == account_id))).scalar_one_or_none()
        if row is not None:
            return row
        if await _tenant_holds_records_of(
            tenant_db, account_id, organization_id
        ) or await _erased_membership_here(control_db, account_id, organization_id):
            return account_id
        raise SubjectNotFound("No member or former member with that id in this organization")

    if subject_type == SUBJECT_VENDOR_USER:
        row = (
            await tenant_db.execute(
                select(VendorUser.id).where(
                    func.lower(VendorUser.email) == identifier.strip().lower()
                )
            )
        ).scalar_one_or_none()
        if row is None:
            raise SubjectNotFound("No vendor user with that email in this tenant")
        return row

    if subject_type == SUBJECT_VENDOR_CONTACT:
        # Identifier is a Vendor UUID. (Vendor "contact" PII has no unique
        # natural key — many vendors share a blank/duplicate email — so the
        # subject is addressed by the vendor's own id.)
        try:
            vid = uuid.UUID(identifier.strip())
        except ValueError as exc:
            raise SubjectNotFound("vendor_contact identifier must be a vendor UUID") from exc
        row = (
            await tenant_db.execute(
                select(Vendor.id).where(Vendor.id == vid, Vendor.organization_id == organization_id)
            )
        ).scalar_one_or_none()
        if row is None:
            raise SubjectNotFound("No vendor with that id in this tenant")
        return row

    raise SubjectNotFound(f"Unknown subject_type: {subject_type}")


def _tombstone_account_id(identifier: str) -> uuid.UUID | None:
    """The account id inside the address an erasure leaves on an account row
    (``erased+<id>@redacted.invalid``), or ``None`` for any other text.

    That address is the id written another way, so it is looked up as the
    id: it finds an erased person whose row is gone from this workspace
    exactly as it finds one whose row is still here.
    """
    text = identifier.strip().lower()
    if not is_erased_account(text):
        return None
    try:
        return uuid.UUID(text.split("+", 1)[1].rsplit("@", 1)[0])
    except ValueError:
        return None


async def _erased_membership_here(
    control_db: AsyncSession, account_id: uuid.UUID, organization_id: uuid.UUID
) -> bool:
    """Is ``account_id`` an erased account that still has a membership row in
    this workspace? Its row is itself something the workspace holds, and a
    repeated erasure must be able to reach whatever an earlier one left on
    it. The row is never exported (:func:`_plan_user`)."""
    account = await load_member(
        control_db, account_id, organization_id, active_only=False, load_roles=False
    )
    return account is not None and is_erased_member(account)


def _loose_line_of(subject_id: uuid.UUID, organization_id: uuid.UUID) -> ColumnElement[bool]:
    """An expense line on no report that is ``subject_id``'s own: they created
    it, and not from a corporate-card transaction. A transaction names no
    cardholder, so whoever minted a line from one is stamped as its creator
    (``api/expense_cards``) though the spending may be a colleague's. What
    says so is the line's own creation audit row, which stays when the line is
    unmatched; a line the person typed and someone later matched to a card
    transaction is still theirs."""
    minted_from_card = exists().where(
        AuditLog.entity_id == Expense.id,
        AuditLog.action == "expense.created",
        AuditLog.details.has_key("from_card_transaction"),
    )
    return and_(
        Expense.report_id.is_(None),
        Expense.created_by_user_id == subject_id,
        Expense.organization_id == organization_id,
        ~minted_from_card,
    )


async def _tenant_holds_records_of(
    tenant_db: AsyncSession, account_id: uuid.UUID, organization_id: uuid.UUID
) -> bool:
    """Does THIS tenant hold anything an employee with ``account_id`` did or
    was sent: an audit row they authored, a notification addressed to them, a
    chat message they wrote for the AP team, a conversation they had with the
    assistant, an expense line of their own on no report, or a privacy request this
    workspace itself recorded about that id (its request history, which an
    erasure always writes, so a person this workspace erased is found here
    whatever else it holds of them)? Tenant rows only; the control plane is
    not asked who the id is."""
    for stmt in (
        select(DataSubjectRequest.id).where(
            DataSubjectRequest.subject_type == SUBJECT_USER,
            DataSubjectRequest.subject_id == account_id,
            DataSubjectRequest.organization_id == organization_id,
        ),
        select(AuditLog.id).where(
            AuditLog.actor_id == account_id, AuditLog.organization_id == organization_id
        ),
        select(Notification.id).where(
            Notification.recipient_user_id == account_id,
            Notification.organization_id == organization_id,
        ),
        select(SupplierChatMessage.id).where(
            SupplierChatMessage.author_user_id == account_id,
            SupplierChatMessage.author_role == ChatAuthorRole.ap_team,
        ),
        select(Conversation.id).where(
            Conversation.user_id == account_id, Conversation.organization_id == organization_id
        ),
        select(Expense.id).where(_loose_line_of(account_id, organization_id)),
    ):
        if (await tenant_db.execute(stmt.limit(1))).first() is not None:
            return True
    return False


# ---------------------------------------------------------------------------
# user — a control-plane User
# ---------------------------------------------------------------------------


def _user_sections(
    subject_id: uuid.UUID, organization_id: uuid.UUID, *, held_roles: set[str]
) -> list[_Section]:
    """The CONTENT of a user's activity. ``held_roles`` are the person's roles
    in force here, which decide what of an old assistant answer they may see.

    Audit rows omit ``details`` deliberately: an audit row an admin authored
    ABOUT another subject carries that subject's identifiers, and Art. 15(4)
    says an access right does not adversely affect the rights of others. What
    the user did — action, target, when — is theirs; what it recorded about
    someone else is not. The one detail that IS theirs is the client IP
    recorded for the request they made, returned as the supplier-portal plan
    returns it.

    The records an employee's work touched (invoices they uploaded or
    approved, exceptions they raised, a workspace closure they asked for, a
    DSAR they ran about someone else) are not separate sections: each of those acts is one of their
    ``audit_events`` (action + target id + time), and the records themselves
    are the organisation's business records about other parties — see
    ``backend/docs/privacy.md`` § What the export does not contain.
    """
    # Local: the orchestrator pulls in every assistant tool.
    from app.services.assistant.orchestrator import redact_stored_turn

    report_filter = (
        ExpenseReport.employee_user_id == subject_id,
        ExpenseReport.organization_id == organization_id,
    )

    def assistant_message(m: Any) -> dict:
        # As the person's own conversation history shows it: an answer built on
        # a tool their roles no longer allow is withheld. The tools are named;
        # what one returned is the workspace's records, not the person's data.
        content, invocations = redact_stored_turn(m.content, m.tool_calls, held_roles)
        return {
            "id": str(m.id),
            "conversation_id": str(m.conversation_id),
            "role": m.role,
            "content": content,
            "tools": [i.get("tool") for i in invocations],
            "created_at": _jsonable(m.created_at),
        }

    return [
        _Section(
            name="audit_events",
            query=select(
                AuditLog.id,
                AuditLog.action,
                AuditLog.entity_type,
                AuditLog.entity_id,
                AuditLog.details["ip"].astext.label("ip"),
                AuditLog.created_at,
            )
            .where(AuditLog.actor_id == subject_id, AuditLog.organization_id == organization_id)
            .order_by(AuditLog.created_at.desc(), AuditLog.id),
            serialize=lambda r: {
                "id": str(r.id),
                "action": r.action,
                "entity_type": r.entity_type,
                "entity_id": str(r.entity_id) if r.entity_id else None,
                "ip": r.ip,
                "created_at": _jsonable(r.created_at),
            },
        ),
        _Section(
            name="notifications",
            query=select(
                Notification.id,
                Notification.event_type,
                Notification.entity_type,
                Notification.entity_id,
                Notification.title,
                Notification.body,
                Notification.read_at,
                Notification.created_at,
            )
            .where(
                Notification.recipient_user_id == subject_id,
                Notification.organization_id == organization_id,
            )
            .order_by(Notification.created_at.desc(), Notification.id),
            serialize=lambda n: {
                "id": str(n.id),
                "event_type": n.event_type,
                "entity_type": n.entity_type,
                "entity_id": str(n.entity_id) if n.entity_id else None,
                "title": n.title,
                "body": n.body,
                "read_at": _jsonable(n.read_at),
                "created_at": _jsonable(n.created_at),
            },
        ),
        _Section(
            name="assistant_conversations",
            query=select(
                Conversation.id,
                Conversation.title,
                Conversation.created_at,
                Conversation.updated_at,
            )
            .where(
                Conversation.user_id == subject_id,
                Conversation.organization_id == organization_id,
            )
            .order_by(Conversation.created_at.desc(), Conversation.id),
            serialize=lambda c: {
                "id": str(c.id),
                "title": c.title,
                "created_at": _jsonable(c.created_at),
                "updated_at": _jsonable(c.updated_at),
            },
        ),
        _Section(
            name="assistant_messages",
            query=select(
                ConversationMessage.id,
                ConversationMessage.conversation_id,
                ConversationMessage.role,
                ConversationMessage.content,
                ConversationMessage.tool_calls,
                ConversationMessage.created_at,
            )
            .join(Conversation, Conversation.id == ConversationMessage.conversation_id)
            .where(
                Conversation.user_id == subject_id,
                Conversation.organization_id == organization_id,
            )
            # A turn's question and answer share one timestamp: question first.
            .order_by(
                ConversationMessage.created_at.desc(),
                ConversationMessage.conversation_id,
                case((ConversationMessage.role == "user", 0), else_=1),
                ConversationMessage.id,
            ),
            serialize=assistant_message,
        ),
        _Section(
            name="expense_reports",
            query=select(
                ExpenseReport.id,
                ExpenseReport.report_number,
                ExpenseReport.title,
                ExpenseReport.status,
                ExpenseReport.total_amount,
                ExpenseReport.currency,
                ExpenseReport.submitted_at,
                ExpenseReport.approved_at,
                ExpenseReport.created_at,
            )
            .where(*report_filter)
            .order_by(ExpenseReport.created_at.desc(), ExpenseReport.id),
            serialize=lambda r: {
                "id": str(r.id),
                "report_number": r.report_number,
                "title": r.title,
                "status": str(r.status),
                "total_amount": _jsonable(r.total_amount),
                "currency": r.currency,
                "submitted_at": _jsonable(r.submitted_at),
                "approved_at": _jsonable(r.approved_at),
                "created_at": _jsonable(r.created_at),
            },
        ),
        # Every line on every one of the subject's reports — joined, not
        # restricted to the reports the inline response happened to return, so
        # the section and its total are the same set. And every line they
        # created that sits on no report yet, which is theirs until it does
        # (`_loose_line_of`, which leaves out one made from a card
        # transaction). One they added to a colleague's report is the
        # colleague's claim.
        _Section(
            name="expenses",
            query=select(
                Expense.id,
                Expense.report_id,
                Expense.expense_date,
                Expense.merchant,
                Expense.category,
                Expense.description,
                Expense.amount,
                Expense.currency,
                Expense.status,
            )
            .outerjoin(ExpenseReport, Expense.report_id == ExpenseReport.id)
            .where(
                or_(
                    and_(*report_filter),
                    _loose_line_of(subject_id, organization_id),
                )
            )
            .order_by(Expense.expense_date, Expense.id),
            serialize=lambda e: {
                "id": str(e.id),
                "report_id": str(e.report_id) if e.report_id else None,
                "expense_date": _jsonable(e.expense_date),
                "merchant": e.merchant,
                "category": e.category,
                "description": e.description,
                "amount": _jsonable(e.amount),
                "currency": e.currency,
                "status": str(e.status),
            },
        ),
        _privacy_requests_section(SUBJECT_USER, subject_id, organization_id),
    ]


#: What a workspace's export of a person says about the account-level facts it
#: leaves out. The same sentence for every subject, so it carries no signal.
ACCOUNT_LEVEL_DATA_NOTE = (
    "This export is this workspace's record of the person. Facts that belong to the "
    "person's sign-in account rather than to this workspace are not part of it: how "
    "they sign in (passkeys, two-factor state, identity-provider link), their email "
    "language, their active sessions, and the platform's own record of the Terms and "
    "Privacy Policy versions they accepted. The person downloads those themselves, "
    "signed in with their own password, from their profile (Download my data)."
)


def _push_devices(device_tokens: dict | None) -> list[dict]:
    """One entry per registered platform; the token itself is withheld."""
    return [
        {
            "platform": platform,
            "registered_at": (entry or {}).get("updated_at") if isinstance(entry, dict) else None,
            "_note": "push token withheld (device handle)",
        }
        for platform, entry in sorted((device_tokens or {}).items())
    ]


def _membership_record(m: Membership) -> dict:
    """What a workspace recorded ABOUT a membership besides its dates: how
    its admin role was granted and confirmed, whether its money roles are
    held, and whether the workspace's identity provider deactivated it. The
    `*_by_id` values are colleagues' ids in that same workspace."""
    return {
        "admin_granted_via": m.admin_granted_via,
        "admin_granted_by_id": _jsonable(m.admin_granted_by_id),
        "client_confirmed_at": _jsonable(m.client_confirmed_at),
        "client_confirmed_by_id": _jsonable(m.client_confirmed_by_id),
        "roles_held_at": _jsonable(m.roles_held_at),
        "roles_released_at": _jsonable(m.roles_released_at),
        "idp_deactivated_at": _jsonable(m.idp_deactivated_at),
    }


def _acceptance_entry(a: LegalAcceptance) -> dict:
    return {
        "document": a.document,
        "version": a.version,
        "accepted_at": _jsonable(a.accepted_at),
        "source": a.source,
    }


def _passkey_entry(c: WebAuthnCredential) -> dict:
    """Passkey METADATA. `credential_id` and `public_key` are withheld: they
    are the authenticator's handle and verification key, they identify the
    subject's physical device, and neither is information the subject cannot
    already see in the security UI. What is returned is what makes the entry
    recognisable: its label, the host it is bound to, when it was registered
    and last used."""
    return {
        "id": str(c.id),
        "name": c.name,
        "rp_id": c.rp_id,
        "transports": c.transports,
        "sign_count": c.sign_count,
        "last_used_at": _jsonable(c.last_used_at),
        "created_at": _jsonable(c.created_at),
        "_note": "credential_id / public_key withheld (authenticator material)",
    }


def _dispute_entry(d: OwnershipDispute, docs: list[OwnershipDisputeDocument]) -> dict:
    return {
        "id": str(d.id),
        "statement": d.statement,
        "status": d.status,
        "filed_at": _jsonable(d.filed_at),
        "respond_by": _jsonable(d.respond_by),
        "decided_at": _jsonable(d.decided_at),
        "decision_note": d.decision_note,
        "documents": [
            {
                "filename": doc.filename,
                "content_type": doc.content_type,
                "size_bytes": doc.size_bytes,
                "uploaded_at": _jsonable(doc.uploaded_at),
            }
            for doc in docs
        ],
    }


async def _ownership_claims(
    control_db: AsyncSession,
    *,
    subject_id: uuid.UUID,
    membership_ids: list[uuid.UUID],
    organization_id: uuid.UUID | None = None,
) -> list[tuple[uuid.UUID, dict]]:
    """The claims on a workspace's ownership the person took part in, as
    ``(organization_id, entry)``, oldest first: as the claimant, as an admin
    who co-signed, or as the owner it was made against. A claim names that
    owner by membership id only, so one made against an owner whose membership
    is gone is found only if they ended it themselves, by cancelling it or
    transferring the workspace (``resolved_by_id``); any other cannot be
    matched to them.
    ``None`` for ``organization_id`` reads every workspace, for the person's
    own export only.

    Left out: who else took part, which is about them (Art. 15(4)), and the
    DNS value that proves a claim, which is a credential while one is open.
    """
    signed_at = (
        select(OwnerClaimCosignature.signed_at)
        .where(
            OwnerClaimCosignature.claim_id == OwnerClaim.id,
            OwnerClaimCosignature.user_id == subject_id,
        )
        .scalar_subquery()
    )
    stmt = (
        select(OwnerClaim, signed_at)
        .where(
            or_(
                OwnerClaim.claimant_user_id == subject_id,
                OwnerClaim.owner_membership_id.in_(membership_ids),
                and_(
                    OwnerClaim.resolution_reason.in_((REASON_OWNER_CANCELLED, REASON_TRANSFERRED)),
                    OwnerClaim.resolved_by_id == subject_id,
                ),
                signed_at.is_not(None),
            )
        )
        .order_by(OwnerClaim.started_at, OwnerClaim.id)
    )
    if organization_id is not None:
        stmt = stmt.where(OwnerClaim.organization_id == organization_id)
    out = []
    for claim, co_signed_at in (await control_db.execute(stmt)).all():
        if claim.claimant_user_id == subject_id:
            role = "claimant"
        elif co_signed_at is not None:
            role = "co_signer"
        else:
            role = "owner"
        entry = {
            "id": str(claim.id),
            "role": role,
            "started_at": _jsonable(claim.started_at),
            "completes_at": _jsonable(claim.completes_at),
            "co_signed_at": _jsonable(co_signed_at),
            "backing": claim.backing,
            "backed_at": _jsonable(claim.backed_at),
            "backing_domain": claim.backing_domain,
            "resolved_at": _jsonable(claim.resolved_at),
            "outcome": claim.outcome,
            "resolution_reason": claim.resolution_reason,
        }
        out.append((claim.organization_id, entry))
    return out


def _assistant_usage_entry(u: AssistantUserUsage) -> dict:
    return {
        "period": u.period,
        "input_tokens": u.input_tokens,
        "output_tokens": u.output_tokens,
        "turns": u.request_count,
    }


async def _plan_user(
    *,
    subject_id: uuid.UUID,
    organization_id: uuid.UUID,
    control_db: AsyncSession,
    tenant_db: AsyncSession,
) -> _BundlePlan:
    """PII + roles for a control-plane User, plus the CONTENT of their activity."""
    # The subject AS A MEMBER of this workspace (#614 Phase 2), current or
    # removed, bound to that membership: the roles exported are this
    # workspace's grants, never another workspace's.
    user = await load_member(control_db, subject_id, organization_id, active_only=False)
    # An erased account is exported as a former member whether or not its row
    # and membership are still there (decisions §756). What is left
    # on a tombstoned row is not the person's data, and reading it would make
    # this bundle differ from the one for an erased person whose account
    # other workspaces use, who has no membership here at all.
    erased = user is not None and is_erased_member(user)
    if erased:
        user = None
    # No membership: a FORMER member, resolved on this tenant's own evidence
    # (`resolve_subject_id`). The workspace no longer holds who they are (no
    # name, no address, no roles, no settings: those went with the
    # membership), so the bundle is what it still holds, keyed by their id.
    # The account row is not read.
    membership = user.membership if user is not None else None
    if (
        not erased
        and user is None
        and not await _tenant_holds_records_of(tenant_db, subject_id, organization_id)
    ):
        raise SubjectNotFound("user not found in this organization")

    # The acceptances recorded IN THIS WORKSPACE'S context (the row carries
    # the workspace the person was acting in when they accepted). The
    # platform's whole record with the person, acceptances given elsewhere
    # included, is in the person's own export (decisions §730).
    acceptances = (
        (
            await control_db.execute(
                select(LegalAcceptance)
                .where(
                    LegalAcceptance.user_id == subject_id,
                    LegalAcceptance.organization_id == organization_id,
                )
                .order_by(LegalAcceptance.accepted_at, LegalAcceptance.document)
            )
        )
        .scalars()
        .all()
    )

    # This workspace's own invitations of the person: the address and the
    # name the inviter typed, and when each was sent, accepted or withdrawn.
    # Never another workspace's.
    invitations = (
        (
            await control_db.execute(
                select(MembershipInvitation)
                .where(
                    MembershipInvitation.organization_id == organization_id,
                    or_(
                        MembershipInvitation.accepted_user_id == subject_id,
                        MembershipInvitation.invited_user_id == subject_id,
                        *(
                            [email_matches(MembershipInvitation.email, user.email)]
                            if user is not None
                            else []
                        ),
                    ),
                )
                .order_by(MembershipInvitation.created_at, MembershipInvitation.id)
            )
        )
        .scalars()
        .all()
    )

    # The per-user assistant token meter (control plane, decisions §629): token
    # counts per month linked to this user, so their personal data. Scoped to
    # the org as well, as every other read here is.
    assistant_usage = (
        (
            await control_db.execute(
                select(AssistantUserUsage)
                .where(
                    AssistantUserUsage.user_id == subject_id,
                    AssistantUserUsage.organization_id == organization_id,
                )
                .order_by(AssistantUserUsage.period)
            )
        )
        .scalars()
        .all()
    )

    # Ownership disputes the subject put to platform support in this
    # workspace (control plane, decisions §709): their own statement, how it
    # ended and support's reason, and the names of the documents they sent
    # (the files themselves stay in storage, under the workspace's prefix).
    disputes = (
        (
            await control_db.execute(
                select(OwnershipDispute)
                .where(
                    OwnershipDispute.requester_user_id == subject_id,
                    OwnershipDispute.organization_id == organization_id,
                )
                .order_by(OwnershipDispute.filed_at)
            )
        )
        .scalars()
        .all()
    )
    dispute_docs: dict[uuid.UUID, list[OwnershipDisputeDocument]] = {}
    if disputes:
        for d in (
            (
                await control_db.execute(
                    select(OwnershipDisputeDocument)
                    .where(OwnershipDisputeDocument.dispute_id.in_([x.id for x in disputes]))
                    .order_by(OwnershipDisputeDocument.uploaded_at)
                )
            )
            .scalars()
            .all()
        ):
            dispute_docs.setdefault(d.dispute_id, []).append(d)

    claims = await _ownership_claims(
        control_db,
        subject_id=subject_id,
        membership_ids=[membership.id] if membership is not None else [],
        organization_id=organization_id,
    )

    contact = stored_contact(
        await control_db.scalar(
            select(Organization.settings).where(Organization.id == organization_id)
        )
    )

    documents = await collect_subject_documents(
        subject_type=SUBJECT_USER,
        subject_id=subject_id,
        organization_id=organization_id,
        tenant_db=tenant_db,
    )

    head = {
        # The workspace's view of the person and nothing more (decisions
        # §730): who they are to it, and whether they are active in it.
        # Account-level facts that belong to the person across workspaces
        # are deliberately absent, for EVERY subject, so the shape of an
        # export never says whether the account is used elsewhere; see
        # `account_level_data` below.
        "profile": (
            {
                "id": str(user.id),
                "email": user.email,
                "full_name": user.full_name,
                # Active in this workspace: membership in force, account not off.
                "is_active": user.is_active and membership.is_active,
                "notification_prefs": membership.notification_prefs,
                "organization_id": str(user.workspace_id),
            }
            if user is not None
            else {
                "id": str(subject_id),
                "is_active": False,
                "former_member": True,
                "organization_id": str(organization_id),
            }
        ),
        # The membership itself: when the workspace added the person, when
        # they joined, whether and when it ended, who added them, and this
        # membership's own out-of-office. `invited_by_id` and `delegate_to_id`
        # are colleagues' ids in this same workspace. A former member has
        # none; the invitations this workspace sent them are still listed.
        "membership": {
            **(
                {
                    "added_at": _jsonable(membership.created_at),
                    "joined_at": _jsonable(membership.accepted_at),
                    "is_active": membership.is_active,
                    "ended_at": _jsonable(membership.ended_at),
                    "invited_by_id": _jsonable(membership.invited_by_id),
                    "invite_expires_at": _jsonable(membership.invite_expires_at),
                    **_membership_record(membership),
                    "out_of_office": {
                        "delegate_to_id": _jsonable(membership.delegate_to_id),
                        "delegate_until": _jsonable(membership.delegate_until),
                    },
                }
                if membership is not None
                else {"is_active": False}
            ),
            "invitations": [
                {
                    "email": i.email,
                    "full_name": i.full_name,
                    "via": i.via,
                    "sent_at": _jsonable(i.created_at),
                    "expires_at": _jsonable(i.expires_at),
                    "accepted_at": _jsonable(i.accepted_at),
                    "withdrawn_at": _jsonable(i.revoked_at),
                }
                for i in invitations
            ],
        },
        # Their address is also the workspace's privacy contact, which receives
        # sub-processor notices (decisions §950).
        "is_privacy_contact": user is not None and normalize_email(user.email) == contact,
        # Said in every export, whatever the account: what this bundle leaves
        # to the person's own export, and where that is.
        "account_level_data": ACCOUNT_LEVEL_DATA_NOTE,
        # Mobile push registrations, one per platform. The token itself is
        # withheld for the same reason a passkey's credential id is: it is a
        # handle to the subject's device, and what makes the entry recognisable
        # is the platform and when it was registered.
        "push_devices": _push_devices(membership.device_tokens if membership else None),
        "roles": [r.name for r in user.granted_roles] if user is not None else [],
        # Which versions of our Terms of Service and Privacy Policy the subject
        # accepted while acting in this workspace, when, and through which
        # control (decisions §495).
        "legal_acceptances": [_acceptance_entry(a) for a in acceptances],
        "ownership_disputes": [_dispute_entry(d, dispute_docs.get(d.id, [])) for d in disputes],
        "ownership_claims": [entry for _org_id, entry in claims],
        # AI assistant tokens debited for the subject's turns, per month.
        "assistant_usage": [_assistant_usage_entry(u) for u in assistant_usage],
    }

    def tail(totals: dict[str, int]) -> dict:
        # The counts predate the content and are kept, from the sections' true
        # totals: they are cheap, and something out there reads them.
        return {
            "activity": {
                "audit_actions_authored": totals["audit_events"],
                "in_app_notifications": totals["notifications"],
            }
        }

    return _BundlePlan(
        head=head,
        documents=documents,
        sections=_user_sections(
            subject_id,
            organization_id,
            held_roles={r.name for r in user.roles} if user is not None else set(),
        ),
        tail=tail,
    )


# ---------------------------------------------------------------------------
# The person's own export — the ACCOUNT, across workspaces
# ---------------------------------------------------------------------------

#: The sections of the person's own export that are collections, in order.
ACCOUNT_EXPORT_SECTIONS: tuple[str, ...] = (
    "passkeys",
    "legal_acceptances",
    "sessions",
    "workspaces",
    "pending_invitations",
    "assistant_usage",
    "ownership_disputes",
    "ownership_claims",
)

#: Said at the top of every account export: what it is and what it is not.
ACCOUNT_EXPORT_NOTICE = (
    "This file is what the platform holds about your sign-in account itself: your "
    "profile, how you sign in (never the secrets), the Terms and Privacy Policy "
    "versions you accepted, your active sessions, the workspaces you belong to with "
    "your roles and settings in each, and invitations waiting for you. It does not "
    "contain the business records of any workspace (invoices, approvals, expenses, "
    "notifications, assistant conversations, activity history, privacy requests about "
    "you). Each workspace is "
    "the controller of its own records: to receive a copy of what a workspace holds "
    "about you, ask that workspace's administrator for a data export."
)


async def build_account_export(
    *,
    user: User,
    control_db: AsyncSession,
    sessions: list[dict],
    now: datetime,
) -> dict[str, Any]:
    """The account-level facts the PLATFORM holds about ``user``, as the
    ``data`` of the person's own export (decisions §731).

    Control plane only. No tenant database is opened: a workspace's business
    records are that workspace's, as controller, and one workspace's session
    never reads another's tenant (#614 hard design rule 1). No secret is
    read: not the password hash, not the TOTP seed, not a passkey's
    credential id or public key, not a push token, not an invitation's token
    hash. ``sessions`` is the account's live sessions as the caller read them
    from the session store (it is Redis, not this database).

    Every collection here is small and naturally bounded (one row per
    workspace, per passkey, per accepted version, per month of assistant
    use), so nothing is capped.
    """
    user_id = user.id
    passkeys = (
        (
            await control_db.execute(
                select(WebAuthnCredential)
                .where(WebAuthnCredential.user_id == user_id)
                .order_by(WebAuthnCredential.created_at, WebAuthnCredential.id)
            )
        )
        .scalars()
        .all()
    )
    # Where each was registered and last used, by workspace (decisions §951).
    # Only ever in this bundle, which the account's own proof opens.
    passkey_workspaces: dict[uuid.UUID, list[dict]] = {}
    for use, slug in (
        await control_db.execute(
            select(WebAuthnCredentialWorkspace, Organization.slug)
            .join(Membership, Membership.id == WebAuthnCredentialWorkspace.membership_id)
            .join(Organization, Organization.id == Membership.organization_id)
            .where(Membership.user_id == user_id)
            .order_by(Organization.slug)
        )
    ).all():
        passkey_workspaces.setdefault(use.credential_id, []).append(
            {
                "workspace": slug,
                "registered_here": use.registered_here,
                "last_used_at": _jsonable(use.last_used_at),
            }
        )
    acceptances = (
        (
            await control_db.execute(
                select(LegalAcceptance)
                .where(LegalAcceptance.user_id == user_id)
                .order_by(LegalAcceptance.accepted_at, LegalAcceptance.document)
            )
        )
        .scalars()
        .all()
    )
    # Every membership, in force or ended, with the workspace it is in. Read
    # as rows, never bound to the account: this lists what the person holds,
    # it does not act through any of them (`memberships.bind_membership`).
    memberships = (
        await control_db.execute(
            select(Membership, Organization)
            .join(Organization, Organization.id == Membership.organization_id)
            .where(Membership.user_id == user_id)
            .options(selectinload(Membership.roles))
            .order_by(Membership.created_at, Membership.id)
        )
    ).all()
    invitations = (
        await control_db.execute(
            select(MembershipInvitation, Organization.name)
            .join(Organization, Organization.id == MembershipInvitation.organization_id)
            .where(
                or_(
                    MembershipInvitation.invited_user_id == user_id,
                    email_matches(MembershipInvitation.email, user.email),
                ),
                MembershipInvitation.accepted_at.is_(None),
                MembershipInvitation.revoked_at.is_(None),
                MembershipInvitation.is_active.is_(True),
                MembershipInvitation.expires_at > now,
            )
            .order_by(MembershipInvitation.created_at, MembershipInvitation.id)
        )
    ).all()
    assistant_usage = (
        (
            await control_db.execute(
                select(AssistantUserUsage)
                .where(AssistantUserUsage.user_id == user_id)
                .order_by(AssistantUserUsage.period, AssistantUserUsage.organization_id)
            )
        )
        .scalars()
        .all()
    )
    email_change_pending = (
        await control_db.execute(
            select(EmailChangeRequest.new_email).where(
                EmailChangeRequest.user_id == user_id, EmailChangeRequest.expires_at > now
            )
        )
    ).scalar_one_or_none()
    disputes = (
        (
            await control_db.execute(
                select(OwnershipDispute)
                .where(OwnershipDispute.requester_user_id == user_id)
                .order_by(OwnershipDispute.filed_at)
            )
        )
        .scalars()
        .all()
    )
    dispute_docs: dict[uuid.UUID, list[OwnershipDisputeDocument]] = {}
    if disputes:
        for doc in (
            (
                await control_db.execute(
                    select(OwnershipDisputeDocument)
                    .where(OwnershipDisputeDocument.dispute_id.in_([d.id for d in disputes]))
                    .order_by(OwnershipDisputeDocument.uploaded_at)
                )
            )
            .scalars()
            .all()
        ):
            dispute_docs.setdefault(doc.dispute_id, []).append(doc)
    claims = await _ownership_claims(
        control_db, subject_id=user_id, membership_ids=[m.id for m, _org in memberships]
    )
    # The workspace each entry below is in, by name. Leaving one deletes the
    # membership, so these are looked up by the rows themselves: a workspace
    # the person has left is still named to them.
    org_slugs = {org.id: org.slug for _m, org in memberships}
    named = {org_id for org_id, _entry in claims}
    named |= {r.organization_id for rows in (acceptances, assistant_usage, disputes) for r in rows}
    if left := named - org_slugs.keys():
        rows = await control_db.execute(
            select(Organization.id, Organization.slug).where(Organization.id.in_(left))
        )
        org_slugs.update({org_id: slug for org_id, slug in rows.all()})

    return {
        "account": {
            "id": str(user.id),
            "email": user.email,
            "email_changed_at": _jsonable(user.email_changed_at),
            # The address they asked to change to and have not confirmed.
            "email_change_pending": email_change_pending,
            "full_name": user.full_name,
            "locale": user.locale,
            "is_active": user.is_active,
            "created_at": _jsonable(user.created_at),
            # How the account signs in. Facts only, never the material: no
            # password hash and no authenticator seed leaves the database.
            "has_password": user.hashed_password is not None,
            "must_change_password": user.must_change_password,
            "mfa_enabled": user.mfa_enabled,
            "mfa_enrolled_at": _jsonable(user.mfa_enrolled_at),
            "sso_provider": user.sso_provider,
            "sso_provider_id": user.sso_provider_id,
        },
        "passkeys": [
            {**_passkey_entry(c), "workspaces": passkey_workspaces.get(c.id, [])} for c in passkeys
        ],
        "legal_acceptances": [
            {**_acceptance_entry(a), "workspace": org_slugs.get(a.organization_id)}
            for a in acceptances
        ],
        "sessions": sessions,
        "workspaces": [
            {
                "name": org.name,
                "slug": org.slug,
                "is_active": m.is_active,
                "is_owner": org.owner_membership_id == m.id,
                "added_at": _jsonable(m.created_at),
                "joined_at": _jsonable(m.accepted_at),
                "ended_at": _jsonable(m.ended_at),
                "invited_by_id": _jsonable(m.invited_by_id),
                **_membership_record(m),
                # Every role GRANTED there, held or not: a record of the
                # grant, never a statement of what the person may do.
                "roles": sorted(r.name for r in m.roles),
                "notification_prefs": m.notification_prefs,
                "push_devices": _push_devices(m.device_tokens),
                "out_of_office": {
                    "delegate_to_id": _jsonable(m.delegate_to_id),
                    "delegate_until": _jsonable(m.delegate_until),
                },
            }
            for m, org in memberships
        ],
        "pending_invitations": [
            {
                "workspace": org_name,
                "invited_as": i.full_name,
                "sent_at": _jsonable(i.created_at),
                "expires_at": _jsonable(i.expires_at),
            }
            for i, org_name in invitations
        ],
        "assistant_usage": [
            {**_assistant_usage_entry(u), "workspace": org_slugs.get(u.organization_id)}
            for u in assistant_usage
        ],
        "ownership_disputes": [
            {
                **_dispute_entry(d, dispute_docs.get(d.id, [])),
                "workspace": org_slugs.get(d.organization_id),
            }
            for d in disputes
        ],
        "ownership_claims": [
            {**entry, "workspace": org_slugs.get(org_id)} for org_id, entry in claims
        ],
    }


async def stream_account_export(
    *, envelope: dict, data: dict[str, Any], summary: dict | None = None
) -> AsyncIterator[str]:
    """The person's own export as JSON text, one section per chunk, for the
    caller to spool (``utils/spooled_export``) like the complete DSAR bundle.

    ``envelope`` opens the document (what it is, whose, when); ``data`` is
    :func:`build_account_export`'s. The closing braces come last, so a run
    that dies part-way never parses as a complete export. ``summary``
    receives the PII-free per-section counts for the caller's audit row.
    """
    yield _dumps({**envelope, "notice": ACCOUNT_EXPORT_NOTICE})[:-1] + ',"data":{'
    first = True
    for name, value in data.items():
        yield ("" if first else ",") + _dumps(name) + ":" + _dumps(value)
        first = False
    record_counts = {name: len(data[name]) for name in ACCOUNT_EXPORT_SECTIONS if name in data}
    if summary is not None:
        summary["record_counts"] = record_counts
    yield '},"record_counts":' + _dumps(record_counts) + "}"


# The marker that stands where an internal fraud-control note was withheld
# (decisions §794). The note's EXISTENCE is disclosed, so the controller reading
# the bundle knows something was held back and can review it in the app and
# release it case by case; its text is not.
# Read by the supplier, so it names the basis in plain words and no internal
# path; backend/docs/privacy.md § Internal fraud-control notes is the reasoning.
FRAUD_CONTROL_NOTE_WITHHELD = (
    "Withheld: an internal note kept to prevent payment fraud "
    "(GDPR Art. 23(1)(d)). Ask the business that pays you if you want it reviewed."
)


def _withheld_note(note: str | None) -> str | None:
    """``None`` when there is no note, the withheld marker when there is one."""
    return FRAUD_CONTROL_NOTE_WITHHELD if note else None


def _change_request_entry(r: VendorChangeRequest, *, include_banking: bool) -> dict:
    """One staged bank / tax-ID change. ``proposed_value`` is the subject's own
    banking PII, so it is masked exactly as the vendor record's
    ``bank_details`` is unless the gated unmasked disclosure was asked for.
    The reviewer's id is not included (it names an employee, Art. 15(4)). The
    message written to the supplier is; the reviewer's internal ``review_note``
    is not: it records why a payee bank change looked right or wrong, and
    handing that to whoever staged the change would tell a fraudster which
    check they failed (decisions §671, §794). Only that a note exists is said."""
    proposed = dict(r.proposed_value or {})
    if not include_banking and isinstance(proposed.get("bank_details"), dict):
        proposed["bank_details"] = mask_bank_details(proposed["bank_details"])
    return {
        "id": str(r.id),
        "change_type": r.change_type,
        "status": r.status,
        "proposed_value": proposed,
        "review_note": _withheld_note(r.review_note),
        "supplier_message": r.supplier_message,
        "reviewed_at": _jsonable(r.reviewed_at),
        "created_at": _jsonable(r.created_at),
    }


async def _change_requests(tenant_db: AsyncSession, *where, include_banking: bool) -> list[dict]:
    rows = (
        (
            await tenant_db.execute(
                select(VendorChangeRequest)
                .where(*where)
                .order_by(VendorChangeRequest.created_at, VendorChangeRequest.id)
            )
        )
        .scalars()
        .all()
    )
    return [_change_request_entry(r, include_banking=include_banking) for r in rows]


def _own_change_request_clause(vendor_id: uuid.UUID) -> ColumnElement[bool]:
    """SQL for the change requests a vendor's export holds (decisions §917).

    A merge moves a duplicate's requests onto the canonical vendor, so the vendor
    a request is on does not say whose data it is. It belongs to the vendor it
    was raised for, wherever it is now, and to the vendor it was applied to,
    whose account it became. On the vendor alone it counts only when no other
    vendor's export can hold it: its origin was never recorded (staged before
    migration 0191), or the vendor it was raised for has been deleted."""
    raised_for = aliased(Vendor)
    origin_exists = (
        select(raised_for.id)
        .where(raised_for.id == VendorChangeRequest.raised_for_vendor_id)
        .correlate(VendorChangeRequest)
        .exists()
    )
    return or_(
        VendorChangeRequest.raised_for_vendor_id == vendor_id,
        VendorChangeRequest.applied_to_vendor_id == vendor_id,
        and_(VendorChangeRequest.vendor_id == vendor_id, ~origin_exists),
    )


async def _merged_vendor_change_requests(
    tenant_db: AsyncSession, *, vendor_id: uuid.UUID, organization_id: uuid.UUID
) -> dict[str, int]:
    """How many requests now on this vendor its export leaves to the merged
    vendor they were raised for, by that vendor's id. Said in the bundle, so
    whoever answers the request knows which other export holds them."""
    rows = await tenant_db.execute(
        select(VendorChangeRequest.raised_for_vendor_id, func.count())
        .where(
            VendorChangeRequest.vendor_id == vendor_id,
            VendorChangeRequest.organization_id == organization_id,
            # Not `~`: the clause is NULL where an id was never recorded.
            _own_change_request_clause(vendor_id).is_not(True),
        )
        .group_by(VendorChangeRequest.raised_for_vendor_id)
        .order_by(VendorChangeRequest.raised_for_vendor_id)
    )
    return {str(raised_for): n for raised_for, n in rows}


async def _merged_vendor_sanctions_checks(
    tenant_db: AsyncSession, *, vendor_id: uuid.UUID, organization_id: uuid.UUID
) -> dict[str, int]:
    """How many sanctions checks now on this vendor its export leaves to the
    merged vendor they screened, by that vendor's id (decisions §946)."""
    rows = await tenant_db.execute(
        select(SanctionsCheck.screened_vendor_id, func.count())
        .where(
            SanctionsCheck.vendor_id == vendor_id,
            SanctionsCheck.organization_id == organization_id,
            # Not `~`: the clause is NULL where an id was never recorded.
            own_screen_clause(vendor_id).is_not(True),
        )
        .group_by(SanctionsCheck.screened_vendor_id)
        .order_by(SanctionsCheck.screened_vendor_id)
    )
    return {str(screened): n for screened, n in rows}


# ---------------------------------------------------------------------------
# vendor_user — a supplier-portal login
# ---------------------------------------------------------------------------


def _chat_message_entry(msg: Any) -> dict:
    """One chat message. Attachment BYTES stay in storage — the manifest is
    where the objects are enumerated. ``msg`` is a column row (or an entity):
    both answer to the same attribute names."""
    return {
        "id": str(msg.id),
        "thread_id": str(msg.thread_id),
        "author_role": str(msg.author_role),
        "author_name": msg.author_name,
        "body": msg.body,
        "attachment_count": len(msg.attachments or []),
        "created_at": _jsonable(msg.created_at),
    }


_CHAT_COLUMNS = (
    SupplierChatMessage.id,
    SupplierChatMessage.thread_id,
    SupplierChatMessage.author_role,
    SupplierChatMessage.author_name,
    SupplierChatMessage.body,
    SupplierChatMessage.attachments,
    SupplierChatMessage.created_at,
)


async def _plan_vendor_user(
    *,
    subject_id: uuid.UUID,
    organization_id: uuid.UUID,
    tenant_db: AsyncSession,
) -> _BundlePlan:
    """PII for a tenant VendorUser, the parent vendor link, and what they wrote."""
    vu = (
        await tenant_db.execute(select(VendorUser).where(VendorUser.id == subject_id))
    ).scalar_one_or_none()
    if vu is None:
        raise SubjectNotFound("vendor_user not found")

    acknowledgements = (
        (
            await tenant_db.execute(
                select(VendorUserLegalAcceptance)
                .where(VendorUserLegalAcceptance.vendor_user_id == subject_id)
                .order_by(VendorUserLegalAcceptance.accepted_at, VendorUserLegalAcceptance.document)
            )
        )
        .scalars()
        .all()
    )

    # The bank / tax-ID changes this portal user staged. Always masked: the
    # unmasked disclosure is a vendor_contact export only.
    change_requests = await _change_requests(
        tenant_db,
        VendorChangeRequest.requested_by_vendor_user_id == subject_id,
        VendorChangeRequest.organization_id == organization_id,
        include_banking=False,
    )

    documents = await collect_subject_documents(
        subject_type=SUBJECT_VENDOR_USER,
        subject_id=subject_id,
        organization_id=organization_id,
        tenant_db=tenant_db,
    )

    head = {
        "profile": {
            "id": str(vu.id),
            "vendor_id": str(vu.vendor_id),
            "email": vu.email,
            "full_name": vu.full_name,
            "is_active": vu.is_active,
            "last_login_at": _jsonable(vu.last_login_at),
            "mfa_enabled": vu.mfa_enabled,
            "mfa_enrolled_at": _jsonable(vu.mfa_enrolled_at),
            "notification_prefs": vu.notification_prefs,
            "locale": vu.locale,
            "created_at": _jsonable(vu.created_at),
        },
        # Which version of our Privacy Policy the supplier acknowledged, when,
        # and through which control (decisions §499) — the same section name
        # as the employee's Terms / Privacy acceptances, so it is counted.
        "legal_acceptances": [
            {
                "document": a.document,
                "version": a.version,
                "accepted_at": _jsonable(a.accepted_at),
                "source": a.source,
            }
            for a in acknowledgements
        ],
        "vendor_change_requests": change_requests,
    }
    sections = [
        # What the supplier did on the trail: their sign-ins, factor changes,
        # the Privacy Policy acknowledgement (`portal.legal.accepted`) and
        # whatever else they authored. The employee plan's shape (action,
        # target, when — no `details`, which may describe someone else), plus
        # the one detail that is the subject's own: the client IP the portal
        # recorded for the request they made. Rows with no actor (a failed
        # sign-in against their address) are not theirs to receive: whoever
        # made that attempt is not established, and its IP is that person's.
        _Section(
            name="audit_events",
            query=select(
                AuditLog.id,
                AuditLog.action,
                AuditLog.entity_type,
                AuditLog.entity_id,
                AuditLog.details["ip"].astext.label("ip"),
                AuditLog.created_at,
            )
            .where(AuditLog.actor_id == subject_id, AuditLog.organization_id == organization_id)
            .order_by(AuditLog.created_at.desc(), AuditLog.id),
            serialize=lambda r: {
                "id": str(r.id),
                "action": r.action,
                "entity_type": r.entity_type,
                "entity_id": str(r.entity_id) if r.entity_id else None,
                "ip": r.ip,
                "created_at": _jsonable(r.created_at),
            },
        ),
        _Section(
            name="chat_messages",
            query=select(*_CHAT_COLUMNS)
            .where(SupplierChatMessage.author_user_id == subject_id)
            .order_by(SupplierChatMessage.created_at, SupplierChatMessage.id),
            serialize=_chat_message_entry,
        ),
        _privacy_requests_section(SUBJECT_VENDOR_USER, subject_id, organization_id),
    ]
    return _BundlePlan(head=head, documents=documents, sections=sections)


# ---------------------------------------------------------------------------
# vendor_contact — a Vendor's contact details and the records tied to it
# ---------------------------------------------------------------------------


def _vendor_contact_sections(subject_id: uuid.UUID, organization_id: uuid.UUID) -> list[_Section]:
    """A vendor's invoices, payments, chat, contracts and cards.

    Payments and chat reach the vendor through its invoices by SUBQUERY, not
    through a list of the invoice ids already read — so they stay complete when
    the invoice section itself is capped.
    """
    invoice_filter = (
        Invoice.vendor_id == subject_id,
        Invoice.organization_id == organization_id,
    )
    vendor_invoice_ids = select(Invoice.id).where(*invoice_filter)
    return [
        _Section(
            name="related_invoices",
            query=select(
                Invoice.id,
                Invoice.invoice_number,
                Invoice.amount,
                Invoice.currency,
                Invoice.status,
                Invoice.created_at,
            )
            .where(*invoice_filter)
            .order_by(Invoice.created_at, Invoice.id),
            serialize=lambda r: {
                "id": str(r.id),
                "invoice_number": r.invoice_number,
                "amount": _jsonable(r.amount),
                "currency": r.currency,
                "status": str(r.status),
                "created_at": _jsonable(r.created_at),
            },
        ),
        _Section(
            name="related_payments",
            query=select(
                Payment.id,
                Payment.invoice_id,
                Payment.amount,
                Payment.method,
                Payment.status,
                Payment.created_at,
            )
            .where(Payment.invoice_id.in_(vendor_invoice_ids))
            .order_by(Payment.created_at, Payment.id),
            serialize=lambda r: {
                "id": str(r.id),
                "invoice_id": str(r.invoice_id),
                "amount": _jsonable(r.amount),
                "method": r.method,
                "status": r.status,
                "created_at": _jsonable(r.created_at),
            },
        ),
        _Section(
            name="contracts",
            query=select(
                Contract.id,
                Contract.contract_number,
                Contract.title,
                Contract.contract_type,
                Contract.status,
                Contract.currency,
                Contract.total_value,
                Contract.start_date,
                Contract.end_date,
                Contract.signed_date,
                Contract.created_at,
            )
            .where(Contract.vendor_id == subject_id, Contract.organization_id == organization_id)
            .order_by(Contract.created_at, Contract.id),
            serialize=lambda c: {
                "id": str(c.id),
                "contract_number": c.contract_number,
                "title": c.title,
                "contract_type": str(c.contract_type),
                "status": str(c.status),
                "currency": c.currency,
                "total_value": _jsonable(c.total_value),
                "start_date": _jsonable(c.start_date),
                "end_date": _jsonable(c.end_date),
                "signed_date": _jsonable(c.signed_date),
                "created_at": _jsonable(c.created_at),
            },
        ),
        # Virtual cards issued to this vendor. The row stores `last_four` only —
        # no PAN has ever been persisted (`docs/virtual-cards.md`), so there is
        # nothing here to mask that is not already masked at rest.
        _Section(
            name="virtual_cards",
            query=select(
                VirtualCard.id,
                VirtualCard.invoice_id,
                VirtualCard.card_provider,
                VirtualCard.last_four,
                VirtualCard.amount_limit,
                VirtualCard.amount_charged,
                VirtualCard.currency,
                VirtualCard.status,
                VirtualCard.expires_at,
                VirtualCard.created_at,
            )
            .where(
                VirtualCard.vendor_id == subject_id,
                VirtualCard.organization_id == organization_id,
            )
            .order_by(VirtualCard.created_at, VirtualCard.id),
            serialize=lambda c: {
                "id": str(c.id),
                # NULL once the card's invoice was deleted (decisions §810).
                "invoice_id": str(c.invoice_id) if c.invoice_id else None,
                "card_provider": c.card_provider,
                "last_four": c.last_four,
                "amount_limit": _jsonable(c.amount_limit),
                "amount_charged": _jsonable(c.amount_charged),
                "currency": c.currency,
                "status": c.status,
                "expires_at": _jsonable(c.expires_at),
                "created_at": _jsonable(c.created_at),
            },
        ),
        _Section(
            name="chat_messages",
            query=select(*_CHAT_COLUMNS)
            .join(SupplierChatThread, SupplierChatMessage.thread_id == SupplierChatThread.id)
            .where(SupplierChatThread.invoice_id.in_(vendor_invoice_ids))
            .order_by(SupplierChatMessage.created_at, SupplierChatMessage.id),
            serialize=_chat_message_entry,
        ),
        # Every sanctions screen of this vendor, wherever a merge moved it
        # (decisions §946): the verdict, its score, the
        # list it hit and the PII-free category taxonomy. The provider's own
        # payload is withheld — it describes the LISTED party a name was
        # matched against, a different person from the subject (Art. 15(4)) —
        # and erasure strips it (`privacy_erasure._redact_sanctions_payloads`).
        _Section(
            name="sanctions_checks",
            query=select(
                SanctionsCheck.id,
                SanctionsCheck.provider,
                SanctionsCheck.check_type,
                SanctionsCheck.result,
                SanctionsCheck.risk_score,
                SanctionsCheck.matched_list,
                SanctionsCheck.raw_response,
                SanctionsCheck.checked_at,
            )
            .where(
                own_screen_clause(subject_id),
                SanctionsCheck.organization_id == organization_id,
            )
            .order_by(SanctionsCheck.checked_at, SanctionsCheck.id),
            serialize=lambda c: {
                "id": str(c.id),
                "provider": c.provider,
                "check_type": c.check_type,
                "result": c.result,
                "risk_score": _jsonable(c.risk_score),
                "matched_list": c.matched_list,
                "categories": list(categories_from_raw_response(c.raw_response)),
                "checked_at": _jsonable(c.checked_at),
                "_note": "provider match payload withheld (describes the listed party)",
            },
        ),
        _privacy_requests_section(SUBJECT_VENDOR_CONTACT, subject_id, organization_id),
    ]


async def _plan_vendor_contact(
    *,
    subject_id: uuid.UUID,
    organization_id: uuid.UUID,
    tenant_db: AsyncSession,
    include_banking: bool,
) -> _BundlePlan:
    """Vendor contact PII + the related business records.

    ``include_banking`` returns ``bank_details``, ``beneficial_owner_data`` and
    the change requests' proposed bank details whole instead of masked. The
    caller (``api/privacy``) is responsible for the permission gate and the
    separate audit row; this function only honours the flag, so the decision
    lives at one place and cannot be reached by a service that skipped it.
    """
    vendor = (
        await tenant_db.execute(
            select(Vendor).where(Vendor.id == subject_id, Vendor.organization_id == organization_id)
        )
    ).scalar_one_or_none()
    if vendor is None:
        raise SubjectNotFound("vendor not found in this tenant")

    portal_users = (
        await tenant_db.execute(
            select(VendorUser.id, VendorUser.email, VendorUser.full_name).where(
                VendorUser.vendor_id == subject_id
            )
        )
    ).all()

    change_requests = await _change_requests(
        tenant_db,
        _own_change_request_clause(subject_id),
        VendorChangeRequest.organization_id == organization_id,
        include_banking=include_banking,
    )
    left_to_merged_vendors = await _merged_vendor_change_requests(
        tenant_db, vendor_id=subject_id, organization_id=organization_id
    )

    screens_left_to_merged_vendors = await _merged_vendor_sanctions_checks(
        tenant_db, vendor_id=subject_id, organization_id=organization_id
    )

    # A reviewer's recorded reason for clearing (or reinstating) a sanctions
    # hit is a decision about the subject, and theirs to see. The
    # adjudicator's and revoker's ids name employees and are left out.
    adjudications = (
        (
            await tenant_db.execute(
                select(SanctionsAdjudication)
                .where(
                    SanctionsAdjudication.vendor_id == subject_id,
                    SanctionsAdjudication.organization_id == organization_id,
                )
                .order_by(SanctionsAdjudication.adjudicated_at, SanctionsAdjudication.id)
            )
        )
        .scalars()
        .all()
    )

    documents = await collect_subject_documents(
        subject_type=SUBJECT_VENDOR_CONTACT,
        subject_id=subject_id,
        organization_id=organization_id,
        tenant_db=tenant_db,
    )

    head = {
        "vendor": {
            "id": str(vendor.id),
            "name": vendor.name,
            "code": vendor.code,
            "email": vendor.email,
            "phone": vendor.phone,
            "address": vendor.address,
            "tax_id": vendor.tax_id,
            # What an accounting-system sync replaced, kept so a deletion of
            # that system's data can restore it (decisions §1040).
            "replaced_by_accounting_sync": replaced_values(vendor, VENDOR_FIELDS),
            "bank_details": (
                vendor.bank_details if include_banking else mask_bank_details(vendor.bank_details)
            ),
            "beneficial_owner_data": (
                vendor.beneficial_owner_data
                if include_banking
                else mask_beneficial_owner_data(vendor.beneficial_owner_data)
            ),
            "banking_disclosure": "unmasked" if include_banking else "masked",
            "status": vendor.status,
            "created_at": _jsonable(vendor.created_at),
            # Verification, KYC and screening state — what the controller
            # concluded about the subject. Who verified (`verified_by`,
            # `kyc_verified_by`) names an employee and is left out.
            "verified_at": _jsonable(vendor.verified_at),
            "kyc_status": vendor.kyc_status,
            "kyc_verified_at": _jsonable(vendor.kyc_verified_at),
            "screening_status": vendor.screening_status,
            "last_screened_at": _jsonable(vendor.last_screened_at),
            "payments_blocked": vendor.payments_blocked,
            # AP's free-text reason for a manual block is the same kind of
            # internal fraud-control note as a change request's review note
            # (decisions §794); a sanctions block's reason only names the
            # list, which `sanctions_checks` already carries.
            "payments_blocked_reason": _withheld_note(vendor.payments_blocked_reason),
            "payments_blocked_at": _jsonable(vendor.payments_blocked_at),
            "risk_score": _jsonable(vendor.risk_score),
            "risk_level": vendor.risk_level,
            "risk_factors": vendor.risk_factors,
            "risk_scored_at": _jsonable(vendor.risk_scored_at),
        },
        "portal_users": [
            {"id": str(r.id), "email": r.email, "full_name": r.full_name} for r in portal_users
        ],
        "vendor_change_requests": change_requests,
        "merged_vendor_change_requests": left_to_merged_vendors,
        "merged_vendor_sanctions_checks": screens_left_to_merged_vendors,
        "sanctions_adjudications": [
            {
                "id": str(a.id),
                "sanctions_check_id": str(a.sanctions_check_id),
                "provider": a.provider,
                "result": a.result,
                "matched_list": a.matched_list,
                "reason": a.reason,
                "adjudicated_at": _jsonable(a.adjudicated_at),
                "revoked_at": _jsonable(a.revoked_at),
                "revoke_reason": a.revoke_reason,
            }
            for a in adjudications
        ],
    }
    n_portal = len(portal_users)
    n_documents = len(documents)

    def tail(totals: dict[str, int]) -> dict:
        # The legacy tallies, from the sections' TRUE totals — never the length
        # of a capped page.
        return {
            "counts": {
                "invoices": totals["related_invoices"],
                "payments": totals["related_payments"],
                "portal_users": n_portal,
                "chat_messages": totals["chat_messages"],
                "contracts": totals["contracts"],
                "virtual_cards": totals["virtual_cards"],
                "documents": n_documents,
            }
        }

    return _BundlePlan(
        head=head,
        documents=documents,
        sections=_vendor_contact_sections(subject_id, organization_id),
        tail=tail,
    )


# ---------------------------------------------------------------------------
# The two readers
# ---------------------------------------------------------------------------


async def _plan_bundle(
    *,
    subject_type: str,
    subject_id: uuid.UUID,
    organization_id: uuid.UUID,
    control_db: AsyncSession,
    tenant_db: AsyncSession,
    include_banking: bool,
) -> _BundlePlan:
    """Dispatch to the per-subject-type plan.

    ``include_banking`` only means anything for ``vendor_contact`` — it is the
    only subject type that has bank details. Asking for it anywhere else raises
    rather than silently doing nothing: an operator who requested an unmasked
    bundle and got a masked one with a 200 would have no way to tell.
    """
    if subject_type == SUBJECT_USER:
        if include_banking:
            raise BankingDisclosureNotPermitted(
                "include_banking applies to vendor_contact subjects only"
            )
        return await _plan_user(
            subject_id=subject_id,
            organization_id=organization_id,
            control_db=control_db,
            tenant_db=tenant_db,
        )
    if subject_type == SUBJECT_VENDOR_USER:
        if include_banking:
            raise BankingDisclosureNotPermitted(
                "include_banking applies to vendor_contact subjects only"
            )
        return await _plan_vendor_user(
            subject_id=subject_id,
            organization_id=organization_id,
            tenant_db=tenant_db,
        )
    if subject_type == SUBJECT_VENDOR_CONTACT:
        return await _plan_vendor_contact(
            subject_id=subject_id,
            organization_id=organization_id,
            tenant_db=tenant_db,
            include_banking=include_banking,
        )
    raise SubjectNotFound(f"Unknown subject_type: {subject_type}")


async def build_dsar_bundle(
    *,
    subject_type: str,
    subject_id: uuid.UUID,
    organization_id: uuid.UUID,
    control_db: AsyncSession,
    tenant_db: AsyncSession,
    include_banking: bool = False,
) -> dict:
    """The INLINE bundle: every high-volume section capped at
    :data:`MAX_EXPORT_ROWS`, each reporting its true total.

    :func:`truncated_sections` over the result says whether it is complete; when
    it is not, the complete set is :func:`stream_full_dsar_bundle`'s.
    """
    plan = await _plan_bundle(
        subject_type=subject_type,
        subject_id=subject_id,
        organization_id=organization_id,
        control_db=control_db,
        tenant_db=tenant_db,
        include_banking=include_banking,
    )
    bundle = dict(plan.head)
    totals: dict[str, int] = {}
    for section in plan.sections:
        capped = await _read_capped(tenant_db, section)
        bundle[section.name] = capped
        totals[section.name] = capped["total"]
    bundle["documents"] = _documents_view(plan.documents, cap=MAX_EXPORT_ROWS)
    bundle.update(plan.tail(totals))
    return bundle


async def stream_full_dsar_bundle(
    *,
    subject_type: str,
    subject_id: uuid.UUID,
    organization_id: uuid.UUID,
    control_db: AsyncSession,
    tenant_db: AsyncSession,
    envelope: dict,
    summary: dict | None = None,
) -> AsyncIterator[str]:
    """The COMPLETE bundle as JSON text, in bounded chunks. Nothing is capped.

    The document has the inline response's shape — ``envelope`` (request id,
    subject, ``generated_at``, …), ``complete: true``, ``data`` and
    ``record_counts`` — and every section carries ``total == returned`` and
    ``truncated: false``, so a consumer that reads one reads the other. Each
    high-volume section is read off a server-side cursor
    (``yield_per=STREAM_CHUNK_ROWS``) and rendered :data:`STREAM_CHUNK_ROWS`
    rows at a time, so neither the rows nor the rendered body are ever whole in
    memory; the caller spools the chunks (``utils/spooled_export``).

    Banking is ALWAYS masked here. The only sections carrying it — ``vendor``
    and ``vendor_change_requests`` — are small head records, never capped, so
    the inline response (where an unmasked disclosure answers to its own
    step-up and audit row) already holds them whole; this download adds
    nothing banking-bearing to unlock.

    A section's ``total`` is the number of rows actually streamed, emitted after
    them, so it is exact for the snapshot the cursor read. The closing braces
    come last: a run that dies part-way can never parse as a complete bundle.

    ``summary``, when given, receives the bundle's ``record_counts`` once the
    last chunk is produced — PII-free tallies the caller records in its audit
    row.
    """
    plan = await _plan_bundle(
        subject_type=subject_type,
        subject_id=subject_id,
        organization_id=organization_id,
        control_db=control_db,
        tenant_db=tenant_db,
        include_banking=False,
    )

    opening = {**envelope, "banking_disclosure": "masked", "complete": True}
    yield _dumps(opening)[:-1] + ',"data":{'

    first = True

    def key(name: str) -> str:
        nonlocal first
        prefix = "" if first else ","
        first = False
        return f"{prefix}{_dumps(name)}:"

    counted: dict[str, Any] = {}
    for name, value in plan.head.items():
        counted[name] = value
        yield key(name) + _dumps(value)

    totals: dict[str, int] = {}
    for section in plan.sections:
        parts: list[str] = [key(section.name) + '{"items":[']
        n = 0
        result = await tenant_db.stream(
            section.query.execution_options(yield_per=STREAM_CHUNK_ROWS)
        )
        async for row in result:
            parts.append(("," if n else "") + _dumps(section.serialize(row)))
            n += 1
            if len(parts) >= STREAM_CHUNK_ROWS:
                yield "".join(parts)
                parts = []
        parts.append(f'],"total":{n},"returned":{n},"truncated":false}}')
        yield "".join(parts)
        totals[section.name] = n
        counted[section.name] = {"total": n}

    documents = _documents_view(plan.documents, cap=None)
    counted["documents"] = documents
    yield key("documents") + _dumps(documents)

    for name, value in plan.tail(totals).items():
        yield key(name) + _dumps(value)

    record_counts = bundle_record_counts(counted)
    if summary is not None:
        summary["record_counts"] = record_counts
    yield '},"record_counts":' + _dumps(record_counts) + "}"

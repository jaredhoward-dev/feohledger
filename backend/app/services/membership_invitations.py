"""Invitations for an existing account to join a workspace — #614 Phase 3,
``docs/decisions.md`` §703.

The one path by which an account gets a membership in a workspace other than
the one it was created in, apart from the person creating a workspace
themselves (self-service signup while signed in). A workspace admin
(``POST /api/admin/users`` with an address that already has an account) or a
partner admin (``POST /api/partner/children/{id}/members``) ISSUES an
invitation; the person ACCEPTS it while signed in as the invited account, and
only then is the membership written, with the roles the inviter chose.

The rules this module holds:

* **Nothing is granted while pending.** The invitation is its own table
  (``models/membership_invitation.py``); no member reader looks at it.
* **Acceptance is the account's own act.** ``accept`` takes the request's
  authenticated user (a full session, every factor its workspace requires) and
  the token; the invited address must be that account's address. A token
  without the session, or a session without the token, gets nothing, and every
  way it can fail is the same coded 410 ``invitation_invalid``, so a token
  holder learns nothing about the account and an account learns nothing about
  a token not meant for it.
* **Tokens are single-use, expiring, and hashed at rest.** 32 random bytes,
  stored as their SHA-256; the row is locked (``FOR UPDATE``) while it is
  redeemed, so two concurrent acceptances cannot both grant.
* **The email names nothing of the account's other workspaces to the
  inviter.** The link points at a workspace the invited account already
  belongs to (its oldest active membership), because that is where the person
  can sign in; it is mailed to the account's own address and never returned
  to the inviter.
"""

from __future__ import annotations

import hashlib
import logging
import secrets
import uuid
from collections.abc import Iterable
from datetime import UTC, datetime, timedelta
from urllib.parse import quote

from sqlalchemy import delete, or_, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.refusals import coded_refusal
from app.models.membership import Membership
from app.models.membership_invitation import INVITATION_VIA_PARTNER, MembershipInvitation
from app.models.organization import Organization
from app.models.user import Role, User, UserRole
from app.services import admin_independence, email_change, password_reset
from app.services.email_adapters import EmailMessage
from app.services.memberships import active_memberships, add_membership, membership_in
from app.services.role_grants import grant_refusal
from app.utils.emails import email_matches, is_reserved_erasure_address, normalize_email
from app.utils.tenant_urls import sign_in_url, tenant_base_url

logger = logging.getLogger(__name__)

#: The coded 410 every unusable invitation answers with — missing, expired,
#: revoked, already used, or addressed to a different account.
INVITATION_INVALID = "invitation_invalid"

#: The coded 409 of every re-send of an invitation its person can no longer
#: accept (:func:`recipient`, decisions §986). One code and one sentence for
#: every reason, at every door: the workspace is not told that an account
#: changed its address, nor what to.
INVITATION_NEEDS_REPLACING = "invitation_needs_replacing"
INVITATION_NEEDS_REPLACING_MSG = (
    "This invitation can no longer be accepted, so nothing was sent. Check the address "
    "with the person: they need a new invitation."
)

#: How long a client owner's link (a new owner's set-password link, or an
#: existing account's owner invitation) is left alone after it is sent: a
#: re-send inside this window mails nothing and ends nothing, so the newest
#: link always has this long to be used (decisions §897, §918, §986).
OWNER_LINK_FRESH_WINDOW = timedelta(hours=1)


class InvitationInvalid(Exception):
    """The token names no invitation the signed-in account may accept."""


def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def ttl() -> timedelta:
    """An invitation lives exactly as long as a set-password link.

    Deliberately the same: the admin "add user" answer carries the link's
    expiry for a new account and the invitation's for an existing one, and two
    different lifetimes would tell the admin which case it was (§703).
    """
    return timedelta(seconds=password_reset.set_password_link_ttl_seconds())


def _live():
    """SQL predicate: neither accepted nor revoked (expiry is checked apart,
    so an expired invitation still blocks a duplicate until replaced)."""
    return (MembershipInvitation.accepted_at.is_(None)) & (
        MembershipInvitation.revoked_at.is_(None)
    )


class ReservedAddress(ValueError):
    """An invitation to an address on the erasure's reserved domain
    (``utils/emails.is_reserved_erasure_address``, decisions §829)."""

    def __init__(self) -> None:
        super().__init__("An invitation cannot be sent to a reserved address.")


async def issue(
    db: AsyncSession,
    *,
    organization_id: uuid.UUID,
    email: str,
    full_name: str,
    roles: Iterable[Role],
    invited_by_id: uuid.UUID | None,
    via: str,
    invited_user_id: uuid.UUID | None = None,
    partner_org_id: uuid.UUID | None = None,
) -> tuple[MembershipInvitation, str]:
    """Write a new invitation (replacing any live one for the same address in
    this workspace) and return it with its raw token. The caller sends the
    email, records that it went (:func:`note_mailed`) and commits."""
    email = normalize_email(email)
    # The backstop for every caller (admin add, partner invites and
    # provisioning): an invitation on the erasure's reserved domain would make
    # an account there on acceptance, and only an erasure writes one
    # (decisions §829). Each route refuses it first with its own answer.
    if is_reserved_erasure_address(email):
        raise ReservedAddress()
    roles = list(roles)
    # A workspace still waiting for this address to join as its owner (a
    # partner's provisioning, decisions §703, Owner model): the new invitation
    # replaces the owner invitation, so it carries `makes_owner` forward and
    # the handover is not lost by re-inviting the address.
    handover_email = (
        await db.execute(
            select(Organization.owner_handover_email).where(Organization.id == organization_id)
        )
    ).scalar_one_or_none()
    makes_owner = bool(handover_email) and normalize_email(handover_email) == email
    # Revoke-then-insert in a savepoint, once more on a lost race: two invites
    # of the same address at once (a double click) both see no live row, and
    # the second insert trips `uq_membership_invitations_live`. Retried rather
    # than surfaced, since a 500 here would be an answer a new address never
    # gives (code review of #614 Phase 3).
    for attempt in (1, 2):
        now = datetime.now(UTC)
        token = secrets.token_urlsafe(32)
        invitation = MembershipInvitation(
            id=uuid.uuid4(),
            organization_id=organization_id,
            email=email,
            invited_user_id=invited_user_id,
            full_name=full_name,
            role_ids=[str(r.id) for r in roles],
            token_hash=hash_token(token),
            via=via,
            partner_org_id=partner_org_id,
            invited_by_id=invited_by_id,
            # Whose authority the roles are: the inviter's until someone edits
            # them; acceptance re-checks exactly this person (§703).
            roles_set_by_id=invited_by_id,
            # Set here, not left to the server default, so the caller can
            # answer with it without a reload.
            created_at=now,
            expires_at=now + ttl(),
            makes_owner=makes_owner,
        )
        try:
            async with db.begin_nested():
                await db.execute(
                    update(MembershipInvitation)
                    .where(
                        MembershipInvitation.organization_id == organization_id,
                        email_matches(MembershipInvitation.email, email),
                        _live(),
                    )
                    .values(revoked_at=now)
                )
                db.add(invitation)
                await db.flush()
        except IntegrityError:
            if attempt == 2:
                raise
            continue
        break
    return invitation, token


async def withdraw_live_for(db: AsyncSession, *, organization_id: uuid.UUID, email: str) -> None:
    """Withdraw any live invitation for ``email`` in this workspace: the
    address has just become a member here another way (a new account created
    for it), so the invitation would only duplicate the row."""
    await db.execute(
        update(MembershipInvitation)
        .where(
            MembershipInvitation.organization_id == organization_id,
            email_matches(MembershipInvitation.email, normalize_email(email)),
            _live(),
        )
        .values(revoked_at=datetime.now(UTC))
    )


async def reissue(db: AsyncSession, invitation: MembershipInvitation) -> str:
    """A fresh token and expiry for a pending invitation (the admin's
    "resend"); the old link stops working. No mail has carried the new token
    yet: the caller sends it and calls :func:`note_mailed`."""
    token = secrets.token_urlsafe(32)
    invitation.token_hash = hash_token(token)
    invitation.mail_sent_at = None
    invitation.expires_at = datetime.now(UTC) + ttl()
    await db.flush()
    return token


def needs_replacing_detail() -> dict:
    return coded_refusal(INVITATION_NEEDS_REPLACING, INVITATION_NEEDS_REPLACING_MSG)


async def recipient(db: AsyncSession, invitation: MembershipInvitation) -> User | None:
    """The account that can still accept ``invitation``, by the rule
    acceptance applies (:func:`_usable_by`): the one it was sent to, while it
    still has the address the invitation names. None once that account's
    address has changed, whoever has the old one now: a mail would carry a
    link that is refused. Every re-send asks this before it replaces the link
    (decisions §986)."""
    if invitation.invited_user_id is None:
        # From before invitations were bound to an account.
        return await account_for_email(db, invitation.email)
    account = await db.get(User, invitation.invited_user_id)
    if account is None or normalize_email(account.email) != normalize_email(invitation.email):
        return None
    return account


def in_fresh_window(sent_at: datetime) -> bool:
    now = datetime.now(UTC)
    return now - OWNER_LINK_FRESH_WINDOW < sent_at <= now


def owner_resend_held(invitation: MembershipInvitation, org: Organization) -> bool:
    """Whether a re-send must leave this invitation's link alone: it is the
    owner invitation ``org`` still waits for, the mail with its current link
    went inside :data:`OWNER_LINK_FRESH_WINDOW`, and the link still works. No
    recorded mail (it failed, or predates the record) holds nothing back; nor
    does a link nobody could use now: expired, or deactivated by the workspace.

    The one rule for the partner's re-send and the workspace's own, whose
    interim admin may be the partner's staffer (decisions §918, §986). Read
    with the invitation's row locked, so the second of two re-sends sees the
    first one's mail. The caller has asked :func:`recipient` first."""
    return (
        _owner_handover_invitation(invitation, org)
        and invitation.mail_sent_at is not None
        and invitation.is_active
        and invitation.expires_at > datetime.now(UTC)
        and in_fresh_window(invitation.mail_sent_at)
    )


async def note_mailed(db: AsyncSession, invitation_id: uuid.UUID, token: str) -> None:
    """The mail carrying ``token`` went (decisions §918). Written only while
    ``token`` is still the invitation's: provisioning mails after its commit,
    and a re-send that replaced the link meanwhile must not have the dead
    link's mail counted as its own. The caller commits."""
    await db.execute(
        update(MembershipInvitation)
        .where(
            MembershipInvitation.id == invitation_id,
            MembershipInvitation.token_hash == hash_token(token),
        )
        .values(mail_sent_at=datetime.now(UTC))
    )


async def pending_unlocked(
    db: AsyncSession, organization_id: uuid.UUID, invitation_ids: Iterable[uuid.UUID]
) -> list[MembershipInvitation]:
    """This workspace's pending invitations among ``invitation_ids``, not
    locked: to say whom they name, and what an edit would need. Nothing is
    changed on what this returns (:func:`pending_in` reads it again, locked,
    after the accounts and the workspace; decisions §884)."""
    return list(
        (
            await db.execute(
                pending_query(organization_id).where(MembershipInvitation.id.in_(invitation_ids))
            )
        ).scalars()
    )


async def pending_in(
    db: AsyncSession, organization_id: uuid.UUID, invitation_id: uuid.UUID
) -> MembershipInvitation | None:
    """A pending (live, expired or not) invitation of this workspace by id,
    LOCKED for the caller's transaction. Every admin change to an invitation
    loads it through here: acceptance holds the same row lock, and the
    ``_live()`` filter is re-evaluated once the lock is granted, so an
    invitation accepted meanwhile comes back as None (404) instead of being
    edited or withdrawn after it already granted (money-path review of #614
    Phase 3). Read afresh even when the session loaded it before."""
    return (
        await db.execute(
            select(MembershipInvitation)
            .where(
                MembershipInvitation.id == invitation_id,
                MembershipInvitation.organization_id == organization_id,
                _live(),
            )
            .with_for_update()
            .execution_options(populate_existing=True)
        )
    ).scalar_one_or_none()


async def pending_for_email(db: AsyncSession, organization_id: uuid.UUID, email: str) -> bool:
    """Whether this workspace has a pending invitation (live or expired, not
    withdrawn or accepted) for ``email``."""
    return (
        await db.execute(
            select(MembershipInvitation.id)
            .where(
                MembershipInvitation.organization_id == organization_id,
                email_matches(MembershipInvitation.email, normalize_email(email)),
                _live(),
            )
            .limit(1)
        )
    ).first() is not None


def pending_query(organization_id: uuid.UUID):
    """``select(MembershipInvitation)`` for this workspace's pending ones."""
    return select(MembershipInvitation).where(
        MembershipInvitation.organization_id == organization_id, _live()
    )


async def revoke(invitation: MembershipInvitation) -> None:
    invitation.revoked_at = datetime.now(UTC)


async def invited_roles(db: AsyncSession, invitation: MembershipInvitation) -> list[Role]:
    """The invitation's roles that still exist and may be granted in its
    workspace: a system role, or that workspace's own custom role. A role
    deleted since the invitation was sent is simply not granted."""
    ids = []
    for raw in invitation.role_ids or []:
        try:
            ids.append(uuid.UUID(str(raw)))
        except ValueError:
            continue
    if not ids:
        return []
    return list(
        (
            await db.execute(
                select(Role)
                .where(
                    Role.id.in_(ids),
                    or_(
                        Role.organization_id.is_(None),
                        Role.organization_id == invitation.organization_id,
                    ),
                )
                .order_by(Role.name)
            )
        )
        .scalars()
        .all()
    )


async def _locked_by_token(db: AsyncSession, token: str) -> MembershipInvitation | None:
    return (
        await db.execute(
            select(MembershipInvitation)
            .where(MembershipInvitation.token_hash == hash_token(token))
            .with_for_update()
        )
    ).scalar_one_or_none()


def _usable_by(invitation: MembershipInvitation | None, user: User) -> bool:
    if invitation is None:
        return False
    if invitation.accepted_at is not None or invitation.revoked_at is not None:
        return False
    if not invitation.is_active:
        return False
    if invitation.expires_at <= datetime.now(UTC):
        return False
    if invitation.invited_user_id is not None and invitation.invited_user_id != user.id:
        return False
    return normalize_email(invitation.email) == normalize_email(user.email)


async def _workspace_open(db: AsyncSession, org: Organization | None) -> bool:
    """The inviting workspace still exists and is not being closed. A closure
    in progress (`workspace_closures`, status `started`) is deleting it; an
    invitation into it must not write a membership the deletion then has to
    sweep, or one that outlives a failed, retried closure."""
    if org is None:
        return False
    from app.models.workspace_closure import WorkspaceClosure

    closing = (
        await db.execute(
            select(WorkspaceClosure.id).where(WorkspaceClosure.organization_id == org.id)
        )
    ).scalar_one_or_none()
    return closing is None


async def check(
    db: AsyncSession, *, token: str, user: User
) -> tuple[Organization, MembershipInvitation]:
    """The workspace and invitation a token offers the signed-in account,
    without using it. Raises :class:`InvitationInvalid` where :func:`accept`
    would for the token, the account and the workspace's state."""
    invitation = (
        await db.execute(
            select(MembershipInvitation).where(MembershipInvitation.token_hash == hash_token(token))
        )
    ).scalar_one_or_none()
    if not _usable_by(invitation, user):
        raise InvitationInvalid()
    org = await db.get(Organization, invitation.organization_id)
    if not await _workspace_open(db, org):
        raise InvitationInvalid()
    existing = await membership_in(db, user.id, org.id, active_only=False, load_roles=False)
    if (
        existing is not None
        and not existing.is_active
        and (existing.ended_at is None or invitation.created_at <= existing.ended_at)
    ):
        raise InvitationInvalid()
    return org, invitation


async def decline(db: AsyncSession, *, token: str, user: User) -> MembershipInvitation:
    """The invited account turns the invitation down: it is withdrawn, as if
    the workspace had withdrawn it. The caller commits."""
    invitation = await _locked_by_token(db, token)
    if not _usable_by(invitation, user):
        raise InvitationInvalid()
    invitation.revoked_at = datetime.now(UTC)
    await db.flush()
    return invitation


async def accept(
    db: AsyncSession, *, token: str, user: User
) -> tuple[MembershipInvitation, Membership, Organization, list[Role]]:
    """Redeem ``token`` for the signed-in ``user``: write the membership and
    the invited roles, and mark the invitation used. The caller commits.

    ``user`` must be the request's authenticated account (the session proves
    every factor its own workspace requires).

    * Already an active member there: the invitation is used up and nothing
      changes. It does NOT become the membership's source (no
      ``accepted_user_id``), so a partner invitation accepted that way never
      makes the workspace's own member a partner-held one (money-path review).
    * A membership the workspace ENDED is brought back only by an invitation
      sent after it was ended (``memberships.ended_at``): the workspace (or its
      partner) chose to invite them again. An older invitation is refused, as
      the ending was the workspace's decision (admin review B3, §703).
    """
    # One lock order everywhere (money-path re-review B): the account row
    # first, as every removal of the person takes it (admin delete, bulk
    # delete, deactivation, leave, SCIM), then a partner invitation's
    # workspace row shared, as a detach holds it FOR UPDATE while it withdraws
    # and ends (so a membership accepted during a detach is one the detach
    # sees), then the invitation itself. The inviter's account goes with the
    # person's own, by id: the membership names them, and its foreign key would
    # ask for that row after the workspace's (decisions §884). One statement a
    # row, since only the person's own needs the stronger mode. A deleted
    # inviter is no longer named, so there is nothing to miss.
    inviter_id = (
        await db.execute(
            select(MembershipInvitation.invited_by_id).where(
                MembershipInvitation.token_hash == hash_token(token)
            )
        )
    ).scalar_one_or_none()
    for account_id in sorted({user.id, inviter_id or user.id}):
        shared = account_id != user.id
        await db.execute(
            select(User.id)
            .where(User.id == account_id)
            .with_for_update(read=shared, key_share=shared)
        )
    peek = (
        await db.execute(
            select(
                MembershipInvitation.organization_id,
                MembershipInvitation.via,
                MembershipInvitation.makes_owner,
            ).where(MembershipInvitation.token_hash == hash_token(token))
        )
    ).first()
    if peek is None:
        raise InvitationInvalid()
    stmt = select(Organization).where(Organization.id == peek.organization_id)
    if peek.makes_owner:
        # It may move ownership (`workspace_owner.complete_handover`, which
        # the caller runs in this transaction): every ownership write holds
        # the workspace row FOR UPDATE.
        stmt = stmt.with_for_update()
    elif peek.via == INVITATION_VIA_PARTNER:
        stmt = stmt.with_for_update(read=True)
    org = (await db.execute(stmt)).scalar_one_or_none()
    invitation = await _locked_by_token(db, token)
    if not _usable_by(invitation, user):
        raise InvitationInvalid()
    if org is not None:
        # Re-read under the lock: a detach that committed meanwhile changed it.
        await db.refresh(org)
    handover = org is not None and _owner_handover_invitation(invitation, org)
    # A partner's invitation is for its staff: someone the partner removed or
    # deactivated since cannot accept it (money-path re-review A). Not the
    # client owner's invitation of a pending handover: it names the client.
    if (
        invitation.via == INVITATION_VIA_PARTNER
        and not handover
        and (
            invitation.partner_org_id is None
            or await membership_in(
                db, user.id, invitation.partner_org_id, active_only=True, load_roles=False
            )
            is None
        )
    ):
        raise InvitationInvalid()
    if not await _workspace_open(db, org):
        raise InvitationInvalid()
    existing = await membership_in(db, user.id, org.id, active_only=False, load_roles=False)
    now = datetime.now(UTC)
    if existing is not None and existing.is_active:
        invitation.accepted_at = now
        await db.flush()
        await db.refresh(existing, attribute_names=["roles"])
        return invitation, existing, org, list(existing.roles)
    if existing is not None and (
        existing.ended_at is None or invitation.created_at <= existing.ended_at
    ):
        raise InvitationInvalid()

    roles = await invited_roles(db, invitation)
    # Every role it named is gone (deleted since): a membership with no role
    # is one where every page refuses the person, the state the "add user"
    # form refuses to create (`user_roles_required`). Refused like any
    # unusable invitation; the workspace sends a new one (decisions §703).
    if not roles:
        raise InvitationInvalid()
    # The grant is whoever chose these roles, and authority can lapse between
    # sending and accepting: re-checked now, or the invitation is unusable.
    # Except the owner's own invitation from a partner's provisioning while
    # the workspace still waits for that address and nobody has changed what
    # it grants (decisions §703, Owner model): its authority is the
    # provisioning itself, so the interim owner's leaving does not void it.
    # Once its roles were edited, the editor's authority is re-checked as on
    # any invitation.
    if not (handover and _grant_as_issued(invitation, roles)) and not await _issuer_still_entitled(
        db, invitation, org, roles
    ):
        raise InvitationInvalid()
    if existing is not None:
        # Brought back by an invitation sent after the ending: the invited
        # roles replace whatever the ended membership held.
        if not existing.is_active:
            # Links in a mailbox they were moved away from (decisions §1004).
            await email_change.end_links_on_reactivation(db, user.id)
        existing.is_active = True
        await db.execute(delete(UserRole).where(UserRole.membership_id == existing.id))
        membership = existing
    else:
        membership = add_membership(
            db,
            user_id=user.id,
            organization_id=org.id,
            invited_by_id=invitation.invited_by_id,
        )
    await db.flush()
    for role in roles:
        db.add(UserRole(membership_id=membership.id, role_id=role.id))
    # Whoever chose the roles granted them: the last editor, else the inviter
    # (decisions §703, admin independence).
    from app.api.deps import ROLE_ADMIN

    await admin_independence.note_admin_grant(
        db,
        org.id,
        membership,
        had_admin=False,
        has_admin=any(r.name == ROLE_ADMIN and r.organization_id is None for r in roles),
        granted_by_id=invitation.roles_set_by_id or invitation.invited_by_id,
        via=admin_independence.GRANT_VIA_MEMBER,
    )
    invitation.accepted_at = now
    invitation.accepted_user_id = user.id
    await db.flush()
    await db.refresh(membership, attribute_names=["roles"])
    return invitation, membership, org, roles


def _owner_handover_invitation(invitation: MembershipInvitation, org: Organization) -> bool:
    """The client owner's invitation a partner's provisioning sent, while the
    workspace still waits for that address to join (decisions §703)."""
    from app.services.workspace_owner import handover_pending_for

    return bool(invitation.makes_owner) and handover_pending_for(org, invitation.email)


def _grant_as_issued(invitation: MembershipInvitation, roles: list[Role]) -> bool:
    """The owner invitation still grants what it was sent with: its roles
    were never edited (``roles_set_by_id`` is still the inviter) and are
    exactly the system ``admin`` role."""
    from app.api.deps import ROLE_ADMIN

    return (
        invitation.roles_set_by_id is not None
        and invitation.roles_set_by_id == invitation.invited_by_id
        and len(invitation.role_ids or []) == 1
        and len(roles) == 1
        and roles[0].name == ROLE_ADMIN
        and roles[0].organization_id is None
    )


def partner_may_grant(child: Organization, partner_id: uuid.UUID, roles) -> bool:
    """Whether a partner may give its own staff ``roles`` in ``child``.

    Any role while the CURRENT link is one the partner made by creating the
    workspace (``partner_link_via == "provision"``); only roles carrying no
    authority by name (``ap_clerk``, not ``admin`` / ``ap_manager`` /
    ``cfo``) while it holds the child by link code (``"attach"``), including a
    workspace it created, detached and later re-attached by code. A link code
    consents to being managed (§14, §679), not to handing the partner its
    money-moving roles: the child's own admin decides those, by changing the
    member's roles after they join (decisions §703)."""
    from app.api.permissions import ADMIN_ONLY_SYSTEM_ROLES

    gated = any(r.organization_id is None and r.name in ADMIN_ONLY_SYSTEM_ROLES for r in roles)
    if not gated:
        return True
    return child.parent_org_id == partner_id and child.partner_link_via == "provision"


async def _issuer_still_entitled(
    db: AsyncSession,
    invitation: MembershipInvitation,
    org: Organization,
    roles: list[Role],
) -> bool:
    """Whoever last chose the roles (``roles_set_by_id``, set at issue and on
    every edit; NULL once that account is gone, which refuses) could still
    make this grant now.

    * Chosen by a member of the workspace itself (an admin's invitation, or a
      partner invitation its admin edited): that person is still an active
      member who would pass the grant guard for these roles (``user.manage``;
      the name-gated roles only from an admin; a custom role only within
      their permissions; ``services/role_grants``).
    * Chosen by the partner (unedited partner invitation): the partner still
      parents the workspace, still has partner access and may grant these
      roles there (``partner_may_grant``), and the inviter is still its admin.

    A partner invitation needs the partner's standing in every case, edited
    or not. The §678 step-up was proved when the roles were chosen; it is not
    asked of the invitee, who holds none of that person's factors.
    """
    from app.api.deps import ROLE_ADMIN
    from app.api.permissions import PERM_USER_MANAGE, effective_permissions
    from app.services.memberships import load_member

    # Whoever chose the roles, recorded at issue and on every edit; a NULL is
    # that person's account deleted since (the FK sets it NULL). Refused, not
    # fallen back to the original inviter: an edit is an act of the editor's
    # authority alone (money-path re-review C).
    setter = invitation.roles_set_by_id
    if setter is None:
        return False
    partner_id = invitation.partner_org_id
    is_partner = invitation.via == INVITATION_VIA_PARTNER
    try:
        if is_partner:
            if partner_id is None or org.parent_org_id != partner_id:
                return False
            partner = await db.get(Organization, partner_id)
            if partner is None or not partner.is_partner:
                return False
        if is_partner and setter == invitation.invited_by_id:
            if not partner_may_grant(org, partner_id, roles):
                return False
            inviter = await load_member(db, setter, partner_id)
            if inviter is None or not inviter.is_active:
                return False
            return any(r.name == ROLE_ADMIN and r.organization_id is None for r in inviter.roles)
        chooser = await load_member(db, setter, org.id)
        if chooser is None or not chooser.is_active:
            return False
        chooser.effective_permissions = frozenset(effective_permissions(chooser.roles))
        if PERM_USER_MANAGE not in chooser.effective_permissions:
            return False
        return grant_refusal(chooser, roles) is None
    except ValueError:
        # The chooser's account is bound to another workspace on this request
        # (it is the accepting account itself, acting elsewhere): not the
        # chooser in that workspace.
        return False


async def inviter_label(db: AsyncSession, invitation: MembershipInvitation) -> str | None:
    """Who the invitee is told invited them: the partner's name for a partner
    invitation, else the inviting admin's name. Both belong to the workspace
    that invited them, so this names nothing of their own other workspaces."""
    if invitation.via == INVITATION_VIA_PARTNER and invitation.partner_org_id:
        partner = await db.get(Organization, invitation.partner_org_id)
        return partner.name if partner else None
    if invitation.invited_by_id:
        inviter = await db.get(User, invitation.invited_by_id)
        return inviter.full_name if inviter else None
    return None


async def link_base_for_account(db: AsyncSession, user_id: uuid.UUID) -> str | None:
    """Where the invited account can sign in to accept: its oldest active
    workspace's sign-in host. Read only to build the email to the account's
    own address; never returned to the inviter."""
    memberships = await active_memberships(db, user_id)
    if not memberships:
        return None
    org = await db.get(Organization, memberships[0].organization_id)
    if org is None:  # pragma: no cover
        return None
    # The PLATFORM host (the global template and the workspace's slug), never
    # a URL a workspace configured for itself: the link carries a credential
    # for the account, not for that workspace (decisions §703).
    return tenant_base_url(org.slug, None) or None


def accept_url(base: str, token: str) -> str:
    return f"{base}/invitations/accept?token={quote(token)}"


def invitation_email(
    *,
    to: str,
    full_name: str,
    org_name: str,
    link: str | None,
    expires_hours: int,
    new_workspace_sign_in: str | None,
) -> EmailMessage:
    """The invitation to an existing account. Plain text, like the admin
    invite it stands beside. With no ``link`` (the account has no workspace it
    can sign in to) it still tells the person what happened and that nothing
    was granted."""
    from app.services.email_text import name_for_email

    full_name = name_for_email(full_name, fallback="there")
    org_name = name_for_email(org_name, fallback="a workspace")
    if link:
        how = (
            "You already have a FeohLedger account with this address. Sign in to it "
            "and accept the invitation with this link:\n\n"
            f"  {link}\n\n"
            f"The link works once and expires in {expires_hours} hours. Nothing changes "
            "for your account until you accept."
        )
        links: tuple[str, ...] = (link,)
    else:
        how = (
            "You already have a FeohLedger account with this address, but it cannot sign "
            "in to any workspace at the moment, so the invitation cannot be accepted. "
            "Ask the person who invited you for help. Nothing has changed for your account."
        )
        links = ()
    after = (
        f"\n\nOnce you have accepted, sign in to {org_name} at:\n\n  {new_workspace_sign_in}\n"
        if new_workspace_sign_in
        else "\n"
    )
    return EmailMessage(
        to=to,
        subject=f"You've been invited to {org_name} on FeohLedger",
        body_text=(
            f"Hi {full_name},\n\n"
            f"An administrator has invited you to join {org_name}'s FeohLedger workspace. "
            + how
            + after
        ),
        links=links + ((new_workspace_sign_in,) if new_workspace_sign_in else ()),
        # Fixed copy: the derived preview would reach the link.
        preheader="Sign in to accept the invitation.",
    )


async def account_for_email(db: AsyncSession, email: str) -> User | None:
    """The account an address names, platform-wide, case-insensitive."""
    return (
        await db.execute(select(User).where(email_matches(User.email, email)).limit(1))
    ).scalar_one_or_none()


async def build_email(
    db: AsyncSession,
    *,
    invitation: MembershipInvitation,
    token: str,
    account: User,
    org: Organization,
) -> EmailMessage:
    """The invitation to the invited account's own address. The router sends it
    through `set_password_links.send_set_password_email`, so a failed send is
    the same 502 (`set_password_email_failed`) a new account's invite gives,
    and the two answers cannot be told apart."""
    from app.config import settings

    base = await link_base_for_account(db, account.id)
    return invitation_email(
        to=account.email,
        full_name=invitation.full_name,
        org_name=org.name,
        link=accept_url(base, token) if base else None,
        expires_hours=settings.set_password_link_ttl_hours,
        # Mailed: the platform host or the operator-set template only (§703).
        new_workspace_sign_in=sign_in_url(org.slug, org.settings, email=account.email),
    )

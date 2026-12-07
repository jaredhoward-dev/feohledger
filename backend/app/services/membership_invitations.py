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

from sqlalchemy import or_, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.membership import Membership
from app.models.membership_invitation import MembershipInvitation
from app.models.organization import Organization
from app.models.user import Role, User, UserRole
from app.services import password_reset
from app.services.email_adapters import EmailMessage
from app.services.memberships import active_memberships, add_membership, membership_in
from app.services.role_grants import grant_refusal
from app.utils.emails import email_matches, normalize_email
from app.utils.tenant_urls import sign_in_base_url, sign_in_url

logger = logging.getLogger(__name__)

#: The coded 410 every unusable invitation answers with — missing, expired,
#: revoked, already used, or addressed to a different account.
INVITATION_INVALID = "invitation_invalid"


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


async def issue(
    db: AsyncSession,
    *,
    organization_id: uuid.UUID,
    email: str,
    full_name: str,
    roles: Iterable[Role],
    invited_by_id: uuid.UUID | None,
    via: str,
    partner_org_id: uuid.UUID | None = None,
) -> tuple[MembershipInvitation, str]:
    """Write a new invitation (replacing any live one for the same address in
    this workspace) and return it with its raw token. The caller sends the
    email and commits."""
    email = normalize_email(email)
    roles = list(roles)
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
            full_name=full_name,
            role_ids=[str(r.id) for r in roles],
            token_hash=hash_token(token),
            via=via,
            partner_org_id=partner_org_id,
            invited_by_id=invited_by_id,
            # Set here, not left to the server default, so the caller can
            # answer with it without a reload.
            created_at=now,
            expires_at=now + ttl(),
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
    "resend"); the old link stops working."""
    token = secrets.token_urlsafe(32)
    invitation.token_hash = hash_token(token)
    invitation.expires_at = datetime.now(UTC) + ttl()
    await db.flush()
    return token


async def pending_in(
    db: AsyncSession, organization_id: uuid.UUID, invitation_id: uuid.UUID
) -> MembershipInvitation | None:
    """A pending (live, expired or not) invitation of this workspace by id,
    LOCKED for the caller's transaction. Every admin change to an invitation
    loads it through here: acceptance holds the same row lock, and the
    ``_live()`` filter is re-evaluated once the lock is granted, so an
    invitation accepted meanwhile comes back as None (404) instead of being
    edited or withdrawn after it already granted (money-path review of #614
    Phase 3)."""
    return (
        await db.execute(
            select(MembershipInvitation)
            .where(
                MembershipInvitation.id == invitation_id,
                MembershipInvitation.organization_id == organization_id,
                _live(),
            )
            .with_for_update()
        )
    ).scalar_one_or_none()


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


async def check(db: AsyncSession, *, token: str, user: User) -> Organization:
    """The workspace a token invites the signed-in account to, without using
    it. Raises :class:`InvitationInvalid` exactly where :func:`accept` would."""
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
    if existing is not None and not existing.is_active:
        raise InvitationInvalid()
    return org


async def accept(
    db: AsyncSession, *, token: str, user: User
) -> tuple[MembershipInvitation, Membership, Organization, list[Role]]:
    """Redeem ``token`` for the signed-in ``user``: write the membership and
    the invited roles, and mark the invitation used. The caller commits.

    ``user`` must be the request's authenticated account (the session proves
    every factor its own workspace requires). Already a member there (in
    force) is idempotent: the invitation is used up and nothing changes. A
    membership that workspace has ENDED is not revived by an old invitation:
    that is the workspace's decision, so it is refused like any unusable one.
    """
    invitation = await _locked_by_token(db, token)
    if not _usable_by(invitation, user):
        raise InvitationInvalid()
    # The account row too, as a removal elsewhere takes it first (api/admin
    # `_lock_account`): an acceptance and a removal of the same person
    # serialize, so a removal never miscounts the workspaces it shares.
    await db.execute(select(User.id).where(User.id == user.id).with_for_update())
    org = await db.get(Organization, invitation.organization_id)
    if not await _workspace_open(db, org):
        raise InvitationInvalid()
    existing = await membership_in(db, user.id, org.id, active_only=False, load_roles=False)
    now = datetime.now(UTC)
    if existing is not None:
        if not existing.is_active:
            raise InvitationInvalid()
        invitation.accepted_at = now
        invitation.accepted_user_id = user.id
        await db.flush()
        await db.refresh(existing, attribute_names=["roles"])
        return invitation, existing, org, list(existing.roles)

    roles = await invited_roles(db, invitation)
    # Every role it named is gone (deleted since): a membership with no role
    # is one where every page refuses the person, the state the "add user"
    # form refuses to create (`user_roles_required`). Refused like any
    # unusable invitation; the workspace sends a new one (decisions §703).
    if not roles:
        raise InvitationInvalid()
    # The grant is the INVITER's, and authority can lapse between sending and
    # accepting: re-checked now, or the invitation is unusable (security
    # review of #614 Phase 3).
    if not await _issuer_still_entitled(db, invitation, org, roles):
        raise InvitationInvalid()
    membership = add_membership(
        db,
        user_id=user.id,
        organization_id=org.id,
        invited_by_id=invitation.invited_by_id,
    )
    await db.flush()
    for role in roles:
        db.add(UserRole(membership_id=membership.id, role_id=role.id))
    invitation.accepted_at = now
    invitation.accepted_user_id = user.id
    await db.flush()
    return invitation, membership, org, roles


def partner_may_grant(child: Organization, partner_id: uuid.UUID, roles) -> bool:
    """Whether a partner may give its own staff ``roles`` in ``child``.

    Any role in a workspace the partner CREATED (``provisioned_by_org_id``);
    only roles carrying no authority by name (``ap_clerk``, not ``admin`` /
    ``ap_manager`` / ``cfo``) in one it ADOPTED by link code. That child
    consented to be managed by the partner (§14, §679), not to hand it its
    money-moving roles: its own admin decides those, by changing the member's
    roles after they join (decisions §703)."""
    from app.api.permissions import ADMIN_ONLY_SYSTEM_ROLES

    gated = any(r.organization_id is None and r.name in ADMIN_ONLY_SYSTEM_ROLES for r in roles)
    return not gated or child.provisioned_by_org_id == partner_id


async def _issuer_still_entitled(
    db: AsyncSession,
    invitation: MembershipInvitation,
    org: Organization,
    roles: list[Role],
) -> bool:
    """Whoever sent ``invitation`` could still send it, with these roles.

    * ``via=admin``: the inviter is still an active member of the workspace
      and would still pass the grant guard for these roles (``user.manage``,
      the name-gated roles only from an admin, a custom role only within the
      inviter's own permissions; ``api/admin._authorize_role_grant``).
    * ``via=partner``: the partner still parents this workspace and still
      holds partner access, and the inviter is still an active admin there.

    The step-up the grant needed was proved when it was sent; it is not
    asked again of the invitee, who holds none of the inviter's factors.
    """
    from app.api.deps import ROLE_ADMIN
    from app.api.permissions import PERM_USER_MANAGE, effective_permissions
    from app.models.membership_invitation import INVITATION_VIA_ADMIN, INVITATION_VIA_PARTNER
    from app.services.memberships import load_member

    if invitation.invited_by_id is None:
        return False
    try:
        if invitation.via == INVITATION_VIA_ADMIN:
            inviter = await load_member(db, invitation.invited_by_id, org.id)
            if inviter is None or not inviter.is_active:
                return False
            inviter.effective_permissions = frozenset(effective_permissions(inviter.roles))
            if PERM_USER_MANAGE not in inviter.effective_permissions:
                return False
            return grant_refusal(inviter, roles) is None
        if invitation.via == INVITATION_VIA_PARTNER:
            partner_id = invitation.partner_org_id
            if partner_id is None or org.parent_org_id != partner_id:
                return False
            if not partner_may_grant(org, partner_id, roles):
                return False
            partner = await db.get(Organization, partner_id)
            if partner is None or not partner.is_partner:
                return False
            inviter = await load_member(db, invitation.invited_by_id, partner_id)
            if inviter is None or not inviter.is_active:
                return False
            return any(r.name == ROLE_ADMIN and r.organization_id is None for r in inviter.roles)
    except ValueError:
        # The inviter's account is bound to another workspace on this request
        # (it is the accepting account itself, acting elsewhere): not the
        # inviter in that workspace.
        return False
    return False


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
    return sign_in_base_url(org.slug, org.settings) or None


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
        new_workspace_sign_in=sign_in_url(
            org.slug, org.settings, email=account.email, prefer_custom_domain=True
        ),
    )

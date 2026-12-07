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
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.membership import Membership
from app.models.membership_invitation import MembershipInvitation
from app.models.organization import Organization
from app.models.user import Role, User, UserRole
from app.services import password_reset
from app.services.email_adapters import EmailMessage
from app.services.memberships import active_memberships, add_membership, membership_in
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
) -> tuple[MembershipInvitation, str]:
    """Write a new invitation (replacing any live one for the same address in
    this workspace) and return it with its raw token. The caller sends the
    email and commits."""
    now = datetime.now(UTC)
    email = normalize_email(email)
    await db.execute(
        update(MembershipInvitation)
        .where(
            MembershipInvitation.organization_id == organization_id,
            email_matches(MembershipInvitation.email, email),
            _live(),
        )
        .values(revoked_at=now)
    )
    token = secrets.token_urlsafe(32)
    invitation = MembershipInvitation(
        id=uuid.uuid4(),
        organization_id=organization_id,
        email=email,
        full_name=full_name,
        role_ids=[str(r.id) for r in roles],
        token_hash=hash_token(token),
        via=via,
        invited_by_id=invited_by_id,
        # Set here, not left to the server default, so the caller can answer
        # with it without a reload.
        created_at=now,
        expires_at=now + ttl(),
    )
    db.add(invitation)
    await db.flush()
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
    """A pending (live, expired or not) invitation of this workspace by id."""
    return (
        await db.execute(
            select(MembershipInvitation).where(
                MembershipInvitation.id == invitation_id,
                MembershipInvitation.organization_id == organization_id,
                _live(),
            )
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
    if invitation.expires_at <= datetime.now(UTC):
        return False
    return normalize_email(invitation.email) == normalize_email(user.email)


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
    if org is None:  # pragma: no cover - the FK cascades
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
    org = await db.get(Organization, invitation.organization_id)
    if org is None:  # pragma: no cover - the FK cascades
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


async def send(
    db: AsyncSession,
    *,
    invitation: MembershipInvitation,
    token: str,
    account: User,
    org: Organization,
) -> None:
    """Mail the invitation to the invited account's own address, or raise 502
    (``set_password_email_failed``, the same refusal a new account's invite
    gives, so the two answers cannot be told apart)."""
    from app.api.set_password_links import send_set_password_email
    from app.config import settings

    base = await link_base_for_account(db, account.id)
    message = invitation_email(
        to=account.email,
        full_name=invitation.full_name,
        org_name=org.name,
        link=accept_url(base, token) if base else None,
        expires_hours=settings.set_password_link_ttl_hours,
        new_workspace_sign_in=sign_in_url(
            org.slug, org.settings, email=account.email, prefer_custom_domain=True
        ),
    )
    await send_set_password_email(message, log_ref=f"invitation={invitation.id}")

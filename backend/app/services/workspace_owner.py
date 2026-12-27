"""The workspace owner (#614 Phase 3, ``docs/decisions.md`` §703, Owner model).

Every workspace has at most one OWNER: one membership,
``organizations.owner_membership_id``. The owner is who the workspace belongs
to, and the person who can always get admin access back to it, so nothing
another member, an identity provider or a partner does can take it away:

* every path that would delete, deactivate or end the owner's membership, or
  take the owner's ``admin`` role away when someone else acts, is refused with
  the coded ``409 workspace_owner_protected`` (each surface in its own shape:
  SCIM answers ``400 mutability``);
* the owner may drop their own ``admin`` role (still under the last-admin
  guard), which is how a workspace can have an owner and no admin;
* ownership changes only by the owner's transfer (step-up proved), an
  independent admin's ownership claim the owner did not cancel
  (``services/owner_claims``), a partner handover (below), or the operator's
  ``scripts/set_workspace_owner.py`` (the fallback).

**Partner handover.** A partner creating a workspace for a client whose address
already has an account cannot attach that account (§703: only the person's own
act does), so the provisioning staffer is the first admin and the INTERIM
owner, ``owner_handover_email`` names the client's address, and the client gets
an admin invitation with ``makes_owner``. Accepting it moves ownership to the
client's new membership. While the handover is pending the interim owner is a
partner staffer like any other: offboarding or detach ends their membership,
and ownership yields (NULL) rather than keeping them in; the client's
acceptance still makes the client the owner.

This module owns every read and write of ``owner_membership_id`` and
``owner_handover_email``.
"""

from __future__ import annotations

import hashlib
import json
import secrets
import uuid
from collections.abc import Collection, Iterable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from urllib.parse import quote

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.refusals import coded_refusal
from app.models.membership import Membership
from app.models.organization import Organization
from app.models.user import User
from app.services.workspace_locks import hold_workspaces
from app.utils.emails import normalize_email

#: Coded refusals (``frontend/src/lib/api/codedRefusals.ts`` maps them).
WORKSPACE_OWNER_PROTECTED = "workspace_owner_protected"
WORKSPACE_OWNER_ONLY = "workspace_owner_only"
WORKSPACE_OWNER_ALREADY = "workspace_owner_already"
WORKSPACE_HAS_ADMIN = "workspace_has_admin"
OWNER_RECOVERY_INVALID = "owner_recovery_invalid"
WORKSPACE_OWNER_HANDOVER_PENDING = "workspace_owner_handover_pending"
WORKSPACE_OWNER_INVITATION_PROTECTED = "workspace_owner_invitation_protected"
WORKSPACE_OWNER_ACCOUNT_PROTECTED = "workspace_owner_account_protected"
WORKSPACE_OWNER_CONFIRMED = "workspace_owner_confirmed"
OWNER_CONFIRM_PARTNER_HELD = "owner_confirm_partner_held"
OWNER_TRANSFER_TARGET_HELD = "owner_transfer_target_held"
OWNER_TRANSFER_TARGET_HELD_MESSAGE = (
    "This member's roles are on hold until the workspace confirms them. Confirm them on the "
    "Users page first, then make them the owner."
)

OWNER_PROTECTED_MESSAGE = (
    "This person owns the workspace. Transfer ownership first. If the owner has left, "
    "an admin can claim ownership."
)
OWNER_PROTECTED_SELF_MESSAGE = "You own this workspace. Transfer ownership to another member first."
OWNER_ONLY_MESSAGE = "Only the workspace's owner can do this."


def owner_close_only_message() -> str:
    from app.config import settings

    return (
        "Only the workspace's owner can close it. If it has no owner, FeohLedger support "
        f"can help: {settings.support_email}."
    )


OWNER_CONFIRMED_MESSAGE = "You have already confirmed that this workspace is yours."
OWNER_CONFIRM_PARTNER_HELD_MESSAGE = (
    "Your access to this workspace comes through a partner, so you cannot confirm it as "
    "yours. Its client's own person confirms it once they own it."
)
OWNER_ACCOUNT_PROTECTED_MESSAGE = (
    "Only the workspace's owner can change their own email address, reset their "
    "password or end their sessions."
)
OWNER_ALREADY_MESSAGE = "That person already owns this workspace."
HAS_ADMIN_MESSAGE = (
    "This workspace has an active admin of its own, so there is nothing to recover. "
    "Ask them for access."
)
HANDOVER_PENDING_MESSAGE = (
    "This workspace is waiting for its named owner to accept. Ownership moves to them when they do."
)
INVITATION_PROTECTED_MESSAGE = (
    "This invitation makes the person the workspace's owner, so it cannot be withdrawn, "
    "deactivated, moved to another address or given other roles. Send it again instead."
)
RECOVERY_INVALID_MESSAGE = (
    "This recovery link is no longer valid. Request a new one from the notice in the app."
)
#: The SCIM sentence (RFC 7644 ``400 mutability``), like the last-admin one.
OWNER_PROTECTED_SCIM_DETAIL = (
    "This user owns the workspace in FeohLedger, so the identity provider cannot "
    "deactivate them or remove their admin role. Transfer ownership in FeohLedger "
    "first. If the owner has left, an admin can claim ownership."
)


#: A party to an open backed ownership claim (decisions §709).
OWNER_CLAIM_PARTY_PROTECTED = "owner_claim_party_protected"
CLAIM_PARTY_PROTECTED_MESSAGE = (
    "This person backs an open ownership claim, so until it ends nobody else can remove "
    "them, take away their admin role, or change their sign-in address or password."
)
CLAIM_PARTY_PROTECTED_SCIM_DETAIL = (
    "This user backs an open ownership claim in FeohLedger, so the identity provider "
    "cannot deactivate them or remove their admin role until the claim ends."
)


class WorkspaceOwnerProtected(Exception):
    """The write would remove the workspace's owner, or take their admin role
    away by someone else's act."""

    #: The RFC 7644 ``400 mutability`` sentence SCIM answers with, and the
    #: ``reason`` its refusal audit row names.
    scim_detail = OWNER_PROTECTED_SCIM_DETAIL
    audit_reason = "workspace_owner"

    def __init__(self, *, self_target: bool = False) -> None:
        self.self_target = self_target
        super().__init__(OWNER_PROTECTED_SELF_MESSAGE if self_target else OWNER_PROTECTED_MESSAGE)

    def detail(self) -> dict:
        """The coded ``409`` detail."""
        return protected_detail(self_target=self.self_target)


class ClaimPartyProtected(WorkspaceOwnerProtected):
    """The write would remove the claimant or a co-signer of an open BACKED
    ownership claim, or take their admin role, by someone else's act
    (decisions §709): the owner may not undo the evidence against them."""

    scim_detail = CLAIM_PARTY_PROTECTED_SCIM_DETAIL
    audit_reason = "owner_claim_party"

    def __init__(self) -> None:
        self.self_target = False
        Exception.__init__(self, CLAIM_PARTY_PROTECTED_MESSAGE)

    def detail(self) -> dict:
        return coded_refusal(OWNER_CLAIM_PARTY_PROTECTED, CLAIM_PARTY_PROTECTED_MESSAGE)


def protected_detail(*, self_target: bool = False) -> dict:
    """The coded ``409`` detail for :class:`WorkspaceOwnerProtected`."""
    return coded_refusal(
        WORKSPACE_OWNER_PROTECTED,
        OWNER_PROTECTED_SELF_MESSAGE if self_target else OWNER_PROTECTED_MESSAGE,
    )


async def _lock_ownership(db: AsyncSession, org_id: uuid.UUID) -> None:
    """Hold the org row (``FOR NO KEY UPDATE``, to the caller's commit) while a
    removal decides on the owner, so a transfer (which takes it ``FOR UPDATE``)
    cannot make the person being removed the owner in between. The same lock
    the last-admin guard takes (``admin_lockout.lock_admin_set``)."""
    from app.services.admin_lockout import lock_admin_set

    await lock_admin_set(db, org_id)


async def lock_ownership(db: AsyncSession, org_id: uuid.UUID) -> None:
    """Public form of :func:`_lock_ownership`, for a write that decides on the
    owner without removing them (the owner's own account fields)."""
    await _lock_ownership(db, org_id)


def account_protected_detail() -> dict:
    """The coded ``409`` for another member changing the owner's sign-in
    address, resetting their password or ending their sessions (§703: the
    owner's account is the owner's alone, or a takeover of it would carry
    the ownership)."""
    return coded_refusal(WORKSPACE_OWNER_ACCOUNT_PROTECTED, OWNER_ACCOUNT_PROTECTED_MESSAGE)


async def owner_membership_id(db: AsyncSession, org_id: uuid.UUID) -> uuid.UUID | None:
    return (
        await db.execute(select(Organization.owner_membership_id).where(Organization.id == org_id))
    ).scalar_one_or_none()


async def owner_user_id(db: AsyncSession, org_id: uuid.UUID) -> uuid.UUID | None:
    """The account that owns ``org_id``, or None when it has no owner."""
    return (
        await db.execute(
            select(Membership.user_id)
            .join(Organization, Organization.owner_membership_id == Membership.id)
            .where(Organization.id == org_id, Membership.organization_id == org_id)
        )
    ).scalar_one_or_none()


async def active_owner_account(db: AsyncSession, org: Organization):
    """The owner's account (a ``User``) when the owner's membership and
    account are both active, the only case in which they can restore admin
    access; otherwise None. Named in the no-admin notice and emails."""
    from app.models.user import User

    if org.owner_membership_id is None:
        return None
    return (
        await db.execute(
            select(User)
            .join(Membership, Membership.user_id == User.id)
            .where(
                Membership.id == org.owner_membership_id,
                Membership.organization_id == org.id,
                Membership.is_active.is_(True),
                User.is_active.is_(True),
            )
        )
    ).scalar_one_or_none()


async def owner_named_by(db: AsyncSession, org_id: uuid.UUID) -> str | None:
    """The partner that named ``org_id``'s owner, while the owner has not
    confirmed the workspace is theirs (the roster's "Owner named by"); None
    once confirmed, with no owner, in a workspace no partner created or
    manages, or for an owner who got there by an ownership claim."""
    from app.models.owner_claim import OUTCOME_CLAIMED, OwnerClaim

    org = (
        await db.execute(
            select(
                Organization.owner_membership_id,
                Organization.owner_confirmed_at,
                Organization.provisioned_by_org_id,
                Organization.parent_org_id,
            ).where(Organization.id == org_id)
        )
    ).first()
    if org is None or org.owner_membership_id is None or org.owner_confirmed_at is not None:
        return None
    partner_id = org.provisioned_by_org_id or org.parent_org_id
    if partner_id is None:
        return None
    claimed = (
        await db.execute(
            select(OwnerClaim.id)
            .where(
                OwnerClaim.organization_id == org_id,
                OwnerClaim.outcome == OUTCOME_CLAIMED,
                OwnerClaim.claimant_membership_id == org.owner_membership_id,
            )
            .limit(1)
        )
    ).first()
    if claimed is not None:
        return None
    return (
        await db.execute(select(Organization.name).where(Organization.id == partner_id))
    ).scalar_one_or_none()


async def is_owner(db: AsyncSession, org_id: uuid.UUID, user_id: uuid.UUID) -> bool:
    return (await owner_user_id(db, org_id)) == user_id


async def owned_workspace_ids(db: AsyncSession, user_id: uuid.UUID) -> list[uuid.UUID]:
    """Every workspace ``user_id`` owns (through any of its memberships)."""
    return list(
        (
            await db.execute(
                select(Organization.id)
                .join(Membership, Membership.id == Organization.owner_membership_id)
                .where(
                    Membership.user_id == user_id,
                    Membership.organization_id == Organization.id,
                )
            )
        )
        .scalars()
        .all()
    )


async def new_homes(
    db: AsyncSession, org_id: uuid.UUID, user_ids: Collection[uuid.UUID]
) -> dict[uuid.UUID, uuid.UUID]:
    """The workspace each of ``user_ids`` whose home is ``org_id`` is re-homed
    to if their membership here is deleted, by account: the re-homing's foreign
    key locks those rows, so they are held with the rest (decisions §872). An
    account that keeps its home, or has nowhere else, is not in it."""
    from app.services.memberships import home_after_leaving

    leaving = await db.execute(
        select(User, Membership)
        .join(Membership, Membership.user_id == User.id)
        .where(User.id.in_(user_ids), Membership.organization_id == org_id)
        .order_by(User.id)
    )
    homes = {user.id: await home_after_leaving(db, user, row) for user, row in leaving.all()}
    return {user_id: home for user_id, home in homes.items() if home is not None}


async def guard_owner(
    db: AsyncSession,
    org_id: uuid.UUID,
    *,
    target_user_id: uuid.UUID,
    actor_user_id: uuid.UUID | None,
    ends_membership: bool,
    drops_admin: bool,
    workspaces_held: bool = False,
) -> None:
    """Raise :class:`WorkspaceOwnerProtected` when this write would end the
    owner's membership (delete, deactivation, leave), or take the owner's
    ``admin`` role away by anyone but the owner. The owner dropping their own
    admin role passes (the last-admin guard still applies).

    Nobody else may take the owner's ``admin`` role, an independent admin
    included (decisions §703: the provisional money-path 1(b) was reverted).
    Recovery refuses while an independent admin exists, so an owner demoted
    by one would be locked out; a rogue owner is answered by the ownership
    claim instead, and a backed claim cannot be cancelled (§709).

    While a BACKED claim runs, its claimant and co-signers are protected the
    same way from anyone but themselves (:class:`ClaimPartyProtected`,
    §709): the owner cannot remove the people whose evidence the claim is.

    A write that ends the membership locks here every workspace row it will
    need, the partner's clients' included (``services/workspace_locks``,
    decisions §872), unless the caller already holds them
    (``workspaces_held``: a leave or an erasure, which needs others too)."""
    if not ends_membership and not drops_admin:
        return
    if ends_membership and not workspaces_held:
        ids = [target_user_id]
        homes = await new_homes(db, org_id, ids)
        await hold_workspaces(db, org_id, leaving=ids, also=homes.values())
    else:
        await _lock_ownership(db, org_id)
    self_target = actor_user_id == target_user_id
    if await is_owner(db, org_id, target_user_id):
        if ends_membership:
            raise WorkspaceOwnerProtected(self_target=self_target)
        if not self_target:
            raise WorkspaceOwnerProtected()
        return
    if not self_target:
        from app.services.owner_claims import backed_claim_party_ids

        if target_user_id in await backed_claim_party_ids(db, org_id):
            raise ClaimPartyProtected()


async def is_claim_party(db: AsyncSession, org_id: uuid.UUID, user_id: uuid.UUID) -> bool:
    """Whether ``user_id`` is the claimant or a co-signer of ``org_id``'s open
    BACKED ownership claim (decisions §709). Their sign-in address and
    password are theirs alone while it runs, as the owner's are: a takeover
    of the claimant's account would withdraw the claim."""
    from app.services.owner_claims import backed_claim_party_ids

    return user_id in await backed_claim_party_ids(db, org_id)


async def guard_owner_not_in(
    db: AsyncSession,
    org_id: uuid.UUID,
    user_ids: Iterable[uuid.UUID],
    *,
    ends_membership: bool = True,
    exclusive: bool = False,
) -> None:
    """Refuse a write that removes every one of ``user_ids`` when the owner is
    among them (a batch, an IdP group change): the whole write is refused.
    ``ends_membership`` as in :func:`guard_owner`; a group change only takes a
    role. ``exclusive`` as in ``workspace_locks.hold_workspaces``."""
    ids = set(user_ids)
    if not ids:
        return
    if ends_membership:
        homes = await new_homes(db, org_id, ids)
        await hold_workspaces(db, org_id, leaving=ids, also=homes.values(), exclusive=exclusive)
    else:
        await _lock_ownership(db, org_id)
    owner = await owner_user_id(db, org_id)
    if owner is not None and owner in ids:
        raise WorkspaceOwnerProtected()
    from app.services.owner_claims import backed_claim_party_ids

    if ids & await backed_claim_party_ids(db, org_id):
        raise ClaimPartyProtected()


async def refuse_if_owns_any(db: AsyncSession, user_id: uuid.UUID) -> None:
    """An account that owns a workspace is not deleted or erased: ownership is
    transferred first."""
    if await owned_workspace_ids(db, user_id):
        raise WorkspaceOwnerProtected()


def set_owner(org: Organization, membership_id: uuid.UUID | None, *, confirmed: bool) -> None:
    """The one writer of ``owner_membership_id`` (and of
    ``owner_confirmed_at`` with it). ``confirmed``: the ownership's source is
    the client itself (signup, the CLI, a transfer by a confirmed owner, a
    claim, the operator), so the owner is an independent root at once;
    otherwise (a partner named them) only after they confirm it
    (:func:`confirm_owner`). The caller holds the org row lock
    (``tenant.lock_organization``) and writes the audit row."""
    org.owner_membership_id = membership_id
    org.owner_confirmed_at = datetime.now(UTC) if confirmed and membership_id else None


def confirm_owner(org: Organization) -> None:
    """The owner confirmed, with their account step-up, that the workspace is
    theirs (``POST /api/organization/owner/confirm``)."""
    org.owner_confirmed_at = datetime.now(UTC)


# --- partner handover -------------------------------------------------------


def handover_pending_for(org: Organization, email: str | None) -> bool:
    """Whether ``org`` is waiting for ``email`` to join as its owner."""
    return bool(
        org.owner_handover_email
        and email
        and normalize_email(org.owner_handover_email) == normalize_email(email)
    )


def owner_nameable_by_partner(child: Organization) -> bool:
    """Whether the partner holding ``child`` may name its owner: it created
    the workspace and holds it through that (not by a later link code), and
    the workspace has no owner and no owner invitation waiting (decisions
    §703, Owner model). The caller has already scoped ``child`` to its
    partner (``parent_org_id``)."""
    return bool(
        child.partner_link_via == "provision"
        and child.provisioned_by_org_id is not None
        and child.provisioned_by_org_id == child.parent_org_id
        and child.owner_membership_id is None
        and not child.owner_handover_email
    )


#: Why a workspace with no active owner has none (:func:`missing_owner_state`),
#: so nothing says an owner "has not joined yet" when nobody was named.
OWNER_STATE_PENDING = "pending"
OWNER_STATE_PARTNER_CAN_NAME = "partner_can_name"
OWNER_STATE_NONE = "none"


def missing_owner_state(org: Organization) -> str:
    """For a workspace with no active owner: ``pending`` while a named client
    owner's invitation waits, ``partner_can_name`` when its partner may name
    one (:func:`owner_nameable_by_partner`), else ``none`` (support, or an
    independent admin's claim, is the way on)."""
    if org.owner_handover_email:
        return OWNER_STATE_PENDING
    if org.parent_org_id is not None and owner_nameable_by_partner(org):
        return OWNER_STATE_PARTNER_CAN_NAME
    return OWNER_STATE_NONE


def begin_handover(org: Organization, email: str) -> None:
    """The partner named ``email`` as the client's owner: the handover waits
    for them, dated now (``owner_handover_sent_at``, what ages it toward
    stale for a claim, §703)."""
    org.owner_handover_email = normalize_email(email)
    note_handover_sent(org)


def note_handover_sent(org: Organization) -> None:
    """The handover's owner invitation was (re-)sent: restart its clock.
    Nothing else moves it, so revoking or erasing an invitation cannot."""
    from datetime import UTC, datetime

    org.owner_handover_sent_at = datetime.now(UTC)


def clear_handover(org: Organization) -> None:
    """The handover is over (the owner joined, another owner was set, or the
    workspace's own people ended it): nothing waits any more."""
    org.owner_handover_email = None
    org.owner_handover_sent_at = None


def end_handover(org: Organization) -> None:
    """A detached workspace's own people withdrew or re-addressed the owner
    invitation its partner sent (§703, money-path review M1a): nobody becomes
    owner by it. The caller holds the org row lock."""
    clear_handover(org)


async def handover_invitation_pending(db: AsyncSession, invitation) -> bool:
    """Whether ``invitation`` is the live owner invitation of a handover its
    workspace still waits for: it is never withdrawn, moved to another
    address, deactivated or given other roles (``409
    workspace_owner_invitation_protected``, decisions §1003), only re-sent,
    so the handover cannot be lost."""
    if not getattr(invitation, "makes_owner", False):
        return False
    return await handover_waits_for(db, invitation.organization_id, invitation.email)


async def handover_waits_for(db: AsyncSession, org_id: uuid.UUID, email: str) -> bool:
    """:func:`handover_pending_for`, read from the database now: a new
    invitation for this address would replace the owner's and carry
    ``makes_owner`` with it (``membership_invitations.issue``)."""
    waiting = (
        await db.execute(select(Organization.owner_handover_email).where(Organization.id == org_id))
    ).scalar_one_or_none()
    return bool(waiting) and normalize_email(waiting) == normalize_email(email)


def invitation_protected_detail() -> dict:
    return coded_refusal(WORKSPACE_OWNER_INVITATION_PROTECTED, INVITATION_PROTECTED_MESSAGE)


def handover_pending_detail() -> dict:
    return coded_refusal(WORKSPACE_OWNER_HANDOVER_PENDING, HANDOVER_PENDING_MESSAGE)


async def _is_partner_path(db: AsyncSession, membership_id: uuid.UUID) -> bool:
    """Whether the membership is partner-held: an accepted partner invitation
    made it and it has not been ended since (how the provisioning staffer's
    interim membership is marked, ``api/partner._begin_owner_handover``)."""
    from app.models.membership_invitation import MembershipInvitation, live_partner_tie

    row = (
        await db.execute(
            select(Membership.organization_id, Membership.user_id).where(
                Membership.id == membership_id
            )
        )
    ).first()
    if row is None:
        return False
    return (
        await db.execute(
            select(MembershipInvitation.id)
            .where(
                MembershipInvitation.organization_id == row.organization_id,
                MembershipInvitation.accepted_user_id == row.user_id,
                live_partner_tie(),
            )
            .limit(1)
        )
    ).first() is not None


async def is_interim_owner(db: AsyncSession, org: Organization) -> bool:
    """Whether ``org``'s owner is an INTERIM one: a handover is pending and the
    owner is partner-held (the provisioning staffer). Only that owner yields
    to the client, or leaves with the partner."""
    if not org.owner_handover_email or org.owner_membership_id is None:
        return False
    return await _is_partner_path(db, org.owner_membership_id)


@dataclass
class Handover:
    from_membership_id: uuid.UUID | None
    to_membership_id: uuid.UUID


async def complete_handover(
    db: AsyncSession, org: Organization, invitation, membership: Membership
) -> Handover | None:
    """On acceptance of a ``makes_owner`` invitation whose address the org is
    still waiting for: ownership moves to that membership and the handover
    ends, but only from no owner (the interim owner yielded) or from the
    interim owner; any other owner stays. The caller holds the org row lock
    (acceptance takes it for a ``makes_owner`` invitation) and audits
    ``workspace.owner_handed_over``."""
    if not getattr(invitation, "makes_owner", False):
        return None
    if not handover_pending_for(org, invitation.email):
        return None
    if org.owner_membership_id is not None and not await is_interim_owner(db, org):
        return None
    if membership.roles_held_at is not None:
        # An existing member whose money roles are HELD (a partner staffer who
        # left added them): an owner's roles are never held, and the partner's
        # naming is not the client's confirmation, so ownership does not move
        # and the handover stays pending until the client confirms the person
        # and the partner sends the link again (decisions §703).
        return None
    previous = org.owner_membership_id
    # The partner named this person: they confirm it themselves (§703).
    set_owner(org, membership.id, confirmed=False)
    clear_handover(org)
    return Handover(from_membership_id=previous, to_membership_id=membership.id)


@dataclass
class OwnerSplit:
    """``ending`` with the owners taken out, for the partner mechanisms."""

    ending: list[Membership]
    kept_owner: list[Membership]
    yielded: list[Membership]


async def split_owner_memberships(
    db: AsyncSession, ending: list[Membership], *, apply: bool = True
) -> OwnerSplit:
    """Partner offboarding and detach end a PARTNER-HELD owner's membership
    like any staffer's, and ownership yields to NULL, so a firm's leaver keeps
    nothing: the INTERIM owner of a pending handover (the client's acceptance
    still makes the client owner), and a staffer the client made owner by a
    transfer (an independent admin claims it back; money-path review M1b).
    An owner whose membership is not partner-held is kept (``kept_owner``).

    With ``apply`` (the default) it locks each affected workspace's row (``FOR
    UPDATE``), as every other ownership write does, and makes the yield;
    without it, it only reads (the detach preview)."""
    from app.tenant import lock_organization

    if not ending:
        return OwnerSplit([], [], [])
    by_id = {m.id: m for m in ending}
    # Locked in id order, as every multi-workspace lock here is taken, so two
    # partner mechanisms over overlapping children cannot wait on each other.
    owned = (
        await db.execute(
            select(Organization)
            .where(Organization.owner_membership_id.in_(list(by_id)))
            .order_by(Organization.id)
        )
    ).scalars()
    kept: list[Membership] = []
    yielded: list[Membership] = []
    for org in list(owned):
        if apply:
            org = await lock_organization(db, org)
        membership = by_id.get(org.owner_membership_id)
        if membership is None:  # changed under the lock
            continue
        # Any partner-held owner yields: the interim owner of a pending
        # handover, and a staffer the client made owner by transfer (§703,
        # money-path review M1b): a firm's leaver keeps nothing, and an
        # independent admin claims ownership back.
        if await _is_partner_path(db, membership.id):
            if apply:
                set_owner(org, None, confirmed=False)
            yielded.append(membership)
        else:
            kept.append(membership)
    kept_ids = {m.id for m in kept}
    return OwnerSplit(
        ending=[m for m in ending if m.id not in kept_ids], kept_owner=kept, yielded=yielded
    )


# --- self-service admin recovery --------------------------------------------
#
# The owner of a workspace with no active admin restores their own admin
# access: the account's step-up, then a single-use link mailed to the account's
# own address (both: the session alone is not the account, and the inbox alone
# is not the session). The token lives in Redis keyed by its SHA-256, bound to
# the workspace and the owner membership, for RECOVERY_TTL_SECONDS, and is
# spent by GETDEL.
#
# One live token per (workspace, owner membership): a pointer key names the
# hash of the latest one, a new request replaces it (and drops the earlier
# token), and a redeem whose hash is not the pointer's is refused, so even two
# requests at once leave one usable link.

RECOVERY_TTL_SECONDS = 30 * 60
_RECOVERY_PREFIX = "owner:recovery:"
_RECOVERY_LIVE_PREFIX = "owner:recovery:live:"


def _recovery_hash(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def _recovery_key(token: str) -> str:
    return _RECOVERY_PREFIX + _recovery_hash(token)


def _live_key(org_id: uuid.UUID | str, membership_id: uuid.UUID | str) -> str:
    return f"{_RECOVERY_LIVE_PREFIX}{org_id}:{membership_id}"


def _text(raw) -> str | None:
    if raw is None:
        return None
    return raw.decode("utf-8") if isinstance(raw, bytes) else str(raw)


async def mint_recovery_token(org_id: uuid.UUID, membership_id: uuid.UUID) -> tuple[str, datetime]:
    """A fresh single-use recovery token and when it expires. Any earlier
    token for this workspace's owner stops working."""
    from app.redis import get_redis

    token = secrets.token_urlsafe(32)
    digest = _recovery_hash(token)
    r = await get_redis()
    live = _live_key(org_id, membership_id)
    previous = _text(await r.get(live))
    await r.setex(
        _RECOVERY_PREFIX + digest,
        RECOVERY_TTL_SECONDS,
        json.dumps({"org": str(org_id), "membership": str(membership_id)}),
    )
    await r.setex(live, RECOVERY_TTL_SECONDS, digest)
    if previous and previous != digest:
        await r.delete(_RECOVERY_PREFIX + previous)
    return token, datetime.now(UTC) + timedelta(seconds=RECOVERY_TTL_SECONDS)


async def discard_recovery_token(token: str) -> None:
    from app.redis import get_redis

    r = await get_redis()
    raw = await r.getdel(_recovery_key(token))
    if raw is None:
        return
    try:
        data = json.loads(raw)
        live = _live_key(data["org"], data["membership"])
    except (ValueError, KeyError, TypeError):
        return
    if _text(await r.get(live)) == _recovery_hash(token):
        await r.delete(live)


async def redeem_recovery_token(token: str) -> tuple[uuid.UUID, uuid.UUID] | None:
    """Spend ``token`` (GETDEL); the workspace and owner membership it was
    minted for, or None for an unknown, used or expired one."""
    from app.redis import get_redis

    if not token:
        return None
    r = await get_redis()
    raw = await r.getdel(_recovery_key(token))
    if raw is None:
        return None
    try:
        data = json.loads(raw)
        org_id, membership_id = uuid.UUID(data["org"]), uuid.UUID(data["membership"])
    except (ValueError, KeyError, TypeError):
        return None
    # Only the latest token for this owner is usable.
    live = _live_key(org_id, membership_id)
    if _text(await r.get(live)) != _recovery_hash(token):
        return None
    await r.delete(live)
    return org_id, membership_id


def recovery_url(base: str, token: str) -> str:
    return f"{base}/owner-recovery?token={quote(token)}"


def recovery_email(*, to: str, full_name: str, org_name: str, link: str):
    from app.services.email_adapters.base import EmailMessage
    from app.services.email_text import name_for_email

    full_name = name_for_email(full_name, fallback="there")
    org_name = name_for_email(org_name, fallback="your workspace")

    minutes = RECOVERY_TTL_SECONDS // 60
    return EmailMessage(
        to=to,
        subject=f"Restore your admin access to {org_name}",
        body_text=(
            f"Hi {full_name},\n\n"
            f"You asked to restore your admin access to {org_name}, which you own and "
            "which has no admin at the moment. Open this link while signed in to "
            f"{org_name} to confirm:\n\n  {link}\n\n"
            f"The link works once and expires in {minutes} minutes. If you did not ask "
            "for this, ignore this email and nothing changes; consider changing your "
            "password.\n"
        ),
        links=(link,),
        preheader="Confirm to restore your admin access.",
    )


def admin_recovered_email(
    *, to: str, full_name: str, org_name: str, owner_name: str, for_partner: bool
):
    from app.services.email_adapters.base import EmailMessage
    from app.services.email_text import name_for_email

    full_name = name_for_email(full_name, fallback="there")
    org_name = name_for_email(org_name, fallback="the workspace")
    owner_name = name_for_email(owner_name, fallback="The owner")

    where = f"{org_name}, a workspace your firm manages," if for_partner else org_name
    return EmailMessage(
        to=to,
        subject=f"{org_name}'s owner restored their admin access",
        body_text=(
            f"Hi {full_name},\n\n"
            f"{owner_name}, who owns {where}, has restored their own admin access to it. "
            "It had no admin before. Nothing else changed.\n\n"
            "If you did not expect this, check the workspace's audit log.\n"
        ),
    )


async def notify_admin_recovered(org_id: uuid.UUID, owner_user_id: uuid.UUID) -> int:
    """After the commit, best-effort: tell the workspace's other members who
    manage users, and its managing partner's admins, that the owner restored
    their admin access. How many were sent."""
    import logging

    from app.database import control_session_factory
    from app.models.user import User
    from app.services.email_adapters import get_email_adapter
    from app.services.partner_staff import _holds_admin, _user_managers

    logger = logging.getLogger(__name__)
    sent = 0
    try:
        async with control_session_factory() as db:
            org = await db.get(Organization, org_id)
            owner = await db.get(User, owner_user_id)
            if org is None or owner is None:
                return 0
            recipients: list[tuple[User, bool]] = [
                (u, False) for u in await _user_managers(db, org_id) if u.id != owner_user_id
            ]
            if org.parent_org_id is not None:
                recipients += [
                    (u, True)
                    for u in await _user_managers(db, org.parent_org_id)
                    if u.id != owner_user_id and await _holds_admin(db, u.id, org.parent_org_id)
                ]
            for user, for_partner in recipients:
                try:
                    await get_email_adapter().send(
                        admin_recovered_email(
                            to=user.email,
                            full_name=user.full_name,
                            org_name=org.name,
                            owner_name=owner.full_name,
                            for_partner=for_partner,
                        )
                    )
                    sent += 1
                except Exception as exc:  # noqa: BLE001 — a notice never undoes the grant
                    logger.error(
                        "Admin-recovered notice failed (user=%s): %s", user.id, type(exc).__name__
                    )
    except Exception:  # noqa: BLE001 — best-effort after the commit
        logger.exception("Admin-recovered notices failed")
    return sent


# --- the operator ---------------------------------------------------------


class OperatorOwnerRefused(Exception):
    """The operator's owner change cannot be made (the message says why)."""


async def set_owner_by_operator(
    db: AsyncSession,
    org: Organization,
    email: str,
    reason: str,
    *,
    force_dependent: str | None = None,
):
    """``scripts/set_workspace_owner.py``: make the ACTIVE member of ``org``
    with that address its owner, end any pending handover, and record
    ``workspace.owner_set_by_operator`` in the workspace's trail first (actor
    NULL). The caller commits. Returns ``(from_user_id, to_user_id)``.

    A target whose access comes from a partner (partner-path) or whose admin
    role a partner's people gave them (a dependent admin,
    ``services/admin_independence``) is refused unless ``force_dependent``
    gives the reason the operator chose them anyway (it is recorded): such an
    owner would be one nothing on the client's side can remove. The operator
    has verified the person, so the owner is confirmed (a partner-path one
    still never counts as independent)."""
    from app.models.user import User
    from app.services.admin_independence import partner_path_user_ids, user_is_independent
    from app.services.audit_dispatch import record_auth_audit_or_raise
    from app.tenant import lock_organization
    from app.utils.emails import email_matches

    if not reason or not reason.strip():
        raise OperatorOwnerRefused("A --reason is required.")
    if force_dependent is not None and not force_dependent.strip():
        raise OperatorOwnerRefused("--force-dependent needs a reason.")
    org = await lock_organization(db, org)
    row = (
        await db.execute(
            select(Membership, User)
            .join(User, User.id == Membership.user_id)
            .where(
                Membership.organization_id == org.id,
                email_matches(User.email, normalize_email(email)),
            )
        )
    ).first()
    if row is None:
        raise OperatorOwnerRefused("That address is not a member of this workspace.")
    membership, user = row
    if not (membership.is_active and user.is_active):
        raise OperatorOwnerRefused("That member is not active in this workspace.")
    partner_path = user.id in await partner_path_user_ids(db, org.id)
    from app.api.deps import ROLE_ADMIN
    from app.models.user import Role, UserRole

    # The RAW grant, deliberately not `admin_independence.admin_in_force`: the
    # question is whether a partner's people gave this person the admin role,
    # and a HELD admin grant is still that grant (held because the partner
    # staffer who added them left). Counting it refuses more, never less.
    holds_admin = (
        await db.execute(
            select(UserRole.role_id)
            .join(Role, Role.id == UserRole.role_id)
            .where(
                UserRole.membership_id == membership.id,
                Role.name == ROLE_ADMIN,
                Role.organization_id.is_(None),
            )
        )
    ).first() is not None
    dependent_admin = holds_admin and not await user_is_independent(db, org.id, user.id)
    held = membership.roles_held_at is not None
    standing = (
        "partner_path"
        if partner_path
        else "dependent_admin"
        if dependent_admin
        else "roles_held"
        if held
        else None
    )
    if standing is not None and force_dependent is None:
        why = (
            "their membership came through a partner"
            if partner_path
            else "a partner's people gave them their admin role, and nobody on the "
            "client's side has confirmed them"
            if dependent_admin
            else "their roles are on hold until someone on the client's side confirms them"
        )
        raise OperatorOwnerRefused(
            f"Refused: {why}, so as owner nothing on the client's side could remove "
            "them. Verify them with the client and re-run with "
            '--force-dependent "<why this person>" to set them anyway.'
        )
    from_user_id = await owner_user_id(db, org.id)
    details = {
        "from_user_id": str(from_user_id) if from_user_id else None,
        "to_user_id": str(user.id),
        "reason": reason.strip(),
    }
    if standing is not None:
        details["target_standing"] = standing
        details["force_dependent"] = force_dependent.strip()
    if held:
        # The owner's roles are never held (decisions §703): the operator has
        # verified the person (and said why with --force-dependent), so the
        # hold ends with the ownership, recorded here.
        details["held_roles_released"] = True
    await record_auth_audit_or_raise(
        organization_id=org.id,
        actor_id=None,
        action="workspace.owner_set_by_operator",
        entity_type="organization",
        entity_id=org.id,
        details=details,
    )
    if held:
        from app.services.partner_staff import release_held_roles

        release_held_roles(membership, released_by_id=None)
    set_owner(org, membership.id, confirmed=True)
    clear_handover(org)
    await db.flush()
    return from_user_id, user.id

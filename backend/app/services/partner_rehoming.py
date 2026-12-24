"""Making a partner's former staffer the workspace's own (decisions §949).

Whoever joined a client workspace through a partner's invitation stays
partner-path there (``admin_independence.partner_path_user_ids``) after they
leave the partner: never an admin of the workspace's own, never confirmable.
When the client then hires them, its OWNER re-homes them: from then they count
as any member the client added.

Who may, and when, is this module's; ``api/workspace_rehome`` gives it an HTTP
shape.

* Only the owner-root (``admin_independence.owner_is_root``): not another
  admin, however independent, and not an owner a partner named who has not
  confirmed, nor an interim one.
* Only once the person's tie to the workspace's partner is over
  (:func:`_tied_to_partner`), read from what is true now rather than from the
  invitation's own "ended" stamp: that says how a membership ended, not where
  the person works. A workspace no partner manages has no such tie.
* It vouches for the person, not for what a partner's people gave them. Their
  ``admin`` grant keeps its source, so an admin still needs the ordinary
  confirmation, and a setting suspended because of them stays suspended.

The mark is ``membership_invitations.rehomed_at``. It ends by itself when the
person and the workspace's partner come together again
(``models/membership_invitation``).
"""

from __future__ import annotations

import uuid
from collections.abc import Collection
from dataclasses import dataclass

from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.membership import Membership
from app.models.membership_invitation import INVITATION_VIA_PARTNER, MembershipInvitation
from app.models.organization import Organization
from app.models.user import User
from app.services import admin_independence, owner_claims, workspace_owner
from app.services.partner_staff import ENDED_BY_PARTNER
from app.tenant import lock_organization

#: Coded refusals (``frontend/src/lib/api/codedRefusals.ts`` maps them).
REHOME_OWNER_UNCONFIRMED = "rehome_owner_unconfirmed"
REHOME_OWNER_UNCONFIRMED_MESSAGE = (
    "Only an owner who has confirmed that this workspace is theirs can do this. If a "
    "partner named you as its owner, confirm your ownership first."
)
REHOME_NOT_PARTNER_MEMBER = "rehome_not_partner_member"
REHOME_NOT_PARTNER_MEMBER_MESSAGE = (
    "This person already counts as one of the workspace's own people."
)
REHOME_PARTNER_NOT_ENDED = "rehome_partner_not_ended"
REHOME_PARTNER_NOT_ENDED_MESSAGE = (
    "This person still works for the partner that manages this workspace. They can become "
    "the workspace's own once the partner has removed them from its team, or once this "
    "workspace is no longer linked to the partner."
)
REHOME_OWNERSHIP_CLAIMED = "rehome_ownership_claimed"
REHOME_OWNERSHIP_CLAIMED_MESSAGE = (
    "A backed claim to this workspace's ownership is open. This can be done once the claim "
    "has ended."
)


@dataclass
class RehomeRefused(Exception):
    status_code: int
    code: str
    message: str


async def _tied_to_partner(
    db: AsyncSession, org: Organization, user_ids: Collection[uuid.UUID]
) -> set[uuid.UUID]:
    """Which of ``user_ids`` still work for the partner that manages ``org``:
    an active member of the partner's own workspace, or active in another of
    its clients through its invitation, not ended since. The second is someone
    the partner no longer lists but who still does its work."""
    partner_id = org.parent_org_id
    if partner_id is None or not user_ids:
        return set()
    staff = select(Membership.user_id).where(
        Membership.organization_id == partner_id,
        Membership.user_id.in_(user_ids),
        Membership.is_active.is_(True),
    )
    in_other_clients = (
        select(Membership.user_id)
        .join(Organization, Organization.id == Membership.organization_id)
        .join(
            MembershipInvitation,
            (MembershipInvitation.organization_id == Membership.organization_id)
            & (MembershipInvitation.accepted_user_id == Membership.user_id),
        )
        .where(
            Membership.user_id.in_(user_ids),
            Membership.is_active.is_(True),
            Organization.id != org.id,
            Organization.parent_org_id == partner_id,
            MembershipInvitation.via == INVITATION_VIA_PARTNER,
            MembershipInvitation.partner_org_id == partner_id,
            MembershipInvitation.accepted_at.is_not(None),
            MembershipInvitation.membership_ended_at.is_(None),
        )
    )
    return set((await db.execute(staff.union(in_other_clients))).scalars())


async def offered_to(db: AsyncSession, org_id: uuid.UUID, caller: User) -> set[uuid.UUID]:
    """The active members of ``org_id`` whom ``caller`` could re-home now (the
    roster's ``can_rehome``): nobody, unless they are its owner-root."""
    membership = getattr(caller, "membership", None)
    org = await db.get(Organization, org_id)
    if org is None or membership is None or org.owner_membership_id != membership.id:
        return set()
    brought_in = await admin_independence.partner_path_user_ids(db, org_id)
    if not brought_in or not await admin_independence.owner_is_root(db, org_id):
        return set()
    active = select(Membership.user_id).where(
        Membership.organization_id == org_id,
        Membership.user_id.in_(brought_in),
        Membership.is_active.is_(True),
    )
    here = set((await db.execute(active)).scalars())
    return here - await _tied_to_partner(db, org, here)


async def check(
    db: AsyncSession, org: Organization, *, caller_membership_id: uuid.UUID, user_id: uuid.UUID
) -> None:
    """Raise :class:`RehomeRefused` unless the caller may re-home ``user_id``
    now. Asked before the step-up, and again under :func:`hold`."""
    if org.owner_membership_id is None or org.owner_membership_id != caller_membership_id:
        raise RehomeRefused(
            403, workspace_owner.WORKSPACE_OWNER_ONLY, workspace_owner.OWNER_ONLY_MESSAGE
        )
    if not await admin_independence.owner_is_root(db, org.id):
        raise RehomeRefused(403, REHOME_OWNER_UNCONFIRMED, REHOME_OWNER_UNCONFIRMED_MESSAGE)
    # While evidence says this owner has left, whom they vouch for is in
    # question too: the same rule as a transfer (§709).
    claim = await owner_claims.open_claim(db, org.id)
    if claim is not None and claim.backing is not None:
        raise RehomeRefused(409, REHOME_OWNERSHIP_CLAIMED, REHOME_OWNERSHIP_CLAIMED_MESSAGE)
    member = select(Membership.id).where(
        Membership.organization_id == org.id,
        Membership.user_id == user_id,
        Membership.is_active.is_(True),
        select(User.id)
        .where(User.id == user_id, User.is_active.is_(True), User.erased_at.is_(None))
        .exists(),
    )
    if (await db.execute(member)).first() is None:
        raise RehomeRefused(404, "member_not_found", "Member not found.")
    if await _tied_to_partner(db, org, {user_id}):
        raise RehomeRefused(409, REHOME_PARTNER_NOT_ENDED, REHOME_PARTNER_NOT_ENDED_MESSAGE)
    if user_id not in await admin_independence.partner_path_user_ids(db, org.id):
        raise RehomeRefused(409, REHOME_NOT_PARTNER_MEMBER, REHOME_NOT_PARTNER_MEMBER_MESSAGE)


async def hold(
    db: AsyncSession, org: Organization, *, caller_id: uuid.UUID, user_id: uuid.UUID
) -> Organization:
    """Lock what :func:`check` reads, in the shared order, until ``db``
    commits: the two accounts by id, the workspace, then the person's
    memberships.

    The account stops them joining the partner, the workspace's row a link to
    one or a transfer, and their membership rows a reactivation at the partner
    or in another of its clients, which takes no other lock."""
    for account_id in sorted({caller_id, user_id}):
        shared = account_id != user_id
        await db.execute(
            select(User.id)
            .where(User.id == account_id)
            .with_for_update(read=shared, key_share=shared)
        )
    held = await lock_organization(db, org)
    await db.execute(
        select(Membership.id)
        .where(Membership.user_id == user_id)
        .order_by(Membership.id)
        .with_for_update()
    )
    return held


async def rehome(db: AsyncSession, org_id: uuid.UUID, user_id: uuid.UUID) -> None:
    """Mark every partner invitation that brought ``user_id`` in. One whose
    membership was never stamped ended is stamped now, so the partner's
    offboarding or a detach no longer reaches it. In the caller's transaction,
    after :func:`hold` and :func:`check`."""
    mine = (
        MembershipInvitation.organization_id == org_id,
        MembershipInvitation.via == INVITATION_VIA_PARTNER,
        MembershipInvitation.accepted_at.is_not(None),
        MembershipInvitation.accepted_user_id == user_id,
    )
    await db.execute(
        update(MembershipInvitation)
        .where(*mine, MembershipInvitation.membership_ended_at.is_(None))
        .values(membership_ended_at=func.now(), membership_ended_by=ENDED_BY_PARTNER)
    )
    await db.execute(update(MembershipInvitation).where(*mine).values(rehomed_at=func.now()))

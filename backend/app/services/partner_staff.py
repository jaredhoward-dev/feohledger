"""A partner's staff in its child workspaces (#614 Phase 3, decisions §703).

A partner brings its own people into a child workspace through an invitation
(``POST /api/partner/children/{id}/members``); the membership that acceptance
writes is held BECAUSE the person is the partner's. So it ends when that
reason does, by one mechanism, wherever it happens:

* the partner detaches the child (``api/partner.detach_child``);
* the partner workspace removes or deactivates the person (admin delete, bulk
  delete, deactivation; a SCIM deprovision): a firm's leaver must not keep a
  CFO seat in a client's workspace (admin review B1, money-path review 2).

Ending is ``memberships.is_active = false`` in the child (kept on its roster,
so the child can reactivate someone it chooses to keep), the person's sessions
in that child revoked, the API keys and SCIM token they minted there revoked
(fraudster review M2), and a ``partner.members_ended`` row in the CHILD's
trail naming who, why, what was revoked, and any admins they added there. The
membership is found through the accepted partner invitation that created it
(``membership_invitations``: ``via = partner``, ``partner_org_id``,
``accepted_user_id``), stamped ``membership_ended_by = "partner"`` once ended.

When the CHILD ends such a membership itself (its admin removes or
deactivates the person, its SCIM deprovisions them), the source invitation is
stamped ``membership_ended_by = "workspace"``: the partner may not then bring
the person back by a new invitation (fraudster review L6); only the child can.
"""

from __future__ import annotations

import logging
import uuid
from collections.abc import Iterable
from dataclasses import dataclass, field

from sqlalchemy import func, select, tuple_, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import ROLE_ADMIN
from app.models.api_key import ApiKey
from app.models.membership import Membership
from app.models.membership_invitation import INVITATION_VIA_PARTNER, MembershipInvitation
from app.models.organization import Organization
from app.models.user import Role, User, UserRole

logger = logging.getLogger(__name__)

#: `partner.members_ended` reasons.
REASON_DETACHED = "partner_detached"
REASON_STAFF_REMOVED = "partner_staff_removed"

ENDED_BY_PARTNER = "partner"
ENDED_BY_WORKSPACE = "workspace"


@dataclass
class EndedMembership:
    child_id: uuid.UUID
    user_id: uuid.UUID
    email: str
    was_admin: bool
    revoked_api_key_ids: list[str] = field(default_factory=list)
    scim_token_revoked: bool = False


def _partner_joined(partner_id: uuid.UUID):
    return select(
        MembershipInvitation.organization_id, MembershipInvitation.accepted_user_id
    ).where(
        MembershipInvitation.partner_org_id == partner_id,
        MembershipInvitation.via == INVITATION_VIA_PARTNER,
        MembershipInvitation.accepted_at.is_not(None),
        MembershipInvitation.accepted_user_id.is_not(None),
        # Not one whose membership was already ended: if the workspace later
        # reactivated that person, they are its own member now.
        MembershipInvitation.membership_ended_at.is_(None),
    )


async def partner_path_memberships(
    db: AsyncSession,
    *,
    partner_id: uuid.UUID,
    child_id: uuid.UUID | None = None,
    user_ids: Iterable[uuid.UUID] | None = None,
) -> list[Membership]:
    """Active memberships, in this partner's children, that an accepted
    partner invitation created. Narrowed to one child and/or some people."""
    joined = _partner_joined(partner_id)
    if child_id is not None:
        joined = joined.where(MembershipInvitation.organization_id == child_id)
    ids = list(user_ids) if user_ids is not None else None
    if ids is not None:
        if not ids:
            return []
        joined = joined.where(MembershipInvitation.accepted_user_id.in_(ids))
    pairs = {(row[0], row[1]) for row in (await db.execute(joined)).all()}
    if not pairs:
        return []
    rows = (
        (
            await db.execute(
                select(Membership).where(
                    Membership.organization_id.in_({p[0] for p in pairs}),
                    Membership.user_id.in_({p[1] for p in pairs}),
                    Membership.is_active.is_(True),
                )
            )
        )
        .scalars()
        .all()
    )
    return [m for m in rows if (m.organization_id, m.user_id) in pairs]


async def _admin_membership_ids(db: AsyncSession, membership_ids: set) -> set:
    if not membership_ids:
        return set()
    return set(
        (
            await db.execute(
                select(UserRole.membership_id)
                .join(Role, Role.id == UserRole.role_id)
                .where(
                    UserRole.membership_id.in_(membership_ids),
                    Role.name == ROLE_ADMIN,
                    Role.organization_id.is_(None),
                )
            )
        )
        .scalars()
        .all()
    )


def _active_admins(org_id: uuid.UUID):
    return (
        select(Membership.id, Membership.user_id, Membership.invited_by_id)
        .join(User, User.id == Membership.user_id)
        .join(UserRole, UserRole.membership_id == Membership.id)
        .join(Role, Role.id == UserRole.role_id)
        .where(
            Membership.organization_id == org_id,
            Membership.is_active.is_(True),
            User.is_active.is_(True),
            Role.name == ROLE_ADMIN,
            Role.organization_id.is_(None),
        )
    )


async def admins_left(db: AsyncSession, org_id: uuid.UUID, *, excluding: set) -> bool:
    """Whether the workspace keeps an active admin once ``excluding`` ends."""
    stmt = _active_admins(org_id)
    if excluding:
        stmt = stmt.where(Membership.id.not_in(excluding))
    return (await db.execute(stmt.limit(1))).first() is not None


async def would_remove_last_admin(db: AsyncSession, child_id: uuid.UUID, ending) -> bool:
    """True only when ``ending`` holds an active admin of the child and no
    INDEPENDENT active admin would remain (admin review B5, fraudster M2).

    Independent: not one of ``ending``, and not an admin those people added to
    the child themselves (``memberships.invited_by_id``): an admin the
    partner's staff created on an address the partner controls is not the
    child's own way back in. A child with no admin to begin with, or whose
    ending members are all clerks, is not protected by refusing."""
    ids = {m.id for m in ending}
    if not await _admin_membership_ids(db, ids):
        return False
    staff = {m.user_id for m in ending}
    rows = (await db.execute(_active_admins(child_id))).all()
    return not any(r.id not in ids and r.invited_by_id not in staff for r in rows)


async def _admins_added_by(db: AsyncSession, child_id: uuid.UUID, staff: set) -> list[str]:
    rows = (await db.execute(_active_admins(child_id))).all()
    return sorted({str(r.user_id) for r in rows if r.invited_by_id in staff})


async def _revoke_footholds(db: AsyncSession, ended: list[EndedMembership]) -> None:
    """Revoke the API keys and the SCIM token each ended person minted in that
    child (fraudster review M2). Recorded on the ended entries."""
    from app.services.sso import set_scim_hash
    from app.tenant import lock_organization

    for e in ended:
        keys = (
            (
                await db.execute(
                    select(ApiKey).where(
                        ApiKey.organization_id == e.child_id,
                        ApiKey.created_by_id == e.user_id,
                        ApiKey.revoked_at.is_(None),
                    )
                )
            )
            .scalars()
            .all()
        )
        for key in keys:
            key.revoked_at = func.now()
            e.revoked_api_key_ids.append(str(key.id))
        child = await db.get(Organization, e.child_id)
        if child is not None and child.scim_token_minted_by_id == e.user_id:
            # A settings writer locks the row (re-read under the lock).
            child = await lock_organization(db, child)
            if child.scim_token_minted_by_id != e.user_id:
                continue
            set_scim_hash(child, None)
            child.scim_token_minted_by_id = None
            e.scim_token_revoked = True


async def end_memberships(
    db: AsyncSession, ending: list[Membership], *, ended_by: str = ENDED_BY_PARTNER
) -> list[EndedMembership]:
    """End ``ending`` (in the caller's transaction), revoke what those people
    minted there, and describe them for the audit rows and the session
    revoke that follow."""
    if not ending:
        return []
    await db.execute(
        update(MembershipInvitation)
        .where(
            MembershipInvitation.via == INVITATION_VIA_PARTNER,
            MembershipInvitation.membership_ended_at.is_(None),
            tuple_(MembershipInvitation.organization_id, MembershipInvitation.accepted_user_id).in_(
                [(m.organization_id, m.user_id) for m in ending]
            ),
        )
        .values(membership_ended_at=func.now(), membership_ended_by=ended_by)
    )
    admin_ids = await _admin_membership_ids(db, {m.id for m in ending})
    emails = dict(
        (
            await db.execute(
                select(User.id, User.email).where(User.id.in_({m.user_id for m in ending}))
            )
        ).all()
    )
    ended = []
    for m in ending:
        m.is_active = False
        ended.append(
            EndedMembership(
                child_id=m.organization_id,
                user_id=m.user_id,
                email=emails.get(m.user_id, ""),
                was_admin=m.id in admin_ids,
            )
        )
    await _revoke_footholds(db, ended)
    await db.flush()
    return ended


async def restore_partner_path(
    db: AsyncSession, *, organization_id: uuid.UUID, user_ids: Iterable[uuid.UUID]
) -> None:
    """The workspace reactivated these people: a membership a partner
    invitation created is partner-held again, so the partner's offboarding
    still ends it. A deactivate-then-reactivate never takes someone out of
    the partner's control (fraudster re-review N6)."""
    ids = list(user_ids)
    if not ids:
        return
    await db.execute(
        update(MembershipInvitation)
        .where(
            MembershipInvitation.organization_id == organization_id,
            MembershipInvitation.via == INVITATION_VIA_PARTNER,
            MembershipInvitation.accepted_user_id.in_(ids),
            MembershipInvitation.membership_ended_by == ENDED_BY_WORKSPACE,
        )
        .values(membership_ended_at=None, membership_ended_by=None)
    )


async def mark_ended_by_workspace(
    db: AsyncSession, *, organization_id: uuid.UUID, user_ids: Iterable[uuid.UUID]
) -> None:
    """The workspace itself removed or deactivated these people: a partner
    invitation that brought them in no longer lets the partner bring them back
    (fraudster review L6)."""
    ids = list(user_ids)
    if not ids:
        return
    await db.execute(
        update(MembershipInvitation)
        .where(
            MembershipInvitation.organization_id == organization_id,
            MembershipInvitation.via == INVITATION_VIA_PARTNER,
            MembershipInvitation.accepted_user_id.in_(ids),
            MembershipInvitation.membership_ended_at.is_(None),
        )
        .values(membership_ended_at=func.now(), membership_ended_by=ENDED_BY_WORKSPACE)
    )


async def ended_by_workspace(db: AsyncSession, *, child_id: uuid.UUID, user_id: uuid.UUID) -> bool:
    """Whether the child itself ended this person's partner-path membership."""
    return (
        await db.execute(
            select(MembershipInvitation.id)
            .where(
                MembershipInvitation.organization_id == child_id,
                MembershipInvitation.via == INVITATION_VIA_PARTNER,
                MembershipInvitation.accepted_user_id == user_id,
                MembershipInvitation.membership_ended_by == ENDED_BY_WORKSPACE,
            )
            .limit(1)
        )
    ).first() is not None


async def ended_by_partner(db: AsyncSession, *, child_id: uuid.UUID, user_id: uuid.UUID) -> bool:
    """Whether this person's partner-path membership in the child was ended by
    the partner mechanism (detach, removal by the partner)."""
    return (
        await db.execute(
            select(MembershipInvitation.id)
            .where(
                MembershipInvitation.organization_id == child_id,
                MembershipInvitation.via == INVITATION_VIA_PARTNER,
                MembershipInvitation.accepted_user_id == user_id,
                MembershipInvitation.membership_ended_by == ENDED_BY_PARTNER,
            )
            .limit(1)
        )
    ).first() is not None


async def withdraw_pending_partner_invitations(
    db: AsyncSession,
    *,
    partner_id: uuid.UUID,
    child_id: uuid.UUID | None = None,
    emails: Iterable[str] | None = None,
) -> int:
    """Withdraw the partner's pending invitations (into one child, or of some
    people), returning how many."""
    from app.utils.emails import normalize_email

    stmt = (
        update(MembershipInvitation)
        .where(
            MembershipInvitation.partner_org_id == partner_id,
            MembershipInvitation.via == INVITATION_VIA_PARTNER,
            MembershipInvitation.accepted_at.is_(None),
            MembershipInvitation.revoked_at.is_(None),
        )
        .values(revoked_at=func.now())
    )
    if child_id is not None:
        stmt = stmt.where(MembershipInvitation.organization_id == child_id)
    if emails is not None:
        lowered = [normalize_email(e) for e in emails]
        if not lowered:
            return 0
        stmt = stmt.where(func.lower(MembershipInvitation.email).in_(lowered))
    return (await db.execute(stmt)).rowcount or 0


def _by_child(ended: list[EndedMembership]) -> dict[uuid.UUID, list[EndedMembership]]:
    out: dict[uuid.UUID, list[EndedMembership]] = {}
    for e in ended:
        out.setdefault(e.child_id, []).append(e)
    return out


async def record_ended(
    db: AsyncSession,
    ended: list[EndedMembership],
    *,
    partner: Organization,
    actor_id: uuid.UUID | None,
    reason: str,
    strict: bool,
) -> None:
    """One `partner.members_ended` row in each child's trail. ``strict``
    writes it first and raises if it cannot be written (the caller then does
    not commit, as for `user.deleted`); otherwise best-effort, after the
    commit (SCIM's rule: a deprovision is never refused for its trail)."""
    from app.services.audit_dispatch import dispatch_auth_audit, record_auth_audit_or_raise

    write = record_auth_audit_or_raise if strict else dispatch_auth_audit
    for child_id, rows in _by_child(ended).items():
        staff = {r.user_id for r in rows}
        details = {
            "partner_org_id": str(partner.id),
            "partner_name": partner.name,
            "reason": reason,
            "members": [
                {
                    "user_id": str(e.user_id),
                    "email": e.email,
                    "was_admin": e.was_admin,
                    "revoked_api_key_ids": e.revoked_api_key_ids,
                    "scim_token_revoked": e.scim_token_revoked,
                }
                for e in rows
            ],
            # Admins these people added to the child, left in place (they may
            # be the client's own people) and named for its admin to review.
            "admins_they_added": await _admins_added_by(db, child_id, staff),
            # True when this ended the child's last active admin: a partner's
            # leaver does not keep access to protect an admin seat (§703).
            "left_without_admin": not await admins_left(db, child_id, excluding=set()),
        }
        await write(
            organization_id=child_id,
            actor_id=actor_id,
            action="partner.members_ended",
            entity_type="organization",
            entity_id=child_id,
            details=details,
        )


async def revoke_ended_sessions(ended: list[EndedMembership]) -> int:
    """After the commit: revoke each ended person's sessions in that child,
    and tell whoever can act when a child was left with no admin
    (:func:`notify_left_without_admin`). Never raises: the memberships are
    already ended, which the auth resolver enforces on every request
    regardless."""
    from app.services.session_management import revoke_membership_sessions

    total = 0
    for e in ended:
        try:
            total += len(await revoke_membership_sessions(e.user_id, e.child_id))
        except Exception:  # noqa: BLE001 — ended memberships are refused on every request anyway
            logger.exception("Session revoke failed for an ended partner membership")
    if any(e.was_admin for e in ended):
        await notify_left_without_admin({e.child_id for e in ended if e.was_admin})
    return total


async def _user_managers(db: AsyncSession, org_id: uuid.UUID) -> list[User]:
    """Active members of ``org_id`` holding `user.manage` through a role:
    `admin` (system) or a custom role granting it."""
    from app.api.permissions import PERM_USER_MANAGE

    stmt = (
        select(User)
        .join(Membership, Membership.user_id == User.id)
        .join(UserRole, UserRole.membership_id == Membership.id)
        .join(Role, Role.id == UserRole.role_id)
        .where(
            Membership.organization_id == org_id,
            Membership.is_active.is_(True),
            User.is_active.is_(True),
            (Role.name == ROLE_ADMIN) & Role.organization_id.is_(None)
            | (Role.organization_id == org_id) & Role.permissions.contains([PERM_USER_MANAGE]),
        )
        .distinct()
    )
    return list((await db.execute(stmt)).scalars().all())


def no_admin_email(
    *, to: str, full_name: str, child_name: str, partner_name: str, for_partner: bool
):
    """The notice that a client workspace was left with no admin."""
    from app.services.email_adapters.base import EmailMessage

    if for_partner:
        what = (
            f"A member of {partner_name} who was the only admin of {child_name} left "
            f"{partner_name}, so their access to {child_name} ended. {child_name} now has "
            "no admin: nobody there can manage its users or settings.\n\n"
            f"Ask {child_name}'s owner to contact FeohLedger support, who can restore an "
            "admin once the owner is verified. If one of their own people manages users, "
            "they can give someone the admin role in Users."
        )
    else:
        what = (
            f"The only admin of {child_name} was a member of {partner_name} and has left "
            f"{partner_name}, so {child_name} now has no admin.\n\n"
            "You manage users there: open Users and give the admin role to one of your "
            "own people. Otherwise, contact FeohLedger support to restore an admin."
        )
    return EmailMessage(
        to=to,
        subject=f"{child_name} has no admin on FeohLedger",
        body_text=f"Hi {full_name},\n\n{what}\n",
    )


async def notify_left_without_admin(child_ids: set[uuid.UUID]) -> int:
    """For each child that now has no active admin: email the partner's
    admins and the child's remaining members who manage users (§703). After
    the commit, on its own session, best-effort; how many were sent."""
    from app.database import control_session_factory
    from app.services.email_adapters import get_email_adapter

    sent = 0
    try:
        async with control_session_factory() as db:
            for child_id in child_ids:
                if await admins_left(db, child_id, excluding=set()):
                    continue
                child = await db.get(Organization, child_id)
                if child is None:
                    continue
                partner = (
                    await db.get(Organization, child.parent_org_id) if child.parent_org_id else None
                )
                partner_name = partner.name if partner is not None else "your partner"
                recipients: list[tuple[User, bool]] = []
                if partner is not None:
                    recipients += [
                        (u, True)
                        for u in await _user_managers(db, partner.id)
                        if await _holds_admin(db, u.id, partner.id)
                    ]
                recipients += [(u, False) for u in await _user_managers(db, child_id)]
                for user, for_partner in recipients:
                    try:
                        await get_email_adapter().send(
                            no_admin_email(
                                to=user.email,
                                full_name=user.full_name,
                                child_name=child.name,
                                partner_name=partner_name,
                                for_partner=for_partner,
                            )
                        )
                        sent += 1
                    except Exception as exc:  # noqa: BLE001 — a notice never undoes the removal
                        logger.error(
                            "No-admin notice failed (user=%s): %s", user.id, type(exc).__name__
                        )
    except Exception:  # noqa: BLE001 — best-effort after the commit
        logger.exception("No-admin notices failed")
    return sent


async def _holds_admin(db: AsyncSession, user_id: uuid.UUID, org_id: uuid.UUID) -> bool:
    stmt = _active_admins(org_id).where(Membership.user_id == user_id)
    return (await db.execute(stmt.limit(1))).first() is not None


async def workspace_has_admin(db: AsyncSession, org_id: uuid.UUID) -> bool:
    """For the in-app notice a workspace with no admin shows its users."""
    return await admins_left(db, org_id, excluding=set())


async def offboard_partner_staff(
    db: AsyncSession,
    *,
    partner_id: uuid.UUID,
    user_ids: list[uuid.UUID],
    actor_id: uuid.UUID | None,
    strict: bool,
) -> list[EndedMembership]:
    """The partner workspace removed or deactivated ``user_ids``: end their
    partner-path memberships in every child (even a child's last admin: a
    firm's leaver keeps nothing; the child's row says so), withdraw the
    partner's pending invitations of them, and (``strict``) write each
    child's row first. The caller commits and then calls
    :func:`revoke_ended_sessions`, and, when not ``strict``,
    :func:`record_ended`."""
    # Pending invitations first, then who joined, as detach does: an
    # acceptance in flight holds its invitation row, so the withdrawal waits
    # for it and the listing below then sees the membership it wrote
    # (money-path re-review A).
    emails = list(
        (await db.execute(select(User.email).where(User.id.in_(user_ids)))).scalars().all()
    )
    await withdraw_pending_partner_invitations(db, partner_id=partner_id, emails=emails)
    ending = await partner_path_memberships(db, partner_id=partner_id, user_ids=user_ids)
    if not ending:
        return []
    ended = await end_memberships(db, ending)
    if strict:
        partner = await db.get(Organization, partner_id)
        await record_ended(
            db, ended, partner=partner, actor_id=actor_id, reason=REASON_STAFF_REMOVED, strict=True
        )
    return ended

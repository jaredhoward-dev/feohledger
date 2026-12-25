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
(fraudster review M2), what they last configured there suspended
(``services/config_suspension``), and a ``partner.members_ended`` row in the
CHILD's trail naming who, why, what was revoked or suspended, and the
dependent admins left there (``services/admin_independence``). The
membership is found through the accepted partner invitation that created it
(``membership_invitations``: ``via = partner``, ``partner_org_id``,
``accepted_user_id``), stamped ``membership_ended_by = "partner"`` once ended.

The child's OWNER is never ended this way (decisions §703, Owner model): an
owner who is also the partner's staff keeps their membership, and the row
names them under ``kept_owner``. The one exception is an INTERIM owner (the
staffer who provisioned the child for a client still to join,
``organizations.owner_handover_email``): they end like any staffer, and
ownership yields to the client (``services/workspace_owner``).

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

from sqlalchemy import func, or_, select, tuple_, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.models.api_key import ApiKey
from app.models.membership import Membership
from app.models.membership_invitation import (
    INVITATION_VIA_PARTNER,
    MembershipInvitation,
    live_partner_tie,
)
from app.models.organization import Organization
from app.models.user import Role, User, UserRole
from app.services.admin_independence import admin_in_force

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
    #: Not ended: the child's owner, kept (decisions §703, Owner model).
    kept_owner: bool = False
    #: Ended, and was the child's interim owner: ownership yielded.
    owner_yielded: bool = False


def ended_only(entries: Iterable[EndedMembership]) -> list[EndedMembership]:
    """The memberships actually ended (not an owner kept)."""
    return [e for e in entries if not e.kept_owner]


def _partner_joined(partner_id: uuid.UUID):
    return select(
        MembershipInvitation.organization_id, MembershipInvitation.accepted_user_id
    ).where(
        MembershipInvitation.partner_org_id == partner_id,
        # Not one whose membership was already ended: if the workspace later
        # reactivated that person, they are its own member now. Nor one its
        # owner re-homed (§949).
        live_partner_tie(),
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


async def client_workspaces_reached(
    db: AsyncSession, *, partner_id: uuid.UUID, user_ids: Iterable[uuid.UUID]
) -> set[uuid.UUID]:
    """Every client workspace in which one of ``user_ids`` has a membership and
    once accepted this partner's invitation: all that offboarding them can
    reach (``services/workspace_locks``, decisions §872).

    Wider than :func:`partner_path_memberships` on purpose. A membership ended
    now can be reactivated, by the client, between the read and the lock; both
    rows this reads are only ever added under the account's lock."""
    ids = list(user_ids)
    if not ids:
        return set()
    return set(
        (
            await db.execute(
                select(MembershipInvitation.organization_id)
                .join(
                    Membership,
                    (Membership.organization_id == MembershipInvitation.organization_id)
                    & (Membership.user_id == MembershipInvitation.accepted_user_id),
                )
                .where(
                    MembershipInvitation.partner_org_id == partner_id,
                    MembershipInvitation.via == INVITATION_VIA_PARTNER,
                    MembershipInvitation.accepted_user_id.in_(ids),
                )
            )
        )
        .scalars()
        .all()
    )


async def _admin_membership_ids(db: AsyncSession, membership_ids: set) -> set:
    """Which of ``membership_ids`` hold an admin grant IN FORCE
    (``admin_independence.admin_in_force``: active, not held). Read before the
    memberships end, so "active" is still true of each ending admin."""
    if not membership_ids:
        return set()
    return set(
        (
            await db.execute(
                select(Membership.id)
                .join(User, User.id == Membership.user_id)
                .join(UserRole, UserRole.membership_id == Membership.id)
                .join(Role, Role.id == UserRole.role_id)
                .where(Membership.id.in_(membership_ids), *admin_in_force())
            )
        )
        .scalars()
        .all()
    )


def _active_admins(org_id: uuid.UUID):
    """``org_id``'s admins whose grant is in force (``admin_in_force``: a held
    admin is no admin, decisions §703)."""
    return (
        select(Membership.id, Membership.user_id)
        .join(User, User.id == Membership.user_id)
        .join(UserRole, UserRole.membership_id == Membership.id)
        .join(Role, Role.id == UserRole.role_id)
        .where(Membership.organization_id == org_id, *admin_in_force())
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

    Independent is ``services/admin_independence``'s one definition: the
    owner, an admin the child confirmed as its own, or an admin neither
    partner-path nor granted by the partner's staff. A child with no admin to
    begin with, or whose ending members are all clerks, is not protected by
    refusing."""
    from app.services.admin_independence import has_independent_admin

    ids = {m.id for m in ending}
    if not await _admin_membership_ids(db, ids):
        return False
    return not await has_independent_admin(db, child_id, excluding=ids)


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
            child.scim_token_minter_independent = None
            e.scim_token_revoked = True


async def end_memberships(
    db: AsyncSession, ending: list[Membership], *, ended_by: str = ENDED_BY_PARTNER
) -> list[EndedMembership]:
    """End ``ending`` (in the caller's transaction), revoke what those people
    minted there, and describe them for the audit rows and the session
    revoke that follow."""
    from app.services.workspace_owner import split_owner_memberships

    if not ending:
        return []
    # Every affected child's row first, in id order, before any row is
    # written (money-path review M2): a detach, a SCIM token write and the
    # owner yield below all take a child's row, and taking them all up front
    # in one order means two offboardings over overlapping children, or an
    # offboarding and a detach, wait on each other instead of deadlocking.
    # An offboarding already holds them, with its own workspace's
    # (`services/workspace_locks`, decisions §872); a detach takes its one here.
    await db.execute(
        select(Organization.id)
        .where(Organization.id.in_({m.organization_id for m in ending}))
        .order_by(Organization.id)
        .with_for_update()
    )
    split = await split_owner_memberships(db, ending)
    kept = split.kept_owner
    yielded_ids = {m.id for m in split.yielded}
    ending = split.ending
    kept_entries = await _kept_entries(db, kept)
    if not ending:
        return kept_entries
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
                owner_yielded=m.id in yielded_ids,
            )
        )
    await _revoke_footholds(db, ended)
    await db.flush()
    return ended + kept_entries


async def _kept_entries(db: AsyncSession, kept: list[Membership]) -> list[EndedMembership]:
    if not kept:
        return []
    admin_ids = await _admin_membership_ids(db, {m.id for m in kept})
    emails = dict(
        (
            await db.execute(
                select(User.id, User.email).where(User.id.in_({m.user_id for m in kept}))
            )
        ).all()
    )
    return [
        EndedMembership(
            child_id=m.organization_id,
            user_id=m.user_id,
            email=emails.get(m.user_id, ""),
            was_admin=m.id in admin_ids,
            kept_owner=True,
        )
        for m in kept
    ]


async def restore_partner_path(
    db: AsyncSession, *, organization_id: uuid.UUID, user_ids: Iterable[uuid.UUID]
) -> None:
    """The workspace reactivated these people: a membership a partner
    invitation created is partner-held again, so the partner's offboarding
    still ends it. A deactivate-then-reactivate never takes someone out of
    the partner's control (fraudster re-review N6). Someone the owner re-homed
    stays the workspace's own: `rehomed_at` is what says so (§949)."""
    ids = list(user_ids)
    if not ids:
        return
    # The workspace's row before the invitation's, as a detach takes them: the
    # reactivation needs it next (``models/membership_invitation``).
    await db.execute(
        select(Organization.id)
        .where(Organization.id == organization_id)
        .with_for_update(read=True, key_share=True)
    )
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
    """The workspace itself removed or deactivated these people (or they
    left): a partner invitation that brought them in no longer lets the
    partner bring them back (fraudster review L6), and what they configured
    here while dependent is suspended (§703)."""
    from app.services.config_suspension import suspend_writes_of

    ids = list(user_ids)
    if not ids:
        return
    await db.execute(
        update(MembershipInvitation)
        .where(
            MembershipInvitation.organization_id == organization_id,
            MembershipInvitation.via == INVITATION_VIA_PARTNER,
            MembershipInvitation.accepted_user_id.in_(ids),
            # A re-homed person's may carry the partner's stamp from before;
            # the workspace ending them now is what a later invitation from
            # the partner must meet (§949).
            or_(
                MembershipInvitation.membership_ended_at.is_(None),
                MembershipInvitation.rehomed_at.is_not(None),
            ),
        )
        .values(membership_ended_at=func.now(), membership_ended_by=ENDED_BY_WORKSPACE)
    )
    # What they configured here while dependent is suspended too (§703):
    # the client ending a membership is no review of what the person wrote.
    await suspend_writes_of(db, org_id=organization_id, user_ids=ids)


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
    user_ids: Iterable[uuid.UUID] = (),
) -> int:
    """Withdraw the partner's pending invitations (into one child, or of some
    people), returning how many. People are matched by their account as well as
    their address: one invited before they changed it (§952) is still named by
    the old one."""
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
        invited = list(user_ids)
        if not lowered and not invited:
            return 0
        stmt = stmt.where(
            or_(
                func.lower(MembershipInvitation.email).in_(lowered),
                MembershipInvitation.invited_user_id.in_(invited),
            )
        )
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
    """One `partner.members_ended` row in each child's trail, written before
    the caller commits.

    ``strict`` (detach, which concerns one child): a row that cannot be
    written raises, and the caller refuses the change, as for `user.deleted`.
    Otherwise (offboarding, which reaches every child): a child whose row
    cannot be written gets it queued in the control-plane outbox in ``db``,
    committed with the change, and delivered later by the `audit-outbox`
    sweep (`services/audit_outbox`); the other children's rows are written
    and the offboarding goes ahead. One client's trail being down must not
    keep a firm's leaver in every client (decisions §703)."""
    from app.services import audit_outbox, config_suspension, control_review
    from app.services.admin_independence import dependent_admin_user_ids, has_independent_admin
    from app.services.audit_dispatch import record_auth_audit_or_raise

    for child_id, entries in _by_child(ended).items():
        rows = ended_only(entries)
        if not rows:
            # Only the child's owner was reached, and kept: nothing ended.
            continue
        kept = [e for e in entries if e.kept_owner]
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
            # The child's owner, who is the partner's staff too, keeps their
            # membership (decisions §703, Owner model).
            "kept_owner": [{"user_id": str(e.user_id), "email": e.email} for e in kept],
            # The interim owner whose ownership yielded to the client still to
            # join (§703): the workspace has no owner until they accept.
            "owner_yielded": [str(e.user_id) for e in rows if e.owner_yielded],
            # The DEPENDENT admins left in place (partner-path, or granted by
            # the partner's staff and not confirmed as the client's own;
            # `services/admin_independence`): they may be the client's own
            # people, so they stay, named for its owner to review.
            "admins_they_added": await dependent_admin_user_ids(db, child_id),
            # True when no INDEPENDENT active admin is left: a partner's
            # leaver does not keep access to protect an admin seat (§703).
            "left_without_admin": not await has_independent_admin(db, child_id),
            # What these people last configured here, suspended until the
            # owner or an independent admin confirms it again
            # (`services/config_suspension`). Kinds and labels, no secrets.
            # And what anyone dependent wrote: an admin a leaver made admin
            # keeps writing after the leaver is gone (§703).
            "suspended": await config_suspension.suspend_dependent_writes(
                db, org_id=child_id, leaver_ids=staff, reason=reason
            ),
            # The payment controls among them: still in force, listed for the
            # owner or an independent admin to confirm (§948).
            "controls_to_review": await control_review.flag_for_review(
                db,
                org_id=child_id,
                leaver_ids=staff,
                dependents_too=True,
                reason=reason,
                event="partner.members_ended",
            ),
        }
        # Everyone the leavers added here, whatever their role, and the money
        # roles of those the client has not confirmed, held until it does
        # (§703): a leaver who could manage users may have added approvers or
        # payers on addresses they control.
        details["members_they_added"] = await hold_added_by(db, child_id=child_id, adder_ids=staff)
        row = dict(
            organization_id=child_id,
            actor_id=actor_id,
            action="partner.members_ended",
            entity_type="organization",
            entity_id=child_id,
            details=details,
        )
        if strict:
            await record_auth_audit_or_raise(**row)
        else:
            await audit_outbox.write_or_enqueue(db, **row)


async def hold_added_by(
    db: AsyncSession, *, child_id: uuid.UUID, adder_ids: Iterable[uuid.UUID]
) -> list[dict]:
    """Everyone active in ``child_id`` whom one of ``adder_ids`` added
    (``memberships.invited_by_id``), and the money roles held for each
    (``api/permissions.money_role``). Held: not the owner, nobody the client
    already confirmed, and not the partner's own people (partner-path: they
    leave with the partner, and the client cannot vouch for them). In the
    caller's transaction."""
    from datetime import UTC, datetime

    from sqlalchemy.orm import selectinload

    from app.api.permissions import money_role
    from app.services.admin_independence import partner_path_user_ids

    ids = list(adder_ids)
    if not ids:
        return []
    owner_mid = (
        await db.execute(
            select(Organization.owner_membership_id).where(Organization.id == child_id)
        )
    ).scalar_one_or_none()
    partner_users = await partner_path_user_ids(db, child_id)
    added = (
        (
            await db.execute(
                select(Membership)
                .where(
                    Membership.organization_id == child_id,
                    Membership.invited_by_id.in_(ids),
                    Membership.is_active.is_(True),
                    Membership.user_id.not_in(ids),
                )
                .options(selectinload(Membership.roles))
                .order_by(Membership.id)
                .with_for_update(of=Membership)
            )
        )
        .scalars()
        .all()
    )
    out = []
    now = datetime.now(UTC)
    for m in added:
        held = sorted(r.name for r in m.roles if money_role(r))
        exempt = (
            m.id == owner_mid or m.client_confirmed_at is not None or m.user_id in partner_users
        )
        if held and not exempt:
            m.roles_held_at = now
            m.roles_held_by_event = "partner.members_ended"
            m.roles_released_by_id = None
            m.roles_released_at = None
        out.append(
            {
                "user_id": str(m.user_id),
                "roles": sorted(r.name for r in m.roles),
                "held_roles": held if held and not exempt else [],
            }
        )
    await db.flush()
    return out


def release_held_roles(membership: Membership, *, released_by_id: uuid.UUID | None) -> bool:
    """The owner-root or an independent admin confirmed this person (or the
    operator made them owner, ``released_by_id`` None: an owner's roles are
    never held): their held money roles count again. Whether anything was
    held."""
    from datetime import UTC, datetime

    if membership.roles_held_at is None:
        return False
    membership.roles_held_at = None
    membership.roles_held_by_event = None
    membership.roles_released_by_id = released_by_id
    membership.roles_released_at = datetime.now(UTC)
    return True


async def revoke_ended_sessions(ended: list[EndedMembership]) -> int:
    """After the commit: revoke each ended person's sessions in that child,
    and tell whoever can act when a child was left with no admin
    (:func:`notify_left_without_admin`). Never raises: the memberships are
    already ended, which the auth resolver enforces on every request
    regardless."""
    from app.services.session_management import revoke_membership_sessions

    total = 0
    ended = ended_only(ended)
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
    `admin` (system) or a custom role granting it, IN FORCE: a held money
    role grants nothing (decisions §703), so a held admin (``admin_in_force``)
    and a held custom role conferring a money permission (``money_role``, the
    rule ``roles_in_force`` reads) are left out."""
    from app.api.permissions import PERM_USER_MANAGE, money_role

    admins = (
        select(User)
        .join(Membership, Membership.user_id == User.id)
        .join(UserRole, UserRole.membership_id == Membership.id)
        .join(Role, Role.id == UserRole.role_id)
        .where(Membership.organization_id == org_id, *admin_in_force())
    )
    custom = (
        select(User, Membership.roles_held_at, Role)
        .join(Membership, Membership.user_id == User.id)
        .join(UserRole, UserRole.membership_id == Membership.id)
        .join(Role, Role.id == UserRole.role_id)
        .where(
            Membership.organization_id == org_id,
            Membership.is_active.is_(True),
            User.is_active.is_(True),
            Role.organization_id == org_id,
            Role.permissions.contains([PERM_USER_MANAGE]),
        )
    )
    out: dict[uuid.UUID, User] = {u.id: u for u in (await db.execute(admins)).scalars().all()}
    for user, held_at, role in (await db.execute(custom)).all():
        if held_at is None or not money_role(role):
            out.setdefault(user.id, user)
    return sorted(out.values(), key=lambda u: (u.created_at, u.id))


#: Who a no-admin email is for (:func:`no_admin_email`).
NOTICE_PARTNER_ADMIN = "partner_admin"
NOTICE_USER_MANAGER = "user_manager"
NOTICE_OWNER = "owner"


def no_admin_email(
    *,
    to: str,
    full_name: str,
    child_name: str,
    partner_name: str,
    audience: str,
    has_owner: bool = True,
    dependent_only: bool = False,
    owner_state: str = "pending",
):
    """The notice that a client workspace was left with no INDEPENDENT admin
    (``services/admin_independence``; decisions §703). Its owner can restore
    their own admin access (Owner model), so the owner is told how, and
    everyone else is told the owner can; a workspace with no owner yet (its
    client owner has not joined) is pointed at the pending invitation and,
    failing that, support; one with nobody named (``owner_state``,
    ``workspace_owner.missing_owner_state``) at the partner, who can name
    the owner, or at support. ``dependent_only``: admins remain, but all of them
    were added by the partner's team."""
    from app.services.email_adapters.base import EmailMessage
    from app.services.email_text import name_for_email
    from app.services.workspace_owner import OWNER_STATE_PARTNER_CAN_NAME, OWNER_STATE_PENDING

    full_name = name_for_email(full_name, fallback="there")
    child_name = name_for_email(child_name, fallback="A client workspace")
    partner_name = name_for_email(partner_name, fallback="The partner")

    if dependent_only:
        state = (
            f"{child_name} now has no admin of its own: the admins it still has were all "
            f"added by {partner_name}'s team."
        )
    else:
        state = f"{child_name} now has no admin: nobody there can manage its users or settings."
    lead = (
        f"A member of {partner_name} who was an admin of {child_name} left {partner_name}, "
        f"so their access to {child_name} ended. {state}"
    )
    if not has_owner and owner_state == OWNER_STATE_PENDING:
        then = (
            f"{child_name}'s owner has not joined yet. When they accept their invitation "
            "they own the workspace and can restore admin access themselves. If the "
            f"invitation has expired, {partner_name} can send a new one from its Partner "
            f"Admin page. FeohLedger support is at {settings.support_email}."
        )
    elif not has_owner and owner_state == OWNER_STATE_PARTNER_CAN_NAME:
        # Nobody has been named: never "has not joined yet" (§703).
        then = (
            f"{child_name} has no owner yet. {partner_name} can name the client's owner "
            "from its Partner Admin page; once they join, they own the workspace and can "
            "restore admin access themselves. FeohLedger support is at "
            f"{settings.support_email}."
        )
    elif not has_owner:
        then = (
            f"{child_name} has no owner who can restore admin access. FeohLedger support "
            f"can set one: {settings.support_email}."
        )
    elif audience == NOTICE_OWNER:
        then = (
            f"You own {child_name}, so you can restore your own admin access: sign in to "
            f"{child_name} and choose Restore admin access in the notice at the top of the "
            "page. We will email you a confirmation link."
        )
    elif audience == NOTICE_PARTNER_ADMIN:
        then = (
            f"{child_name}'s owner can restore their own admin access from the notice shown "
            f"when they sign in to {child_name}."
        )
    else:
        then = (
            f"You manage users there: you can give the admin role to one of {child_name}'s "
            f"own people in Users. {child_name}'s owner can also restore their own admin "
            "access from the notice shown when they sign in."
        )
    return EmailMessage(
        to=to,
        subject=(
            f"{child_name} has no admin of its own on FeohLedger"
            if dependent_only
            else f"{child_name} has no admin on FeohLedger"
        ),
        body_text=f"Hi {full_name},\n\n{lead}\n\n{then}\n",
    )


async def notify_left_without_admin(child_ids: set[uuid.UUID]) -> int:
    """For each child left with no INDEPENDENT active admin (the definition
    ``left_without_admin``, owner recovery and the in-app notice share): email
    its owner, the partner's admins, and the child's remaining members who
    manage users (§703). Each person gets one email. After the commit, on its
    own session, best-effort; how many were sent."""
    from app.database import control_session_factory
    from app.services.admin_independence import admin_standings
    from app.services.email_adapters import get_email_adapter
    from app.services.workspace_owner import active_owner_account, missing_owner_state

    sent = 0
    try:
        async with control_session_factory() as db:
            for child_id in child_ids:
                standings = await admin_standings(db, child_id)
                if any(s.independent for s in standings):
                    continue
                child = await db.get(Organization, child_id)
                if child is None:
                    continue
                partner = (
                    await db.get(Organization, child.parent_org_id) if child.parent_org_id else None
                )
                partner_name = partner.name if partner is not None else "your partner"
                owner = await active_owner_account(db, child)
                recipients: dict[uuid.UUID, tuple[User, str]] = {}
                if partner is not None:
                    for u in await _user_managers(db, partner.id):
                        if await _holds_admin(db, u.id, partner.id):
                            recipients[u.id] = (u, NOTICE_PARTNER_ADMIN)
                for u in await _user_managers(db, child_id):
                    recipients[u.id] = (u, NOTICE_USER_MANAGER)
                if owner is not None:
                    # The owner is the one who can act: their own wording wins.
                    recipients[owner.id] = (owner, NOTICE_OWNER)
                for user, audience in recipients.values():
                    try:
                        await get_email_adapter().send(
                            no_admin_email(
                                to=user.email,
                                full_name=user.full_name,
                                child_name=child.name,
                                partner_name=partner_name,
                                audience=audience,
                                has_owner=owner is not None,
                                dependent_only=bool(standings),
                                owner_state=missing_owner_state(child),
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


async def offboard_partner_staff(
    db: AsyncSession,
    *,
    partner_id: uuid.UUID,
    user_ids: list[uuid.UUID],
    actor_id: uuid.UUID | None,
) -> list[EndedMembership]:
    """The partner workspace removed or deactivated ``user_ids``: end their
    partner-path memberships in every child (even a child's last admin: a
    firm's leaver keeps nothing; the child's row says so), withdraw the
    partner's pending invitations of them, and write each child's row before
    the caller commits; a child whose trail cannot be written gets its row
    queued in the outbox in ``db`` instead (:func:`record_ended`), so this
    never refuses the removal for a child's trail. The caller commits and
    then calls :func:`revoke_ended_sessions`."""
    # Pending invitations first, then who joined, as detach does: an
    # acceptance in flight holds its invitation row, so the withdrawal waits
    # for it and the listing below then sees the membership it wrote
    # (money-path re-review A).
    emails = list(
        (await db.execute(select(User.email).where(User.id.in_(user_ids)))).scalars().all()
    )
    await withdraw_pending_partner_invitations(
        db, partner_id=partner_id, emails=emails, user_ids=user_ids
    )
    ending = await partner_path_memberships(db, partner_id=partner_id, user_ids=user_ids)
    if not ending:
        return []
    ended = await end_memberships(db, ending)
    partner = await db.get(Organization, partner_id)
    await record_ended(
        db, ended, partner=partner, actor_id=actor_id, reason=REASON_STAFF_REMOVED, strict=False
    )
    return ended

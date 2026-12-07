"""Who counts as an INDEPENDENT admin of a workspace (#614 Phase 3, decisions §703).

A partner's staff administer client ("child") workspaces through partner-path
memberships (an accepted partner invitation). When those memberships end, the
question every caller asks is the same: does the child keep an admin of its
own? This module is the one definition, used by the detach preview, the
``partner.members_ended`` row, owner recovery, the client confirmation and
the re-confirmation of suspended settings.

**Independent admin**: an active admin membership (active membership, active
account, the system ``admin`` role) that is

* the workspace's owner; or
* confirmed by the workspace as the client's own person
  (``memberships.client_confirmed_at``: only the owner or an already
  independent admin can set it); or
* not partner-path itself, AND whose ``admin`` grant is not attributable to
  the partner's staff: its recorded granter (``memberships.admin_granted_by_id``)
  is not a person whose membership in this workspace is or was partner-path.
  For a SCIM grant the granter is whoever minted the SCIM token at that
  moment; for an SSO grant, whoever last wrote the SSO configuration
  (``services/config_suspension``). So "the channel's configurer is partner
  staff" is the same test.

Everyone else holding ``admin`` is DEPENDENT. A grant with no recorded
granter (a row older than the tracking, or a grant no person made: signup,
provisioning, the operator, recovery) is independent unless the holder is
partner-path: no honest source exists to say otherwise (the §141 rule).

The grant is recorded by :func:`note_admin_grant`, which every writer of the
``admin`` role calls (``tests/test_admin_grant_stamping.py`` pins them).
"""

from __future__ import annotations

import uuid
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import UTC, datetime

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.membership import Membership
from app.models.membership_invitation import INVITATION_VIA_PARTNER, MembershipInvitation
from app.models.organization import Organization
from app.models.user import Role, User, UserRole

#: ``memberships.admin_granted_via`` values.
GRANT_VIA_MEMBER = "member"  # a person: the admin API, an invitation's role chooser
GRANT_VIA_SCIM = "scim"  # SCIM group reconciliation (granter: the token's minter)
GRANT_VIA_SSO = "sso"  # SSO / SAML JIT or role mapping (granter: SSO config writer)
GRANT_VIA_SIGNUP = "signup"
GRANT_VIA_PROVISION = "provision"
GRANT_VIA_OPERATOR = "operator"
GRANT_VIA_RECOVERY = "recovery"
GRANT_VIAS = frozenset(
    {
        GRANT_VIA_MEMBER,
        GRANT_VIA_SCIM,
        GRANT_VIA_SSO,
        GRANT_VIA_SIGNUP,
        GRANT_VIA_PROVISION,
        GRANT_VIA_OPERATOR,
        GRANT_VIA_RECOVERY,
    }
)

#: Coded refusals (``frontend/src/lib/api/codedRefusals.ts`` maps them).
INDEPENDENT_ADMIN_REQUIRED = "independent_admin_required"
INDEPENDENT_ADMIN_REQUIRED_MESSAGE = (
    "Only the workspace's owner or one of its own admins can confirm this. An admin "
    "added by a partner's staff cannot."
)
ALREADY_INDEPENDENT = "admin_already_independent"
ALREADY_INDEPENDENT_MESSAGE = "This person already counts as one of the workspace's own admins."


def note_admin_grant(
    membership: Membership,
    *,
    had_admin: bool,
    has_admin: bool,
    granted_by_id: uuid.UUID | None,
    via: str,
) -> None:
    """Record (or clear) who granted ``membership`` the ``admin`` role.

    A NEW grant (``has_admin`` and not ``had_admin``) stamps the granter and
    the channel; keeping ``admin`` across an edit keeps the original grant;
    taking ``admin`` away clears it."""
    if via not in GRANT_VIAS:
        raise ValueError(f"unknown admin grant channel: {via}")
    if has_admin and not had_admin:
        membership.admin_granted_by_id = granted_by_id
        membership.admin_granted_via = via
    elif not has_admin:
        membership.admin_granted_by_id = None
        membership.admin_granted_via = None


async def admin_role_id(db: AsyncSession) -> uuid.UUID:
    from app.api.deps import ROLE_ADMIN

    return (
        await db.execute(
            select(Role.id).where(Role.name == ROLE_ADMIN, Role.organization_id.is_(None))
        )
    ).scalar_one()


async def partner_path_user_ids(db: AsyncSession, org_id: uuid.UUID) -> set[uuid.UUID]:
    """Everyone whose membership in ``org_id`` is or was partner-path (an
    accepted partner invitation brought them in), ended or not."""
    return set(
        (
            await db.execute(
                select(MembershipInvitation.accepted_user_id).where(
                    MembershipInvitation.organization_id == org_id,
                    MembershipInvitation.via == INVITATION_VIA_PARTNER,
                    MembershipInvitation.accepted_at.is_not(None),
                    MembershipInvitation.accepted_user_id.is_not(None),
                )
            )
        )
        .scalars()
        .all()
    )


@dataclass(frozen=True)
class AdminStanding:
    membership_id: uuid.UUID
    user_id: uuid.UUID
    independent: bool


def _independent(
    *,
    membership_id: uuid.UUID,
    user_id: uuid.UUID,
    granted_by_id: uuid.UUID | None,
    confirmed: bool,
    owner_membership_id: uuid.UUID | None,
    partner_users: set[uuid.UUID],
) -> bool:
    if membership_id == owner_membership_id:
        return True
    if confirmed:
        return True
    if user_id in partner_users:
        return False
    return granted_by_id is None or granted_by_id not in partner_users


async def admin_standings(db: AsyncSession, org_id: uuid.UUID) -> list[AdminStanding]:
    """Every active admin of ``org_id`` (active membership and account), and
    whether each is independent."""
    from app.api.deps import ROLE_ADMIN

    rows = (
        await db.execute(
            select(
                Membership.id,
                Membership.user_id,
                Membership.admin_granted_by_id,
                Membership.client_confirmed_at,
            )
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
    ).all()
    if not rows:
        return []
    owner_id = (
        await db.execute(select(Organization.owner_membership_id).where(Organization.id == org_id))
    ).scalar_one_or_none()
    partner_users = await partner_path_user_ids(db, org_id)
    return [
        AdminStanding(
            membership_id=r.id,
            user_id=r.user_id,
            independent=_independent(
                membership_id=r.id,
                user_id=r.user_id,
                granted_by_id=r.admin_granted_by_id,
                confirmed=r.client_confirmed_at is not None,
                owner_membership_id=owner_id,
                partner_users=partner_users,
            ),
        )
        for r in rows
    ]


async def has_independent_admin(
    db: AsyncSession, org_id: uuid.UUID, *, excluding: Iterable[uuid.UUID] = ()
) -> bool:
    """Whether ``org_id`` has an independent active admin outside the
    membership ids ``excluding``."""
    skip = set(excluding)
    return any(
        s.independent and s.membership_id not in skip for s in await admin_standings(db, org_id)
    )


async def dependent_admin_user_ids(
    db: AsyncSession, org_id: uuid.UUID, *, excluding: Iterable[uuid.UUID] = ()
) -> list[str]:
    """The DEPENDENT active admins of ``org_id`` (user ids, sorted) outside
    the membership ids ``excluding``: left in place, named for review."""
    skip = set(excluding)
    return sorted(
        {
            str(s.user_id)
            for s in await admin_standings(db, org_id)
            if not s.independent and s.membership_id not in skip
        }
    )


async def independent_membership_ids(db: AsyncSession, org_id: uuid.UUID) -> set[uuid.UUID]:
    """The membership ids of ``org_id``'s independent active admins (the
    roster's ``independent`` flag)."""
    return {s.membership_id for s in await admin_standings(db, org_id) if s.independent}


async def is_owner_or_independent_admin(
    db: AsyncSession, org_id: uuid.UUID, membership_id: uuid.UUID | None
) -> bool:
    """Whether the member acting through ``membership_id`` is the workspace's
    owner or one of its independent admins: who may confirm an admin as the
    client's own, or re-confirm a suspended setting."""
    if membership_id is None:
        return False
    owner_id = (
        await db.execute(select(Organization.owner_membership_id).where(Organization.id == org_id))
    ).scalar_one_or_none()
    if owner_id is not None and owner_id == membership_id:
        return True
    return membership_id in await independent_membership_ids(db, org_id)


def confirm_client_admin(membership: Membership, *, confirmed_by_id: uuid.UUID) -> None:
    membership.client_confirmed_by_id = confirmed_by_id
    membership.client_confirmed_at = datetime.now(UTC)

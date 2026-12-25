"""Who counts as an INDEPENDENT admin of a workspace (#614 Phase 3, decisions §703).

A partner's staff administer client ("child") workspaces through partner-path
memberships (an accepted partner invitation). When those memberships end, the
question every caller asks is the same: does the child keep an admin of its
own? This module is the one definition, used by the detach preview, the
``partner.members_ended`` row, owner recovery, the client confirmation, the
re-confirmation of suspended settings and ownership claims.

Independence is TRANSITIVE: it starts at a root and passes only through
grants made by someone independent at the time.

**Roots.**

* The workspace's owner, when the owner is CONFIRMED
  (``organizations.owner_confirmed_at``) and not partner-path. Ownership the
  client gave (signup, the CLI, a transfer by a confirmed owner, a claim, the
  operator) is confirmed when it is set; an owner a partner named (partner
  provisioning, a handover) is not, until they confirm it themselves with
  the account step-up. An interim (partner) owner never is.
* An admin the workspace confirmed as the client's own
  (``memberships.client_confirmed_at``: only the owner-root or an
  independent admin may confirm).

**Independent.** A root, or an admin who is not partner-path and whose
``admin`` grant was made by someone independent AT THE GRANT
(``memberships.admin_grant_independent``, stamped by :func:`note_admin_grant`):
a person acting on the roster or an invitation; for a SCIM grant, whoever
minted the SCIM token, as they stood then
(``organizations.scim_token_minter_independent``); for an SSO grant, whoever
last wrote the SSO configuration, as they stood then
(``workspace_config_writes.written_by_independent``). Signup and the operator
grant independently; partner provisioning does not; recovery grants as the
owner stands. Independence is read at the grant and kept: a client admin who
later leaves does not turn everyone they made admin dependent.

Everyone else holding ``admin`` is DEPENDENT; a partner-path member always
is, confirmed or not, until the owner re-homes them once they have left the
partner (``services/partner_rehoming``, decisions §949).

**Not known** (a grant older than migration 0175): independent where no
partner ever touched the workspace (none created it, none manages it, no
partner-path member ever joined it), dependent otherwise. A wrong
"dependent" costs one confirmation, visible on the roster; a wrong
"independent" is invisible, and is the hole the review found.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import UTC, datetime

from sqlalchemy import or_, select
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
PARTNER_MEMBER_NOT_CONFIRMABLE = "partner_member_not_confirmable"
PARTNER_MEMBER_NOT_CONFIRMABLE_MESSAGE = (
    "This person's access comes through a partner, so they cannot count as one of the "
    "workspace's own people. Once they have left the partner, the workspace's owner "
    "can make them its own on the Users page."
)
ALREADY_INDEPENDENT = "admin_already_independent"
ALREADY_INDEPENDENT_MESSAGE = "This person already counts as one of the workspace's own admins."


async def note_admin_grant(
    db: AsyncSession,
    org_id: uuid.UUID,
    membership: Membership,
    *,
    had_admin: bool,
    has_admin: bool,
    granted_by_id: uuid.UUID | None,
    via: str,
) -> None:
    """Record (or clear) who granted ``membership`` the ``admin`` role, and
    whether that source was independent at this moment.

    A NEW grant (``has_admin`` and not ``had_admin``) stamps the granter, the
    channel and the source's independence; keeping ``admin`` across an edit
    keeps the original grant; taking ``admin`` away clears it."""
    if via not in GRANT_VIAS:
        raise ValueError(f"unknown admin grant channel: {via}")
    if has_admin and not had_admin:
        membership.admin_granted_by_id = granted_by_id
        membership.admin_granted_via = via
        membership.admin_grant_independent = await _source_independent(
            db, org_id, via=via, granted_by_id=granted_by_id
        )
    elif not has_admin:
        membership.admin_granted_by_id = None
        membership.admin_granted_via = None
        membership.admin_grant_independent = None


async def _source_independent(
    db: AsyncSession, org_id: uuid.UUID, *, via: str, granted_by_id: uuid.UUID | None
) -> bool:
    """Whether the source of a grant through ``via`` is independent now."""
    if via in (GRANT_VIA_SIGNUP, GRANT_VIA_OPERATOR):
        return True
    org = (
        await db.execute(
            select(Organization.scim_token_minter_independent).where(Organization.id == org_id)
        )
    ).first()
    if via == GRANT_VIA_PROVISION:
        # A partner's provisioning (the CLI's is `operator`): the first admin
        # is the partner's choice until the client confirms it.
        return False
    if via == GRANT_VIA_SCIM:
        return bool(org is not None and org.scim_token_minter_independent)
    if via == GRANT_VIA_SSO:
        from app.services.config_suspension import KIND_SSO, SSO_KEY, written_independently

        return await written_independently(db, org_id, KIND_SSO, SSO_KEY)
    if via == GRANT_VIA_RECOVERY:
        return await owner_is_root(db, org_id)
    if granted_by_id is None:
        return False
    return await user_is_independent(db, org_id, granted_by_id)


async def admin_role_id(db: AsyncSession) -> uuid.UUID:
    from app.api.deps import ROLE_ADMIN

    return (
        await db.execute(
            select(Role.id).where(Role.name == ROLE_ADMIN, Role.organization_id.is_(None))
        )
    ).scalar_one()


async def partner_path_user_ids(db: AsyncSession, org_id: uuid.UUID) -> set[uuid.UUID]:
    """Everyone whose membership in ``org_id`` is or was partner-path (an
    accepted partner invitation brought them in), ended or not, less those the
    owner has re-homed (decisions §949).

    Someone on the staff of the partner that manages the workspace NOW is
    partner-path whatever was re-homed: the listeners in
    ``models/membership_invitation`` end the re-homing when that happens, and
    this does not depend on them."""
    on_the_partners_staff = (
        select(Membership.id)
        .join(Organization, Organization.parent_org_id == Membership.organization_id)
        .where(
            Organization.id == org_id,
            Membership.user_id == MembershipInvitation.accepted_user_id,
            Membership.is_active.is_(True),
        )
        .exists()
    )
    return set(
        (
            await db.execute(
                select(MembershipInvitation.accepted_user_id).where(
                    *_accepted_partner_invitation(org_id),
                    or_(MembershipInvitation.rehomed_at.is_(None), on_the_partners_staff),
                )
            )
        )
        .scalars()
        .all()
    )


def _accepted_partner_invitation(org_id: uuid.UUID) -> tuple:
    return (
        MembershipInvitation.organization_id == org_id,
        MembershipInvitation.via == INVITATION_VIA_PARTNER,
        MembershipInvitation.accepted_at.is_not(None),
        MembershipInvitation.accepted_user_id.is_not(None),
    )


async def _partner_path_ever(db: AsyncSession, org_id: uuid.UUID) -> bool:
    """Whether a partner-path member EVER joined, a re-homed one included:
    re-homing one person says nothing about what the others were granted."""
    stmt = select(MembershipInvitation.id).where(*_accepted_partner_invitation(org_id)).limit(1)
    return (await db.execute(stmt)).first() is not None


@dataclass(frozen=True)
class AdminStanding:
    membership_id: uuid.UUID
    user_id: uuid.UUID
    independent: bool
    #: Dependent only because nothing records who granted the ``admin`` role
    #: (a grant from before 0175, in a workspace a partner has touched): not
    #: known to be a partner's grant, so the roster says it is unconfirmed,
    #: never that a partner added it.
    unrecorded: bool = False


@dataclass(frozen=True)
class _Context:
    """What every standing in one workspace is read against."""

    owner_membership_id: uuid.UUID | None
    owner_root: bool
    partner_users: set[uuid.UUID]
    partner_touched: bool


async def _context(db: AsyncSession, org_id: uuid.UUID) -> _Context:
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
    partner_users = await partner_path_user_ids(db, org_id)
    if org is None:
        return _Context(None, False, partner_users, bool(partner_users))
    owner_root = False
    if org.owner_membership_id is not None and org.owner_confirmed_at is not None:
        owner_user = (
            await db.execute(
                select(Membership.user_id).where(
                    Membership.id == org.owner_membership_id,
                    Membership.organization_id == org_id,
                )
            )
        ).scalar_one_or_none()
        owner_root = owner_user is not None and owner_user not in partner_users
    return _Context(
        owner_membership_id=org.owner_membership_id,
        owner_root=owner_root,
        partner_users=partner_users,
        partner_touched=(
            org.provisioned_by_org_id is not None
            or org.parent_org_id is not None
            or bool(partner_users)
            or await _partner_path_ever(db, org_id)
        ),
    )


def _independent(
    ctx: _Context,
    *,
    membership_id: uuid.UUID,
    user_id: uuid.UUID,
    confirmed: bool,
    grant_independent: bool | None,
) -> bool:
    if ctx.owner_root and membership_id == ctx.owner_membership_id:
        return True
    if user_id in ctx.partner_users:
        return False
    if confirmed:
        return True
    if grant_independent is not None:
        return grant_independent
    return not ctx.partner_touched


async def partner_ever_present(db: AsyncSession, org_id: uuid.UUID) -> bool:
    """Whether a partner was ever part of this workspace: one created it,
    one manages it, or a partner-path member ever joined. Where none was,
    what no record attributes (an unstamped admin grant, a setting older
    than the write record) is the workspace's own."""
    return (await _context(db, org_id)).partner_touched


async def owner_is_root(db: AsyncSession, org_id: uuid.UUID) -> bool:
    """Whether ``org_id``'s owner is an independent root (confirmed, and not
    partner-path)."""
    return (await _context(db, org_id)).owner_root


def admin_in_force() -> tuple:
    """The conditions, for a select joining ``Membership``, ``User`` and
    ``Role`` (through ``user_roles``), under which a membership's ``admin``
    grant is IN FORCE: the system role, on an active membership of an active
    account, and not HELD (``memberships.roles_held_at``, decisions §703:
    ``admin`` is a money role, and a held one grants nothing until the
    client confirms the person). THE definition of "an admin" for every
    reader that decides who may act as one or who must hear as one:
    independence, ownership claims, owner recovery, the last-admin guard
    and the admins' notices."""
    from app.api.deps import ROLE_ADMIN

    return (
        Membership.is_active.is_(True),
        User.is_active.is_(True),
        Membership.roles_held_at.is_(None),
        Role.name == ROLE_ADMIN,
        Role.organization_id.is_(None),
    )


async def admin_standings(db: AsyncSession, org_id: uuid.UUID) -> list[AdminStanding]:
    """Every admin of ``org_id`` whose grant is in force (:func:`admin_in_force`:
    active membership and account, not held), and whether each is
    independent."""
    rows = (
        await db.execute(
            select(
                Membership.id,
                Membership.user_id,
                Membership.client_confirmed_at,
                Membership.admin_grant_independent,
            )
            .join(User, User.id == Membership.user_id)
            .join(UserRole, UserRole.membership_id == Membership.id)
            .join(Role, Role.id == UserRole.role_id)
            .where(Membership.organization_id == org_id, *admin_in_force())
        )
    ).all()
    if not rows:
        return []
    ctx = await _context(db, org_id)
    out = []
    for r in rows:
        independent = _independent(
            ctx,
            membership_id=r.id,
            user_id=r.user_id,
            confirmed=r.client_confirmed_at is not None,
            grant_independent=r.admin_grant_independent,
        )
        out.append(
            AdminStanding(
                membership_id=r.id,
                user_id=r.user_id,
                independent=independent,
                unrecorded=(
                    not independent
                    and r.admin_grant_independent is None
                    and r.user_id not in ctx.partner_users
                ),
            )
        )
    return out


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


async def unrecorded_membership_ids(db: AsyncSession, org_id: uuid.UUID) -> set[uuid.UUID]:
    """The membership ids of ``org_id``'s active admins who are dependent
    only because their grant has no recorded source (the roster's
    ``independence_unrecorded`` flag)."""
    return {s.membership_id for s in await admin_standings(db, org_id) if s.unrecorded}


async def is_owner_or_independent_admin(
    db: AsyncSession, org_id: uuid.UUID, membership_id: uuid.UUID | None
) -> bool:
    """Whether the member acting through ``membership_id`` is the workspace's
    owner-root or one of its independent admins: who may confirm an admin as
    the client's own, re-confirm or discard a suspended setting, release held
    roles or claim ownership. An owner a partner named, not yet confirmed,
    or an interim (partner) owner, is not."""
    if membership_id is None:
        return False
    ctx = await _context(db, org_id)
    if ctx.owner_root and ctx.owner_membership_id == membership_id:
        return True
    return membership_id in await independent_membership_ids(db, org_id)


async def user_is_independent(db: AsyncSession, org_id: uuid.UUID, user_id: uuid.UUID) -> bool:
    """:func:`is_owner_or_independent_admin` for an account id."""
    mid = (
        await db.execute(
            select(Membership.id).where(
                Membership.user_id == user_id, Membership.organization_id == org_id
            )
        )
    ).scalar_one_or_none()
    return await is_owner_or_independent_admin(db, org_id, mid)


async def dependent_user_ids(db: AsyncSession, org_id: uuid.UUID) -> set[uuid.UUID]:
    """Everyone in ``org_id`` whose standing is dependent now: every
    partner-path member, and every active admin who is not independent."""
    ctx = await _context(db, org_id)
    out = set(ctx.partner_users)
    out |= {s.user_id for s in await admin_standings(db, org_id) if not s.independent}
    return out


def confirm_client_admin(membership: Membership, *, confirmed_by_id: uuid.UUID) -> None:
    membership.client_confirmed_by_id = confirmed_by_id
    membership.client_confirmed_at = datetime.now(UTC)

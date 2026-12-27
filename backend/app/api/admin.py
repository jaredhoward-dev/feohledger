"""User management endpoints for organization admins."""

import logging
import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Header, HTTPException, Query, status
from pydantic import BaseModel
from sqlalchemy import delete, func, literal, select, text, union_all
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.api.auth import (
    SENSITIVE_STEP_UP_REQUIRED_DETAIL,
    require_sensitive_step_up,
)
from app.api.deps import (
    ALL_ROLES,
    ROLE_ADMIN,
    get_org_id,
    holds_any_permission,
    require_permission,
    require_roles,
    require_still_in_force,
)
from app.api.openapi_refusals import refusal_responses
from app.api.pagination import PaginationParams, pagination_params
from app.api.permissions import (
    ADMIN_ONLY_SYSTEM_ROLES,
    ALL_PERMISSIONS,
    PERM_USER_MANAGE,
    PERMISSION_LABELS,
    effective_permissions,
    money_role,
    permissions_for_role,
    sanitize_permissions,
)
from app.api.refusals import (
    EMAIL_CHECK_THROTTLED_DETAIL,
    EMAIL_IN_OTHER_WORKSPACE_DETAIL,
    EMAIL_IN_THIS_WORKSPACE_DETAIL,
    coded_refusal,
    role_in_use_detail,
    user_delete_open_records_detail,
    user_delete_override_blocked_detail,
)
from app.api.set_password_links import (
    expiry_sentence,
    link_expires_at,
    link_unavailable,
    mint_employee_link,
    require_link_base,
    send_set_password_email,
)
from app.database import get_control_db, get_tenant_engine
from app.models.membership import Membership
from app.models.membership_invitation import (
    INVITATION_VIA_ADMIN,
    MembershipInvitation,
    live_partner_tie,
)
from app.models.organization import Organization
from app.models.user import Role, User, UserRole
from app.schemas.admin import (
    AdminUserListResponse,
    AdminUserResponse,
    ConfirmIndependentRequest,
    CreateRoleRequest,
    CreateUserRequest,
    CreateUserResponse,
    PermissionCatalogEntry,
    ResetUserPasswordResponse,
    RoleResponse,
    UpdateRoleRequest,
    UpdateUserRequest,
    UserDeleteOverrideRequest,
)
from app.schemas.auth import (
    STEP_UP_OPERATION_ADMIN_INDEPENDENCE_CONFIRM,
    STEP_UP_OPERATION_ADMIN_ROLE_GRANT,
    STEP_UP_OPERATION_ROLE_PERMISSIONS_UPDATE,
    STEP_UP_OPERATION_USER_DELETE_OVERRIDE,
    MFAStepUpRequest,
)
from app.services import (
    admin_independence,
    config_suspension,
    control_review,
    email_budget,
    email_change,
    membership_invitations,
    partner_rehoming,
    partner_staff,
    password_reset,
    workspace_owner,
)
from app.services.account_address import set_account_email
from app.services.admin_lockout import (
    LAST_ADMIN_MESSAGE,
    LastAdminLockout,
    guard_against_last_admin_lockout,
)
from app.services.audit_dispatch import dispatch_auth_audit, record_auth_audit_or_raise
from app.services.email_adapters import EmailMessage
from app.services.identity_provisioning import HELD_HERE, email_holder
from app.services.member_names import is_erased_member, not_erased
from app.services.memberships import (
    add_home_membership,
    assert_no_membership_in_force_elsewhere,
    assert_sole_membership,
    bind_membership,
    bound_members,
    load_listed_member,
    members_query,
    membership_count_any_state,
    remove_membership,
)
from app.services.rate_limit import (
    RateLimitExceeded,
)
from app.services.role_grants import admin_only_system_roles, grant_refusal, holds_admin
from app.services.session_management import revoke_membership_sessions, revoke_user_sessions
from app.services.user_audit import (
    ACCOUNT_EXISTING,
    ACCOUNT_NEW,
    restricted,
    user_deleted_details,
    user_updated_details,
)
from app.services.workspace_locks import (
    LOCK_ATTEMPTS,
    AddressKeepsChanging,
    hold_invitation_rows,
    hold_people,
)
from app.utils.emails import email_matches, normalize_email
from app.utils.search import ilike_contains
from app.utils.tenant_urls import tenant_base_url

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/admin", tags=["admin"])


def _grants_admin(roles) -> bool:
    """Whether ``roles`` include the system ``admin`` role."""
    return any(r.name == ROLE_ADMIN and r.organization_id is None for r in roles)


def _role_to_response(role: Role) -> RoleResponse:
    # System role → its static default permission set; custom role → its stored
    # (sanitized) list. `effective_permissions` over a single role yields the
    # same union, so it's the one place this resolution lives.
    perms = effective_permissions([role])
    return RoleResponse(
        id=str(role.id),
        name=role.name,
        description=role.description,
        is_system=role.organization_id is None,
        admin_only=role.organization_id is None and role.name in ADMIN_ONLY_SYSTEM_ROLES,
        # Sort by catalog order for a stable, predictable UI.
        permissions=[p for p in ALL_PERMISSIONS if p in perms],
    )


def _member_active(user: User) -> bool:
    """Whether the person may act in the workspace their bound membership is
    in (#614 Phase 2): the workspace has not ended the membership AND the
    account is not switched off. What `is_active` means on this API."""
    return bool(user.is_active and user.membership.is_active)


def _user_to_response(
    user: User,
    *,
    via_partner: str | None = None,
    owner_membership_id: uuid.UUID | None = None,
    owner_named_by: str | None = None,
    independent_ids: set | None = None,
    unrecorded_ids: set | None = None,
    rehomable_ids: set | None = None,
) -> AdminUserResponse:
    membership = user.membership
    pending = membership.accepted_at is None
    is_owner = owner_membership_id is not None and membership.id == owner_membership_id
    return AdminUserResponse(
        id=str(user.id),
        email=user.email,
        full_name=user.full_name,
        is_active=_member_active(user),
        # The membership's own roles: a held role is still held, and shown
        # as held (`held_roles`), not hidden.
        roles=[_role_to_response(r) for r in membership.roles],
        held_roles=(
            sorted(r.name for r in membership.roles if money_role(r))
            if membership.roles_held_at is not None
            else []
        ),
        created_at=user.created_at.isoformat() if user.created_at else "",
        pending=pending,
        invite_expires_at=(
            membership.invite_expires_at.isoformat()
            if pending and membership.invite_expires_at
            else None
        ),
        via_partner=via_partner,
        is_owner=is_owner,
        owner_named_by=owner_named_by if is_owner else None,
        independent=bool(independent_ids and membership.id in independent_ids),
        independence_unrecorded=bool(unrecorded_ids and membership.id in unrecorded_ids),
        can_rehome=bool(rehomable_ids and user.id in rehomable_ids),
    )


async def _member_response(
    db: AsyncSession, org_id: uuid.UUID, user: User, *, caller: User
) -> AdminUserResponse:
    """One member's roster row as ``caller`` sees it, with its owner and
    independence flags."""
    independent_ids, unrecorded_ids = await _standing_ids(db, org_id)
    return _user_to_response(
        user,
        owner_membership_id=await workspace_owner.owner_membership_id(db, org_id),
        owner_named_by=await workspace_owner.owner_named_by(db, org_id),
        independent_ids=independent_ids,
        unrecorded_ids=unrecorded_ids,
        rehomable_ids=await partner_rehoming.offered_to(db, org_id, caller),
    )


async def _standing_ids(db: AsyncSession, org_id: uuid.UUID) -> tuple[set, set]:
    """The roster's independent admins, and the dependent ones whose grant
    has no recorded source (decisions §703), from one read."""
    standings = await admin_independence.admin_standings(db, org_id)
    return (
        {s.membership_id for s in standings if s.independent},
        {s.membership_id for s in standings if s.unrecorded},
    )


def _invitation_to_response(
    invitation: MembershipInvitation,
    roles: list[Role],
    *,
    via_partner: str | None = None,
    owner_invitation_held: bool = False,
) -> AdminUserResponse:
    """A pending invitation as a roster row, in exactly the shape of a member
    just added with a new address (#614 Phase 3, decisions §703).

    The roster must not tell an admin which addresses already had an account
    somewhere: a new address becomes an account that has not signed in yet, an
    existing one becomes an invitation that has not been accepted yet, and the
    two rows read alike (``is_active``: not deactivated by this workspace;
    the name the admin typed; the roles they chose). Nothing of the invited
    account is read for it.
    """
    return AdminUserResponse(
        id=str(invitation.id),
        email=invitation.email,
        full_name=invitation.full_name,
        is_active=invitation.is_active,
        roles=[_role_to_response(r) for r in roles],
        created_at=invitation.created_at.isoformat() if invitation.created_at else "",
        pending=True,
        invite_expires_at=invitation.expires_at.isoformat() if invitation.expires_at else None,
        via_partner=via_partner,
        owner_invitation_held=owner_invitation_held,
    )


class _InvitedTarget:
    """What the target-authority guard reads off an invitation: its id and the
    roles it would grant. Modifying an invitation that would make someone an
    admin needs the same authority as modifying an admin."""

    def __init__(self, invitation: MembershipInvitation, roles: list[Role]) -> None:
        self.id = invitation.id
        self.roles = roles


async def _pending_invitation(
    db: AsyncSession, org_id: uuid.UUID, row_id: uuid.UUID
) -> MembershipInvitation | None:
    """The roster row ``row_id`` when it is a pending invitation of this
    workspace rather than a member (the admin user endpoints address both by
    the same id space, so an invitation is managed like the row it looks like)."""
    return await membership_invitations.pending_in(db, org_id, row_id)


async def _hold_invitation(
    db: AsyncSession, invitation: MembershipInvitation, *, current_user: User, org_id: uuid.UUID
) -> MembershipInvitation:
    """Lock what a change to a pending invitation needs, in the order an
    acceptance and a removal use, and read it again (decisions §884): the
    accounts it names and the caller's, by id; the workspace; the invitation
    last. After the step-up, whose commit (a passkey's) would release them.

    404 when it was accepted, withdrawn or deleted meanwhile; the caller is
    judged again too. The workspace ``FOR UPDATE`` when it is an owner's
    invitation, whose withdrawal writes who the workspace waits for."""
    from app.tenant import lock_organization

    invitation_id = invitation.id
    await hold_people(db, *_invitation_accounts(invitation, current_user))
    if invitation.makes_owner:
        await lock_organization(db, await _load_org(db, org_id))
    else:
        await _lock_org_row(db, org_id)
    await require_still_in_force(
        db, current_user, lambda u: holds_any_permission(u, {PERM_USER_MANAGE})
    )
    held = await _pending_invitation(db, org_id, invitation_id)
    if held is None:
        raise HTTPException(status_code=404, detail="User not found")
    return held


def _invitation_accounts(invitation: MembershipInvitation, caller: User) -> set[uuid.UUID]:
    named = {caller.id, invitation.invited_by_id, invitation.invited_user_id}
    return {account_id for account_id in named if account_id is not None}


async def _unlocked_invitation(
    db: AsyncSession, org_id: uuid.UUID, row_id: uuid.UUID
) -> MembershipInvitation:
    """The pending invitation behind roster row ``row_id``, or 404. Not locked:
    :func:`_hold_invitation` does that."""
    found = await membership_invitations.pending_unlocked(db, org_id, [row_id])
    if not found:
        raise HTTPException(status_code=404, detail="User not found")
    return found[0]


async def _partner_names(
    db: AsyncSession, org_id: uuid.UUID, member_ids: list, invitations: list
) -> dict:
    """Roster row id → the name of the partner whose invitation brought (or
    would bring) that person in."""
    out: dict = {}
    partner_ids = {inv.partner_org_id for inv in invitations if inv.partner_org_id}
    joined = []
    if member_ids:
        joined = (
            await db.execute(
                select(
                    MembershipInvitation.accepted_user_id, MembershipInvitation.partner_org_id
                ).where(
                    MembershipInvitation.organization_id == org_id,
                    MembershipInvitation.accepted_user_id.in_(member_ids),
                    live_partner_tie(),
                )
            )
        ).all()
        partner_ids |= {p for _u, p in joined if p}
    if not partner_ids:
        return out
    names = dict(
        (
            await db.execute(
                select(Organization.id, Organization.name).where(Organization.id.in_(partner_ids))
            )
        ).all()
    )
    for user_id, partner_id in joined:
        if partner_id in names:
            out[user_id] = names[partner_id]
    for inv in invitations:
        if inv.partner_org_id in names:
            out[inv.id] = names[inv.partner_org_id]
    return out


@router.get("/users", response_model=AdminUserListResponse)
async def list_users(
    db: AsyncSession = Depends(get_control_db),
    # user.manage defaults to admin-only (unchanged) — matches the mutating
    # /users routes below. A custom role holding only user.manage still needs
    # to SEE the roster it's allowed to manage.
    user: User = Depends(require_permission(PERM_USER_MANAGE)),
    org_id: uuid.UUID = Depends(get_org_id),
    search: str | None = Query(None, description="Filter by full_name or email (case-insensitive)"),
    pagination: PaginationParams = Depends(pagination_params),
):
    # The workspace's members (#614 Phase 2), removed ones included so an
    # admin can see and reactivate them; each bound to its membership here, so
    # the roles listed are this workspace's. Pending invitations (Phase 3) are
    # rows of the same roster, ordered and paged with the members: an
    # invitation is how an address that already has an account is added, and
    # listing it apart would tell the admin which addresses those were
    # (decisions §703).
    member_filters = []
    invite_filters = []
    if search and search.strip():
        term = search.strip()
        member_filters.append(
            ilike_contains(User.full_name, term) | ilike_contains(User.email, term)
        )
        invite_filters.append(
            ilike_contains(MembershipInvitation.full_name, term)
            | ilike_contains(MembershipInvitation.email, term)
        )

    rows = union_all(
        select(
            User.id.label("id"),
            User.created_at.label("created_at"),
            literal("member").label("kind"),
        )
        .select_from(Membership)
        .join(User, User.id == Membership.user_id)
        # An erased account is not listed (decisions §738): the same
        # predicate `members_query` applies, here so the total and the pages
        # agree with the rows loaded below.
        .where(Membership.organization_id == org_id, not_erased(), *member_filters),
        select(
            MembershipInvitation.id.label("id"),
            MembershipInvitation.created_at.label("created_at"),
            literal("invitation").label("kind"),
        ).where(
            MembershipInvitation.organization_id == org_id,
            MembershipInvitation.accepted_at.is_(None),
            MembershipInvitation.revoked_at.is_(None),
            *invite_filters,
        ),
    ).subquery()

    total = int((await db.execute(select(func.count()).select_from(rows))).scalar() or 0)
    page = (
        await db.execute(
            select(rows.c.id, rows.c.kind)
            .order_by(rows.c.created_at.desc(), rows.c.id.desc())
            .offset(pagination.offset)
            .limit(pagination.limit)
        )
    ).all()

    member_ids = [row.id for row in page if row.kind == "member"]
    invite_ids = [row.id for row in page if row.kind == "invitation"]
    members = (
        {
            u.id: u
            for u in await bound_members(
                db, members_query(org_id, active_only=False).where(User.id.in_(member_ids))
            )
        }
        if member_ids
        else {}
    )
    invitations = (
        {
            inv.id: inv
            for inv in (
                await db.execute(
                    select(MembershipInvitation).where(MembershipInvitation.id.in_(invite_ids))
                )
            )
            .scalars()
            .all()
        }
        if invite_ids
        else {}
    )
    # "Via partner X" (admin review U3): who came in through a partner's
    # invitation, and which partner a pending one is from.
    partner_names = await _partner_names(db, org_id, member_ids, list(invitations.values()))
    owner_mid = await workspace_owner.owner_membership_id(db, org_id)
    owner_named_by = await workspace_owner.owner_named_by(db, org_id)
    independent_ids, unrecorded_ids = await _standing_ids(db, org_id)
    rehomable_ids = await partner_rehoming.offered_to(db, org_id, user)
    items: list[AdminUserResponse] = []
    for row in page:
        if row.kind == "member" and row.id in members:
            items.append(
                _user_to_response(
                    members[row.id],
                    via_partner=partner_names.get(row.id),
                    owner_membership_id=owner_mid,
                    owner_named_by=owner_named_by,
                    independent_ids=independent_ids,
                    unrecorded_ids=unrecorded_ids,
                    rehomable_ids=rehomable_ids,
                )
            )
        elif row.kind == "invitation" and row.id in invitations:
            inv = invitations[row.id]
            items.append(
                _invitation_to_response(
                    inv,
                    await membership_invitations.invited_roles(db, inv),
                    via_partner=partner_names.get(inv.id),
                    owner_invitation_held=await _owner_invitation_held_from(db, inv, user),
                )
            )
    return AdminUserListResponse(
        items=items,
        total=total,
        page=pagination.page,
        page_size=pagination.page_size,
    )


@router.get("/roles", response_model=list[RoleResponse])
async def list_roles(
    db: AsyncSession = Depends(get_control_db),
    # Read-only and needed by a user.manage-only holder to populate the role
    # picker on user create/update (`POST/PATCH /admin/users` already accept
    # `role_names`, gated by the grant/mutation guards below — not by this
    # read). Role CRUD (`POST/PATCH/DELETE /admin/roles` below) stays
    # require_roles(ROLE_ADMIN): minting/editing a role definition can bundle
    # ANY catalog permission (including ones the definer doesn't hold), which
    # is a materially stronger capability than assigning an EXISTING role to a
    # user — see `_authorize_role_grant`'s docstring. Listing existing roles
    # carries no such risk.
    user: User = Depends(require_permission(PERM_USER_MANAGE)),
    org_id: uuid.UUID = Depends(get_org_id),
):
    """System roles + this org's custom roles. The four built-ins
    (organization_id IS NULL) gate hardcoded routes; custom rows are
    org-scoped."""
    result = await db.execute(
        select(Role)
        .where((Role.organization_id.is_(None)) | (Role.organization_id == org_id))
        .order_by(Role.organization_id.is_not(None), Role.name)
    )
    return [_role_to_response(r) for r in result.scalars().all()]


@router.get("/permissions", response_model=list[PermissionCatalogEntry])
async def list_permission_catalog(
    # Static data, no DB read, PII-free — the same low-risk profile as
    # `GET /admin/roles` above. Primarily the /admin/roles editor's companion
    # (which stays admin-only), but a user.manage-only holder legitimately
    # reaches this too since `GET /admin/roles` already echoes each role's
    # permission KEYS on `RoleResponse.permissions` — this is only the
    # key→label lookup for rendering them, not a new grant of any kind.
    user: User = Depends(require_permission(PERM_USER_MANAGE)),
):
    """The granular-permission catalog (key + human label), in display order.

    Drives the permission checkboxes in the /admin/roles create/edit modal so
    the frontend never hardcodes the catalog; also usable anywhere a role's
    permission keys (already visible via `GET /admin/roles`) need a human
    label. Static data, no DB read."""
    return [
        PermissionCatalogEntry(key=key, label=PERMISSION_LABELS[key]) for key in ALL_PERMISSIONS
    ]


@router.post(
    "/roles",
    response_model=RoleResponse,
    status_code=status.HTTP_201_CREATED,
    responses=refusal_responses(
        {
            400: "The role name is empty or reserved, or the second factor did not verify.",
            409: "The workspace already has a role with this name.",
        }
    ),
)
async def create_role(
    body: CreateRoleRequest,
    db: AsyncSession = Depends(get_control_db),
    user: User = Depends(require_roles(ROLE_ADMIN)),
    org_id: uuid.UUID = Depends(get_org_id),
    host: Annotated[str | None, Header()] = None,
):
    """Mint a custom role for this org. The name must not collide with a
    system role, since the route-level RBAC gates would silently treat the
    custom role as the built-in one.

    A custom role grants exactly the granular permissions in `body.permissions`
    (sanitized to the catalog). With an empty list it's an inert organizational
    label, exactly as before this layer; with permissions it lets the org SPLIT
    fraud-sensitive duties (e.g. approve invoices but not execute payments). See
    roadmap "Granular permissions / segregation of duties" + docs/authentication.md
    § RBAC."""
    name = body.name.strip()
    if not name:
        raise HTTPException(status_code=400, detail="Role name cannot be empty")
    if name in ALL_ROLES:
        raise HTTPException(status_code=400, detail=f"'{name}' is a reserved system role name")
    # Per-org uniqueness on (name, organization_id) — DB enforces it via
    # uq_roles_name_org, but we 409 explicitly so the UI can show a clean
    # message instead of an IntegrityError surfaced as 500.
    existing = await db.execute(
        select(Role).where(Role.name == name, Role.organization_id == org_id)
    )
    if existing.scalar_one_or_none():
        raise HTTPException(status_code=409, detail="Role name already exists for this org")

    # A role born holding catalog permissions confers them on everyone it is
    # later assigned to, so minting one is proved with a second factor, after
    # the request is known to be valid and before anything is written
    # (decisions §678). An inert label (no permissions) asks for nothing.
    permissions = sanitize_permissions(body.permissions)
    step_up_proof = await _require_role_permissions_step_up(
        user, body.step_up, frozenset(permissions), db=db, host=host
    )

    role = Role(
        name=name,
        description=body.description,
        organization_id=org_id,
        permissions=permissions,
    )
    db.add(role)
    await db.flush()
    await control_review.record_bank_change_role(db, role=role, before=None, writer=user)
    await db.commit()
    await db.refresh(role)

    await dispatch_auth_audit(
        organization_id=org_id,
        actor_id=user.id,
        action="role.created",
        entity_id=role.id,
        details={
            "name": role.name,
            "permissions": role.permissions,
            **({"step_up": step_up_proof} if step_up_proof else {}),
        },
    )

    return _role_to_response(role)


@router.patch(
    "/roles/{role_id}",
    response_model=RoleResponse,
    responses=refusal_responses(
        {400: "The second factor did not verify.", 404: "No such custom role in this workspace."}
    ),
)
async def update_role(
    role_id: uuid.UUID,
    body: UpdateRoleRequest,
    db: AsyncSession = Depends(get_control_db),
    user: User = Depends(require_roles(ROLE_ADMIN)),
    org_id: uuid.UUID = Depends(get_org_id),
    host: Annotated[str | None, Header()] = None,
):
    """Edit a custom role — its description and/or granular permissions. The
    name is immutable (it's referenced by approval-chain configs) and system
    roles are read-only entirely (renaming `admin` would silently break every
    `require_roles(ROLE_ADMIN)` gate; their permissions come from the static
    default map, not this column)."""
    role = (await db.execute(select(Role).where(Role.id == role_id))).scalar_one_or_none()
    if not role:
        raise HTTPException(status_code=404, detail="Role not found")
    if role.organization_id is None:
        raise HTTPException(status_code=403, detail="System roles cannot be edited")
    if role.organization_id != org_id:
        raise HTTPException(status_code=404, detail="Role not found")

    # A provided list (even empty) replaces the grants; omitting it (None)
    # leaves them untouched. Sanitized to the known catalog, then compared as a
    # set — order is not a change.
    new_permissions = (
        sanitize_permissions(body.permissions) if body.permissions is not None else None
    )
    # Adding a catalog permission widens what every current holder of the role
    # can do, so it is proved with a second factor before anything is applied
    # (decisions §678). Removing one, or re-saving the same set, asks for
    # nothing.
    step_up_proof = await _require_role_permissions_step_up(
        user,
        body.step_up,
        frozenset(new_permissions or ()) - frozenset(sanitize_permissions(role.permissions)),
        db=db,
        host=host,
    )

    # Named in the audit row only when the value actually DIFFERS — the same
    # rule `update_user` follows (#566): the role editor resends both fields on
    # every save, and a trail that names a re-sent permission list as changed
    # claims a grant change that never happened.
    changed_fields = []
    if body.description is not None and body.description != role.description:
        role.description = body.description
        changed_fields.append("description")
    if new_permissions is not None and set(new_permissions) != set(role.permissions or []):
        had = role.permissions
        role.permissions = new_permissions
        changed_fields.append("permissions")
        await control_review.record_bank_change_role(db, role=role, before=had, writer=user)
    await db.commit()
    await db.refresh(role)

    if changed_fields:
        await dispatch_auth_audit(
            organization_id=org_id,
            actor_id=user.id,
            action="role.updated",
            entity_id=role.id,
            details={
                "changed_fields": changed_fields,
                "permissions": role.permissions if "permissions" in changed_fields else None,
                **({"step_up": step_up_proof} if step_up_proof else {}),
            },
        )

    return _role_to_response(role)


@router.delete(
    "/roles/{role_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    responses=refusal_responses(
        {404: "No such custom role in this workspace.", 409: "Members still hold the role."}
    ),
)
async def delete_role(
    role_id: uuid.UUID,
    db: AsyncSession = Depends(get_control_db),
    user: User = Depends(require_roles(ROLE_ADMIN)),
    org_id: uuid.UUID = Depends(get_org_id),
):
    """Delete a custom role. Refuses if any user still holds it (409 with
    `users_count`) so the operator can detach it first instead of leaving
    orphaned UserRole rows. System roles are protected."""
    role = (await db.execute(select(Role).where(Role.id == role_id))).scalar_one_or_none()
    if not role:
        raise HTTPException(status_code=404, detail="Role not found")
    if role.organization_id is None:
        raise HTTPException(status_code=403, detail="System roles cannot be deleted")
    if role.organization_id != org_id:
        raise HTTPException(status_code=404, detail="Role not found")

    # Counted as the roster counts people: a grant on an erased account's
    # tombstone is held by nobody an admin can see or edit (decisions §738),
    # so it does not hold the role. The erasure removes such grants itself;
    # one left by an erasure from before it did goes with the role below,
    # and only such a one: a grant made to a member between the count and
    # the delete still fails the role's foreign key, as it always did.
    in_use = (
        await db.execute(
            select(func.count())
            .select_from(UserRole)
            .join(Membership, Membership.id == UserRole.membership_id)
            .join(User, User.id == Membership.user_id)
            .where(
                UserRole.role_id == role_id,
                Membership.organization_id == org_id,
                not_erased(),
            )
        )
    ).scalar() or 0
    if in_use:
        raise HTTPException(
            status_code=409,
            detail=role_in_use_detail(in_use),
        )

    role_name = role.name
    await db.execute(
        delete(UserRole).where(
            UserRole.role_id == role_id,
            UserRole.membership_id.in_(
                select(Membership.id)
                .join(User, User.id == Membership.user_id)
                .where(Membership.organization_id == org_id, ~not_erased())
            ),
        )
    )
    await db.delete(role)
    await config_suspension.record_removed(
        db,
        org_id=org_id,
        kind=config_suspension.KIND_CONTROL,
        item_key=f"{control_review.BANK_CHANGE_ROLE_PREFIX}{role_id}",
    )
    await db.commit()

    await dispatch_auth_audit(
        organization_id=org_id,
        actor_id=user.id,
        action="role.deleted",
        entity_id=role_id,
        details={"name": role_name},
    )

    return None


# The grant rule lives in `services/role_grants` (shared with the invitation
# acceptance, #614 Phase 3); these names stay for the callers here.
_admin_only_system_roles = admin_only_system_roles


def _granted_roles(user) -> list:
    """Every role ``user``'s bound membership was granted, held or not
    (`User.granted_roles`): what an edit diffs against and the trail
    records. A fake without the property reads its ``roles``."""
    granted = getattr(user, "granted_roles", None)
    return list(user.roles if granted is None else granted)


def _step_up_gated_roles(roles: object) -> frozenset[str]:
    """The names among ``roles`` whose grant needs a second factor (§678).

    Two kinds: a name-gated system role (``ADMIN_ONLY_SYSTEM_ROLES``), and a
    custom role holding any catalog permission. The catalog IS the sensitive
    set (``permissions.py``: "the sensitive, splittable set"), so a custom
    role with ``payment.execute`` or ``user.manage`` is as much a grant of
    authority as ``ap_manager``; only an inert label (no permissions) is not.
    Names are unique per org and a custom role can never carry a system name,
    so the name identifies the role in the "already held" subtraction.
    """
    out: set[str] = set(_admin_only_system_roles(roles))
    for r in roles or ():
        if r.organization_id is not None and permissions_for_role(
            name=r.name, organization_id=r.organization_id, permissions=r.permissions
        ):
            out.add(r.name)
    return frozenset(out)


_holds_admin = holds_admin


def _authorize_role_grant(caller: User, roles_to_grant: list[Role]) -> None:
    """Refuse a privilege-escalating role assignment (issue #158): the rule is
    `services/role_grants.grant_refusal`, answered here as the 403."""
    detail = grant_refusal(caller, roles_to_grant)
    if detail is not None:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=detail)


async def _require_role_grant_step_up(
    caller: User,
    step_up: MFAStepUpRequest | None,
    granting: frozenset[str],
    *,
    db: AsyncSession,
    host: str | None,
) -> str | None:
    """Demand a second-factor proof when a request GRANTS a gated role.

    ``granting`` is the set of ``_step_up_gated_roles`` names the request adds
    to the account (on create: every one it names; on update: those the
    account did not already hold) — a name-gated system role, or a custom role
    holding catalog permissions. Empty → no step-up, ``None``. Otherwise the
    caller's ``require_sensitive_step_up`` proof kind, for the audit row.

    Runs after ``_authorize_role_grant`` (a caller who may not grant the role
    is refused outright, never prompted) and before anything is written or
    locked: a passkey proof commits the control-plane session to persist its
    signature counter, which would otherwise land a half-built change and
    release the last-admin lock (decisions §678).
    """
    if not granting:
        return None
    return await require_sensitive_step_up(
        caller,
        step_up,
        db=db,
        operation=STEP_UP_OPERATION_ADMIN_ROLE_GRANT,
        host=host,
    )


async def _require_role_permissions_step_up(
    caller: User,
    step_up: MFAStepUpRequest | None,
    adding: frozenset[str],
    *,
    db: AsyncSession,
    host: str | None,
) -> str | None:
    """Demand a second-factor proof when a role write ADDS catalog permissions.

    ``adding`` is the sanitized permissions the write gives the role that it
    did not hold (on create: all of them). Empty → ``None``. Runs after the
    request is validated and before anything is written, as the grant step-up
    does: a passkey proof commits the control-plane session (decisions §678).
    """
    if not adding:
        return None
    return await require_sensitive_step_up(
        caller,
        step_up,
        db=db,
        operation=STEP_UP_OPERATION_ROLE_PERMISSIONS_UPDATE,
        host=host,
    )


async def _lookup_grantable_roles(
    db: AsyncSession, org_id: uuid.UUID, role_names: list[str]
) -> list[Role]:
    """System roles + this org's custom roles named in ``role_names``.

    Restricted so an admin from one org can't grant a role minted by another.
    """
    if not role_names:
        return []
    result = await db.execute(
        select(Role).where(
            Role.name.in_(role_names),
            (Role.organization_id.is_(None)) | (Role.organization_id == org_id),
        )
    )
    return list(result.scalars().all())


def _authorize_target_mutation(caller: User, target: User) -> None:
    """Refuse a mutation of an account that outranks the caller.

    ``_authorize_role_grant`` stops a ``user.manage`` holder from handing OUT
    authority they don't hold. This is the other half: it stops them from
    seizing authority that already sits on someone else's account. Resetting an
    org admin's password (the actor chooses the value, so the complexity check
    cannot help), deactivating them, moving their email to an address the actor
    controls, stripping their roles, deleting them, or force-logging them out
    are each a takeover or denial-of-service primitive that a permission scoped
    to "manage users" must not confer.

    Same rule as the grant guard, turned around onto the TARGET — one rule, two
    directions, so neither can drift:

    * An account holding a system role in ``ADMIN_ONLY_SYSTEM_ROLES`` (``admin``,
      ``ap_manager``, ``cfo``) may only be acted on by an admin. Those roles carry
      authority by role NAME that the permission subset check below can't see —
      a CFO's account is the CFO sign-off (``docs/decisions.md`` §661).
    * The target's effective *catalog* permissions must be a subset of the
      caller's — you can never mutate an account that can do more than you.

    Self-mutation always passes: acting on your own account confers nothing you
    don't already hold, and an admin acting on an admin passes the first check.
    """
    if target is caller or (
        getattr(target, "id", None) is not None and target.id == getattr(caller, "id", None)
    ):
        return
    held = _admin_only_system_roles(_granted_roles(target))
    if held and not _holds_admin(caller):
        if ROLE_ADMIN in held:
            detail = "Only an admin may modify an admin account."
        else:
            names = ", ".join(sorted(held))
            detail = f"Only an admin may modify an account holding the {names} role."
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=detail)

    target_perms = effective_permissions(_granted_roles(target))
    caller_perms = getattr(caller, "effective_permissions", None)
    if caller_perms is None:
        caller_perms = effective_permissions(caller.roles)
    if not target_perms <= set(caller_perms):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="You cannot modify a user who holds permissions you do not hold.",
        )


#: Budget on what tells an admin an address already has an account elsewhere,
#: per acting workspace (`docs/decisions.md` §291, §703). Since #614 Phase 3 an
#: admin adding such an address INVITES it, and the add answers exactly as a
#: new address does; but the workspace's own records then differ (its audit
#: trail truthfully says "invited", and the row is managed as an invitation),
#: so each such invitation still spends one unit, as the old refusal did, and
#: so does a rename refused because the address is taken elsewhere. Generous
#: for a real admin, tight for a sweep. Per WORKSPACE rather than per user, so
#: minting extra user-managers does not widen it.
EMAIL_COLLISION_SCOPE = email_budget.SCOPE
EMAIL_COLLISION_LIMIT = email_budget.LIMIT
EMAIL_COLLISION_WINDOW_SECONDS = email_budget.WINDOW_SECONDS


async def _lock_org_for_adds(db: AsyncSession, org_id: uuid.UUID, caller_id: uuid.UUID) -> None:
    """The caller's account ``FOR KEY SHARE``, then the workspace: the order a
    removal of the caller or a closure takes the two in (decisions §877)."""
    await hold_people(db, caller_id)
    await _lock_org_row(db, org_id)


async def _lock_org_row(db: AsyncSession, org_id: uuid.UUID) -> None:
    """``FOR NO KEY UPDATE`` on the workspace row, held to the commit: writes
    to its roster serialize, and with the last-admin guard, which takes the
    same lock. The accounts the write names are held first."""
    await db.execute(
        select(Organization.id).where(Organization.id == org_id).with_for_update(key_share=True)
    )


async def _reserve_email_budget(org_id: uuid.UUID, email: str) -> email_budget.Reservation:
    """Reserve ``email``'s place in this workspace's budget BEFORE any lookup
    (atomic, per distinct address, `services/email_budget`): a throttled
    sweep learns nothing more, and once spent EVERY add and email rename of a
    new address waits, a free one included: refusing only the taken ones
    would make the 429 itself the oracle. The caller keeps it when the answer
    met an account elsewhere and releases it otherwise."""
    try:
        return await email_budget.reserve(org_id, email, limit=EMAIL_COLLISION_LIMIT)
    except RateLimitExceeded as exc:
        # Said in words, so an admin onboarding people knows why and that it
        # lifts on its own.
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail=EMAIL_CHECK_THROTTLED_DETAIL,
            headers=exc.headers,
        ) from exc


async def _spend_email_budget(org_id: uuid.UUID, email: str) -> None:
    await email_budget.spend(org_id, email)


async def _refuse_taken_email(
    db: AsyncSession,
    org_id: uuid.UUID,
    email: str,
    *,
    exclude_user_id: uuid.UUID | None = None,
) -> None:
    """409 when a RENAME's new address already names an account — a member of
    this workspace, or an account elsewhere.

    Two coded refusals, because they need different actions: an address in
    THIS workspace is a user the admin can already see and edit; one held
    elsewhere cannot be taken over by renaming someone else's account onto it.
    The second names no workspace and no account, and spends the budget above.
    """
    reservation = await _reserve_email_budget(org_id, email)
    try:
        await _refuse_held_email(db, org_id, email, exclude_user_id=exclude_user_id)
    except HTTPException as exc:
        if exc.detail == EMAIL_IN_OTHER_WORKSPACE_DETAIL:
            await reservation.keep()
        raise
    finally:
        await reservation.release()


async def _refuse_held_email(
    db: AsyncSession,
    org_id: uuid.UUID,
    email: str,
    *,
    exclude_user_id: uuid.UUID | None = None,
) -> None:
    """The lookup half of :func:`_refuse_taken_email`, without the budget gate.

    Also what a rename that lost the race to the database answers with: a
    concurrent writer took the address between the pre-check and the flush,
    and `uq_users_email_lower` refused it (§475) — the same coded 409 the
    pre-check would have given a moment later, never a 500."""
    holder = await email_holder(db, email, org_id, exclude_user_id=exclude_user_id)
    if holder is None:
        return
    if holder == HELD_HERE:
        raise HTTPException(status_code=409, detail=EMAIL_IN_THIS_WORKSPACE_DETAIL)
    await _spend_email_budget(org_id, email)
    raise HTTPException(status_code=409, detail=EMAIL_IN_OTHER_WORKSPACE_DETAIL)


async def _guard_against_last_admin_lockout(
    db: AsyncSession,
    *,
    org_id: uuid.UUID,
    target: User,
    was_active: bool,
    previous_role_names: list[str],
    new_is_active: bool,
    new_role_names: list[str],
) -> None:
    """Refuse (409) a mutation that would leave the org with zero active admins.

    `_authorize_target_mutation` only stops a caller from seizing authority
    on SOMEONE ELSE's account — self-mutation always passes it, so it does
    nothing to stop the org's sole admin from removing their own `admin` role
    or deactivating their own account. Either is a one-way door: once the
    last admin is gone, nothing short of a DB fix can create a new one.

    The rule and its serialization live in `services/admin_lockout`, shared
    with SCIM; this wrapper only gives the refusal the admin API's shape. The
    lock it takes is what makes the third-party case real too: two admins
    demoting (or deleting) each other at the same moment each passed the old
    unlocked count, and the org was left with none.
    """
    try:
        await guard_against_last_admin_lockout(
            db,
            org_id=org_id,
            target_id=target.id,
            was_active=was_active,
            previous_role_names=previous_role_names,
            new_is_active=new_is_active,
            new_role_names=new_role_names,
        )
    except LastAdminLockout:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT, detail=LAST_ADMIN_MESSAGE
        ) from None


async def _guard_owner(
    db: AsyncSession,
    *,
    org_id: uuid.UUID,
    target_id: uuid.UUID,
    actor_id: uuid.UUID,
    ends_membership: bool,
    drops_admin: bool,
) -> None:
    """Refuse (coded 409 ``workspace_owner_protected``) a write that would end
    the workspace owner's membership, or take their admin role away when
    someone else acts (decisions §703, Owner model)."""
    try:
        await workspace_owner.guard_owner(
            db,
            org_id,
            target_user_id=target_id,
            actor_user_id=actor_id,
            ends_membership=ends_membership,
            drops_admin=drops_admin,
        )
    except workspace_owner.WorkspaceOwnerProtected as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=exc.detail()) from None


#: `PATCH /admin/users/{id}` no longer sets a password (issue #566,
#: `docs/decisions.md` §276). The request that still carries one gets this coded
#: 422 rather than having the field silently ignored — an old client must learn
#: the reset did NOT happen, not believe it did.
ADMIN_PASSWORD_FIELD_REMOVED = "admin_password_field_removed"

#: The coded 409 for an administrator changing their OWN sign-in address
#: through `PATCH /admin/users/{id}` (decisions §973). Their own address is
#: changed on the Profile page, confirmed from the new mailbox (§952).
OWN_EMAIL_CHANGE_ELSEWHERE = "own_email_change_elsewhere"
OWN_EMAIL_CHANGE_ELSEWHERE_MESSAGE = (
    "Change your own email address from your profile. "
    "You confirm it from the new address before it takes effect."
)

#: The coded 422 an invite or a role edit answers when it leaves the person
#: with no role. An account with no role signs in to a workspace where every
#: page refuses it, so the invite form and the role editors require one and
#: this is the same rule for every other caller. Judged on the roles the names
#: resolve to, so a list of names that are not this workspace's roles is no
#: role either.
USER_ROLES_REQUIRED = "user_roles_required"


#: An address was to be changed and the links already mailed to the old one
#: could not be ended, so nothing was changed (decisions §1004).
MEMBER_EMAIL_CHANGE_UNAVAILABLE = "member_email_change_unavailable"


#: A member was to be reactivated and the links mailed to an address they were
#: moved away from could not be ended (decisions §1004).
MEMBER_REACTIVATION_UNAVAILABLE = "member_reactivation_unavailable"


def _require_a_role(roles: list[Role]) -> None:
    """Refuse a grant set that leaves the person with no role at all."""
    if not roles:
        raise HTTPException(
            status_code=422,
            detail=coded_refusal(USER_ROLES_REQUIRED, "Choose at least one role."),
        )


#: `POST /admin/users/{id}/reset-password` on the caller's own account. A self
#: reset would sign the caller out of the tab they made it from and clear the
#: password of an account whose password they already know — the
#: caller's own path is `POST /api/auth/change-password`.
ADMIN_PASSWORD_RESET_SELF = "admin_password_reset_self"


async def _load_org(db: AsyncSession, org_id: uuid.UUID) -> Organization:
    org_row = (
        await db.execute(select(Organization).where(Organization.id == org_id))
    ).scalar_one_or_none()
    if org_row is None:  # pragma: no cover - get_org_id resolved it
        raise HTTPException(status_code=404, detail="Organization not found")
    return org_row


async def _send_set_password_email(
    org_row: Organization,
    user: User,
    link: str,
    *,
    subject: str,
    lead: str,
) -> None:
    """Mail the account's set-password link to its owner, or raise 502.

    Shared by "Invite User" and the admin password reset so the two cannot
    drift. Required, not best-effort: the email is the link's only channel —
    the API response never carries it, because whoever holds it chooses the
    password (``api/set_password_links``, ``docs/decisions.md`` §283) — so a
    failed send rolls the caller's request back.
    """
    from app.services.email_text import name_for_email

    # The workspace's name and the person's are typed by an admin: one line
    # each, no markup, no link (decisions §703).
    org_name = name_for_email(org_row.name, fallback="your workspace")
    full_name = name_for_email(user.full_name, fallback="there")
    tenant_url = tenant_base_url(org_row.slug, org_row.settings) or None
    await send_set_password_email(
        EmailMessage(
            to=user.email,
            subject=subject.format(org=org_name),
            body_text=(
                f"Hi {full_name},\n\n"
                + lead.format(org=org_name)
                + "\n\n"
                + f"  {link}\n\n"
                + expiry_sentence()
                + " If it has expired, use Forgot password on the sign-in page.\n\n"
                + (f"  URL:      {tenant_url}\n" if tenant_url else "")
                + f"  Email:    {user.email}\n"
            ),
            links=(link, tenant_url) if tenant_url else (link,),
            # Fixed copy: the derived preview would reach the link.
            preheader="Use the link in this email to set your password.",
        ),
        log_ref=f"user={user.id}",
    )


class _AddressTakenMeanwhile(Exception):
    """A new-account insert lost the race to an account created elsewhere."""


@router.post(
    "/users",
    response_model=CreateUserResponse,
    status_code=status.HTTP_201_CREATED,
    responses=refusal_responses(
        {
            400: "The second factor did not verify.",
            404: "The workspace no longer exists.",
            409: "The address already belongs to a member or a pending invitation of this "
            "workspace.",
        }
    ),
)
async def create_user(
    body: CreateUserRequest,
    db: AsyncSession = Depends(get_control_db),
    # user.manage defaults to admin-only (unchanged) — a custom role can be
    # granted user management without inheriting the rest of `admin`.
    user: User = Depends(require_permission(PERM_USER_MANAGE)),
    org_id: uuid.UUID = Depends(get_org_id),
    host: Annotated[str | None, Header()] = None,
):
    """Add someone to this workspace.

    A new address becomes a new account, emailed a set-password link (§283).
    An address that already has an account ELSEWHERE becomes an invitation
    (#614 Phase 3, decisions §703): emailed to that account's own address, it
    grants nothing until the person signs in as that account and accepts it.
    The two answer identically (status, body shape, field meanings, the link's
    lifetime, every refusal), so this endpoint does not tell the admin which
    addresses already had an account or where. Only a member of THIS workspace
    is refused (409 ``email_in_this_workspace``): the admin can already see
    them.
    """
    if not body.role_names:
        raise HTTPException(
            status_code=422,
            detail=coded_refusal(USER_ROLES_REQUIRED, "Choose at least one role."),
        )

    # Case-insensitive, and stored normalized: `users.email` is a login
    # identifier, so `Jane@Acme.com` and `jane@acme.com` are one person
    # (`utils/emails`).
    email = normalize_email(body.email)
    # Every refusal that needs neither the budget nor a lock comes first, the
    # step-up last of them. A request refused here has looked up no account
    # elsewhere, waited for nobody's and reserved nothing, so it neither shows
    # anything about the address nor holds a place others need (§884).
    await _refuse_already_here(db, org_id, email)

    # Nowhere to point a set-password link → refuse before creating anything.
    org_row = await _load_org(db, org_id)
    require_link_base(org_row.slug, org_row.settings)

    # The grant is authorized, and a name-gated one proved with a second
    # factor (a name-gated system role, or a custom role holding catalog
    # permissions), BEFORE the account or invitation exists: a refusal leaves
    # nothing behind, and the step-up's own commit (a passkey's signature
    # counter) has nothing half-built to carry with it (decisions §678). The
    # same for both cases, so neither refusal tells them apart.
    roles = await _lookup_grantable_roles(db, org_id, body.role_names)
    _require_a_role(roles)
    _authorize_role_grant(user, roles)
    step_up_proof = await _require_role_grant_step_up(
        user, body.step_up, _step_up_gated_roles(roles), db=db, host=host
    )

    # Reserved in Redis, atomically, before an account elsewhere is looked up
    # or locked: a burst of parallel adds cannot all pass it before any spends
    # (security review M4).
    reservation = await _reserve_email_budget(org_id, email)
    try:
        return await _add_reserved(
            db,
            body=body,
            email=email,
            roles=roles,
            user=user,
            org_id=org_id,
            org_row=org_row,
            step_up_proof=step_up_proof,
            reservation=reservation,
        )
    finally:
        # Given back unless an account elsewhere was met (`email_budget`).
        await reservation.release()


async def _add_reserved(
    db: AsyncSession,
    *,
    body: CreateUserRequest,
    email: str,
    roles: list[Role],
    user: User,
    org_id: uuid.UUID,
    org_row: Organization,
    step_up_proof: str | None,
    reservation: email_budget.Reservation,
):
    """The rest of :func:`create_user`, under the address's reservation: the
    accounts the new row names, by id, then the workspace (decisions §884), and
    what was decided without them is decided again. After the step-up, whose
    commit (a passkey's) would release a lock taken before it."""
    for _ in range(LOCK_ATTEMPTS):
        try:
            existing, locks = await hold_invitation_rows(
                db,
                sender_id=user.id,
                email=email,
                hold_workspace=lambda: _lock_org_row(db, org_id),
            )
        except AddressKeepsChanging:
            break
        await require_still_in_force(
            db, user, lambda u: holds_any_permission(u, {PERM_USER_MANAGE})
        )
        _authorize_role_grant(user, roles)
        await _refuse_already_here(db, org_id, email)
        if existing is not None:
            await reservation.keep()  # the answer met an account elsewhere: the spend
            return await _invite_existing_account(
                db,
                body=body,
                email=email,
                account=existing,
                roles=roles,
                caller=user,
                org_id=org_id,
                org_row=org_row,
                step_up_proof=step_up_proof,
            )
        try:
            return await _create_new_account(
                db,
                body=body,
                email=email,
                roles=roles,
                caller=user,
                org_id=org_id,
                org_row=org_row,
                step_up_proof=step_up_proof,
            )
        except _AddressTakenMeanwhile:
            # Someone took the address between the lookup and the insert. The
            # locks are given up and taken again, now with that account's: a
            # member here is then the ordinary refusal, anyone else the invite.
            await locks.rollback()
    # Never the reason: it would say the address has an account.
    raise HTTPException(
        status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
        detail="This person could not be added just now. Try again.",
    )


async def _refuse_already_here(db: AsyncSession, org_id: uuid.UUID, email: str) -> None:
    """409 when ``email`` is already here, as a member OR as a pending
    invitation: the same refusal either way, so adding an address a second time
    answers alike whether the first add made an account or an invitation
    (fraudster review H1)."""
    # Asked of this workspace's memberships alone, in one statement: an account
    # elsewhere runs the same queries as no account.
    member_here = await db.execute(
        select(Membership.id).where(
            Membership.organization_id == org_id,
            Membership.user_id.in_(select(User.id).where(email_matches(User.email, email))),
        )
    )
    if member_here.first() is not None or await membership_invitations.pending_for_email(
        db, org_id, email
    ):
        raise HTTPException(status_code=409, detail=EMAIL_IN_THIS_WORKSPACE_DETAIL)


async def _create_new_account(
    db: AsyncSession,
    *,
    body: CreateUserRequest,
    email: str,
    roles: list[Role],
    caller: User,
    org_id: uuid.UUID,
    org_row: Organization,
    step_up_proof: str | None,
) -> CreateUserResponse:
    """The new-address half of "add user": the account, its membership here,
    the roles, and the set-password link."""
    # No password at all: the user chooses their own through the emailed
    # set-password link, so there is nothing for the admin to see or relay and
    # nothing to force-change (`docs/decisions.md` §283). `/auth/login` refuses
    # the account until a password exists — the JIT/SCIM representation.
    new_user = User(
        email=email,
        full_name=body.full_name,
        hashed_password=None,
        organization_id=org_id,
        must_change_password=False,
    )
    # A savepoint, so losing the race to a concurrent create of the same
    # address (any case: the index is on `lower(email)`) leaves the session
    # usable to answer it.
    try:
        async with db.begin_nested():
            db.add(new_user)
            await db.flush()
            # Its membership in this workspace, added by the admin creating it
            # (#614, decisions §682); the roles below are granted on it.
            membership = add_home_membership(db, new_user, invited_by_id=caller.id)
            # Not joined until they first sign in (`deps.get_authenticated_
            # user` stamps it); the roster shows them invited until then.
            membership.accepted_at = None
            membership.invite_expires_at = link_expires_at()
            await db.flush()
    except IntegrityError:
        raise _AddressTakenMeanwhile() from None

    # Assign the roles looked up and authorized above (system roles + this
    # org's custom roles only, so an admin from acme can't grant a role minted
    # by techflow).
    if roles:
        for role in roles:
            db.add(UserRole(membership_id=membership.id, role_id=role.id))
        await db.flush()
    await admin_independence.note_admin_grant(
        db,
        org_id,
        membership,
        had_admin=False,
        has_admin=_grants_admin(roles),
        granted_by_id=caller.id,
        via=admin_independence.GRANT_VIA_MEMBER,
    )

    # An invitation still pending for this address here (sent while it named
    # an account that has since gone) is replaced by this account's row.
    await membership_invitations.withdraw_live_for(db, organization_id=org_id, email=email)

    # Load the grants just written onto the membership and act through it.
    await db.refresh(membership, attribute_names=["roles"])
    new_user = bind_membership(new_user, membership)

    # Mint and send BEFORE the commit: a token-store or email failure raises,
    # and the request's transaction unwinds — no account whose link never
    # arrived. (A token minted for a user the rollback discards resolves to
    # no account, so redeeming it is the same 400 as any dead link.)
    link = await mint_employee_link(
        org_row.slug,
        org_row.settings,
        new_user.id,
        organization_id=org_row.id,
        set_password=True,
    )
    await _send_set_password_email(
        org_row,
        new_user,
        link,
        subject="You've been invited to {org} on FeohLedger",
        lead=(
            "An administrator has created an account for you on {org}'s FeohLedger "
            "workspace. Choose your password with this link:"
        ),
    )
    expires_at = link_expires_at()
    await db.commit()

    await dispatch_auth_audit(
        organization_id=org_id,
        actor_id=caller.id,
        # The same row an existing account's invitation writes; which it
        # was is operator-only (security review M4, decisions §703).
        action="user.invited",
        entity_id=new_user.id,
        details={
            "email": email,
            "role_names": sorted(r.name for r in _granted_roles(new_user)),
            "delivery": "invitation",
            "via": INVITATION_VIA_ADMIN,
            # Only when a gated role was granted (decisions §678).
            **({"step_up": step_up_proof} if step_up_proof else {}),
            **restricted(account=ACCOUNT_NEW, delivery="set_password_link"),
        },
    )

    resp = _user_to_response(new_user)
    return CreateUserResponse(**resp.model_dump(), set_password_link_expires_at=expires_at)


async def _invite_existing_account(
    db: AsyncSession,
    *,
    body: CreateUserRequest,
    email: str,
    account: User,
    roles: list[Role],
    caller: User,
    org_id: uuid.UUID,
    org_row: Organization,
    step_up_proof: str | None,
) -> CreateUserResponse:
    """The existing-account half of "add user" (#614 Phase 3, decisions §703):
    an invitation, mailed to the account's own address, that grants nothing
    until the person signs in as that account and accepts it. Answered in the
    shape of a new account's response; nothing of the account (its name, its
    workspaces, whether it can sign in) is read into the answer."""
    invitation, token = await membership_invitations.issue(
        db,
        organization_id=org_id,
        email=email,
        full_name=body.full_name,
        roles=roles,
        invited_by_id=caller.id,
        via=INVITATION_VIA_ADMIN,
        invited_user_id=account.id,
    )
    # Sent before the commit, as a new account's link is: a failed send is the
    # same 502 and leaves no invitation behind.
    await send_set_password_email(
        await membership_invitations.build_email(
            db, invitation=invitation, token=token, account=account, org=org_row
        ),
        log_ref=f"invitation={invitation.id}",
    )
    await membership_invitations.note_mailed(db, invitation.id, token)
    await db.commit()

    await dispatch_auth_audit(
        organization_id=org_id,
        actor_id=caller.id,
        action="user.invited",
        entity_id=invitation.id,
        details={
            "email": email,
            "role_names": sorted(r.name for r in roles),
            "delivery": "invitation",
            "via": INVITATION_VIA_ADMIN,
            **({"step_up": step_up_proof} if step_up_proof else {}),
            **restricted(account=ACCOUNT_EXISTING),
        },
    )
    resp = _invitation_to_response(invitation, sorted(roles, key=lambda r: r.name))
    return CreateUserResponse(
        **resp.model_dump(), set_password_link_expires_at=invitation.expires_at
    )


@router.patch(
    "/users/{user_id}",
    response_model=AdminUserResponse,
    responses=refusal_responses(
        {
            400: "The second factor did not verify.",
            404: "No such person or pending invitation in this workspace.",
            409: "The change would leave no administrator, the account or invitation is "
            "protected, or the address cannot be used.",
        }
    ),
)
async def update_user(
    user_id: uuid.UUID,
    body: UpdateUserRequest,
    db: AsyncSession = Depends(get_control_db),
    current_user: User = Depends(require_permission(PERM_USER_MANAGE)),
    org_id: uuid.UUID = Depends(get_org_id),
    host: Annotated[str | None, Header()] = None,
):
    # Refused before anything is read: setting a password here let the admin
    # choose (and so permanently know) the value, never forced a change, and —
    # because the Edit form carried the field — let a browser autofill the
    # ADMIN's own saved password into it, so saving an unrelated rename
    # silently reset the target's credential (#566). The reset is its own
    # action now, `POST /admin/users/{id}/reset-password`.
    if body.password is not None:
        raise HTTPException(
            status_code=422,
            detail=coded_refusal(
                ADMIN_PASSWORD_FIELD_REMOVED,
                "Setting a password through this endpoint is no longer supported. "
                "Use POST /api/admin/users/{id}/reset-password to email the user a "
                "link to set a new password.",
            ),
        )

    target = await load_listed_member(db, user_id, org_id, active_only=False)
    if target is None:
        # A pending invitation is a roster row too (decisions §703).
        invitation = await _unlocked_invitation(db, org_id, user_id)
        return await _update_invitation(
            db, invitation, body, current_user=current_user, org_id=org_id, host=host
        )

    # Every branch below except `full_name` either seizes control of the target
    # account (email), disables it (`is_active`), or changes what it can do
    # (`role_names` — including *removing* a role, which the grant guard never
    # sees because it only inspects the roles being granted). Gate them all on
    # the caller out-ranking the target. A rename carries no authority, so it
    # stays open to any `user.manage` holder. Keyed on the field being PRESENT,
    # not on it differing (unlike the apply below): stricter by construction,
    # and no first-party client resends an unchanged sensitive field.
    if body.email is not None or body.is_active is not None or body.role_names is not None:
        _authorize_target_mutation(current_user, target)

    # A new address is the start of a takeover, so three refusals come before
    # any lock: one's own address (changed from the profile, decisions §973),
    # a claim party's, and the owner's, which is the owner's alone to change
    # (decisions §703, Owner model: taking over the owner's account carries
    # the ownership with it).
    email_changes = body.email is not None and normalize_email(body.email) != normalize_email(
        target.email
    )
    if email_changes and target.id == current_user.id:
        # Nobody changes their OWN address here, the owner included: this
        # route asks the new mailbox nothing, and an administrator's session is
        # the one worth most to whoever has borrowed it. The person's own route
        # (`POST /auth/account/email-change`, decisions §952) takes the step-up
        # and a confirmation from the new address. Refused before any lookup of
        # the address, so the answer says nothing about who holds it.
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=coded_refusal(OWN_EMAIL_CHANGE_ELSEWHERE, OWN_EMAIL_CHANGE_ELSEWHERE_MESSAGE),
        )
    if email_changes and await workspace_owner.is_claim_party(db, org_id, target.id):
        # A backed claim's claimant and co-signers too (decisions §709).
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=workspace_owner.ClaimPartyProtected().detail(),
        )
    if email_changes and await workspace_owner.is_owner(db, org_id, target.id):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=workspace_owner.account_protected_detail(),
        )

    # The new role set is looked up and authorized, and a gated role the
    # account does not already hold is proved with a second factor, before the
    # last-admin guard takes its lock and before anything is written: the
    # step-up's own commit (a passkey's signature counter) would release that
    # lock and carry any change already applied (decisions §678). Re-saving a
    # role the account already holds is not a grant and asks for nothing.
    roles: list[Role] = []
    step_up_proof: str | None = None
    if body.role_names is not None:
        roles = await _lookup_grantable_roles(db, org_id, body.role_names)
        # Removing every role is refused like an invite naming none: the
        # account would stay signed in to a workspace that refuses it every
        # page (the create rule, `USER_ROLES_REQUIRED`).
        _require_a_role(roles)
        _authorize_role_grant(current_user, roles)
        step_up_proof = await _require_role_grant_step_up(
            current_user,
            body.step_up,
            _step_up_gated_roles(roles) - _step_up_gated_roles(_granted_roles(target)),
            db=db,
            host=host,
        )

    # Snapshot pre-state so we can decide whether to force-logout the target.
    previous_role_names = sorted(r.name for r in _granted_roles(target))
    was_active = _member_active(target)
    previous_email = target.email

    # Refuse — before touching anything — a mutation that would leave the org
    # with zero active admins. Must run on the pre-mutation snapshot, not
    # `target` in-place, since role/active changes below are applied directly
    # onto the ORM object this same `db` session will flush.
    new_role_names = (
        sorted(set(body.role_names)) if body.role_names is not None else previous_role_names
    )
    new_is_active = body.is_active if body.is_active is not None else was_active
    renames = body.full_name is not None and body.full_name != target.full_name
    if email_changes or renames or (was_active and not new_is_active):
        # The account row before the workspace's, which the guards below take:
        # a new address or name writes it, and a removal of the person or a
        # closure takes the two in this order (decisions §877). A deactivation
        # ends memberships elsewhere when the person is a partner's staff
        # (`_members_leaving`), so it serializes with an acceptance, which
        # takes this row too (money-path re-review A). After the step-up,
        # whose own commit would release it.
        await _lock_account(db, target.id)
        # Re-read under the lock: they may have been deleted, or erased, which
        # keeps the row. The session still holds the account as it was read
        # before the wait, so its columns are asked for again.
        if await load_listed_member(db, user_id, org_id, active_only=False) is None:
            raise HTTPException(status_code=404, detail="User not found")
        await db.refresh(target, attribute_names=["erased_at", "email", "full_name"])
        if is_erased_member(target):
            raise HTTPException(status_code=404, detail="User not found")
        previous_email = target.email
    # The owner is never deactivated, nor demoted by someone else; the owner
    # may drop their own admin role (decisions §703, Owner model).
    await _guard_owner(
        db,
        org_id=org_id,
        target_id=target.id,
        actor_id=current_user.id,
        ends_membership=was_active and not new_is_active,
        drops_admin=ROLE_ADMIN in previous_role_names and ROLE_ADMIN not in new_role_names,
    )
    await _guard_against_last_admin_lockout(
        db,
        org_id=org_id,
        target=target,
        was_active=was_active,
        previous_role_names=previous_role_names,
        new_is_active=new_is_active,
        new_role_names=new_role_names,
    )
    if email_changes and target.id != current_user.id:
        # Re-read under the ownership lock: a transfer to this person in the
        # meantime makes the address theirs alone.
        await workspace_owner.lock_ownership(db, org_id)
        if await workspace_owner.is_owner(db, org_id, target.id):
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=workspace_owner.account_protected_detail(),
            )
        if await workspace_owner.is_claim_party(db, org_id, target.id):
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=workspace_owner.ClaimPartyProtected().detail(),
            )

    # A field is applied — and named in the audit row — only when its value
    # actually DIFFERS from the stored one. The Edit form sends every field on
    # every save, and recording a field merely because the body carried it made
    # the SOX trail claim changes that never happened (#566: one save was
    # logged as changing name, email and password when name and email were
    # untouched).
    changed_fields = []
    if body.full_name is not None and body.full_name != target.full_name:
        # The name is the account's, shown wherever the person works: not
        # this workspace's to change while another has them as a member in
        # force. One that ended them does not hold it (decisions §762).
        await assert_no_membership_in_force_elsewhere(db, user_id, org_id)
        target.full_name = body.full_name
        changed_fields.append("full_name")
    target_email_new: str | None = None
    if body.email is not None:
        new_email = normalize_email(body.email)
        if new_email != normalize_email(target.email):
            target_email_new = new_email
            # The address is the ACCOUNT's sign-in name: never one workspace's
            # to change when the account has any other membership, an ended
            # one included, since that workspace can reinstate the person
            # under the address it knows (#614, decisions §698, §762).
            await assert_sole_membership(db, user_id)
            await _refuse_taken_email(db, org_id, new_email, exclude_user_id=user_id)
            # Assigned inside the savepoint below, not here: any query in
            # between autoflushes, and `begin_nested()` itself flushes pending
            # changes in the OUTER transaction before issuing SAVEPOINT — so a
            # rename assigned now would hit `uq_users_email_lower` outside the
            # savepoint, poisoning the session instead of yielding the 409.
            changed_fields.append("email")
    # Deactivation is the workspace ending this MEMBERSHIP (#614 Phase 2), never
    # the account's own switch (`users.is_active`), which no workspace admin
    # may flip: the same person's other workspaces are not this one's to end.
    membership = target.membership
    if body.is_active is not None and body.is_active != membership.is_active:
        membership.is_active = body.is_active
        changed_fields.append("is_active")
        if body.is_active:
            await partner_staff.restore_partner_path(db, organization_id=org_id, user_ids=[user_id])

    roles_changed = False
    if body.role_names is not None:
        roles_changed = new_role_names != previous_role_names
        # This membership's grants only: the person's roles in any other
        # workspace are not this workspace's to rewrite.
        await db.execute(UserRole.__table__.delete().where(UserRole.membership_id == membership.id))
        for role in roles:
            db.add(UserRole(membership_id=membership.id, role_id=role.id))
        await admin_independence.note_admin_grant(
            db,
            org_id,
            membership,
            had_admin=ROLE_ADMIN in previous_role_names,
            has_admin=_grants_admin(roles),
            granted_by_id=current_user.id,
            via=admin_independence.GRANT_VIA_MEMBER,
        )
    if roles_changed:
        changed_fields.append("role_names")

    # A savepoint, as on create: a concurrent writer that takes the new address
    # between the pre-check and this flush trips `uq_users_email_lower` (§475),
    # and the rename answers with the same coded 409 rather than a 500. The
    # rename is applied INSIDE it — `begin_nested()` flushes everything already
    # pending in the outer transaction first, so only a change made after it
    # opens is one the savepoint can roll back.
    address_moved = False
    try:
        async with db.begin_nested():
            if target_email_new is not None:
                # Stamped with the change, which ends the approve / reject
                # links already mailed to the old address (decisions §973).
                address_moved = set_account_email(target, target_email_new)
            await db.flush()
    except IntegrityError:
        if "email" in changed_fields:
            await _refuse_held_email(db, org_id, target_email_new, exclude_user_id=user_id)
        raise

    # Re-read the membership's roles: the role change above deletes `UserRole`
    # rows via a raw Core-level `.delete()`, which bypasses the ORM
    # unit-of-work and never touches `membership.roles` in memory. On a
    # SELF-mutating request it is the same identity-mapped membership
    # `get_current_user` already loaded (roles populated), so without the
    # refresh the response would carry the pre-delete role list even though
    # the DB write itself is correct.
    await db.refresh(membership, attribute_names=["roles"])
    ended_elsewhere: list = []
    if was_active and body.is_active is False:
        try:
            ended_elsewhere = await _members_leaving(db, org_id, [user_id], current_user.id)
        except Exception:
            await db.rollback()
            raise HTTPException(status_code=503, detail=_LEAVING_UNRECORDED) from None
    if address_moved:
        # The password links, sign-in code and waiting address change of the
        # old mailbox end with it, or nothing changes (decisions §1004).
        try:
            await email_change.end_old_address(db, target)
        except email_change.LinksNotEnded:
            await db.rollback()
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail=coded_refusal(
                    MEMBER_EMAIL_CHANGE_UNAVAILABLE,
                    "The email address could not be changed just now, so nothing was saved. "
                    "Try again.",
                ),
            ) from None
    elif not was_active and "is_active" in changed_fields:
        try:
            await email_change.end_links_on_reactivation(db, user_id)
        except email_change.LinksNotEnded:
            await db.rollback()
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail=coded_refusal(
                    MEMBER_REACTIVATION_UNAVAILABLE,
                    "The user could not be reactivated just now, so nothing was saved. Try again.",
                ),
            ) from None
    await db.commit()
    links_ended = not address_moved or await email_change.end_links_minted_meanwhile(user_id)
    await partner_staff.revoke_ended_sessions(ended_elsewhere)

    # SOC 2: a role change (elevation or demotion) and deactivation must drop
    # the user's existing sessions. The previous JWT was signed before the
    # change and would otherwise keep the old session alive until it expired
    # (up to 30 min). The admin password reset does the same in its own
    # endpoint below (issue #160). Only THIS workspace's sessions (#614
    # Phase 2, Security item 6): the change is to this membership.
    deactivated = was_active and body.is_active is False
    if roles_changed or deactivated:
        await revoke_membership_sessions(user_id, org_id)

    if changed_fields:
        await dispatch_auth_audit(
            organization_id=org_id,
            actor_id=current_user.id,
            action="user.updated",
            entity_id=user_id,
            details={
                **user_updated_details(
                    changed_fields,
                    previous_email=previous_email,
                    email=target.email,
                    previous_role_names=previous_role_names,
                    role_names=sorted(r.name for r in _granted_roles(target)),
                    previous_is_active=was_active,
                    is_active=_member_active(target),
                ),
                # Only when a gated role was granted (decisions §678).
                **({"step_up": step_up_proof} if step_up_proof else {}),
                **({} if links_ended else {"late_links_ended": False}),
            },
        )

    return await _member_response(db, org_id, target, caller=current_user)


async def _update_invitation(
    db: AsyncSession,
    invitation: MembershipInvitation,
    body: UpdateUserRequest,
    *,
    current_user: User,
    org_id: uuid.UUID,
    host: str | None,
) -> AdminUserResponse:
    """`PATCH /admin/users/{id}` on a pending invitation (decisions §703),
    behaving as the same PATCH does on an account just added with a new
    address, so the row's kind cannot be read off its behaviour: the typed
    name and the roles change in place under the same authority and step-up
    rules; `is_active` deactivates and reactivates it (a deactivated invitation
    stays on the roster and cannot be accepted); a new address runs the same
    checks a rename does, and a free one turns the row into a new account (same
    id) emailed its set-password link, the invitation withdrawn."""
    roles = await membership_invitations.invited_roles(db, invitation)
    if body.email is not None or body.is_active is not None or body.role_names is not None:
        _authorize_target_mutation(current_user, _InvitedTarget(invitation, roles))

    new_roles = roles
    step_up_proof: str | None = None
    if body.role_names is not None:
        new_roles = await _lookup_grantable_roles(db, org_id, body.role_names)
        _require_a_role(new_roles)
        _authorize_role_grant(current_user, new_roles)
        step_up_proof = await _require_role_grant_step_up(
            current_user,
            body.step_up,
            _step_up_gated_roles(new_roles) - _step_up_gated_roles(roles),
            db=db,
            host=host,
        )

    # Nothing was locked until here. What was decided is decided again on the
    # invitation as it now is: someone may have accepted, edited or withdrawn
    # it since.
    invitation = await _hold_invitation(db, invitation, current_user=current_user, org_id=org_id)
    roles = await membership_invitations.invited_roles(db, invitation)
    if body.email is not None or body.is_active is not None or body.role_names is not None:
        _authorize_target_mutation(current_user, _InvitedTarget(invitation, roles))
    if body.role_names is None:
        new_roles = roles
    else:
        _authorize_role_grant(current_user, new_roles)
        if step_up_proof is None and (
            _step_up_gated_roles(new_roles) - _step_up_gated_roles(roles)
        ):
            # A gated role it held was taken off meanwhile, so this adds one.
            raise HTTPException(status_code=403, detail=SENSITIVE_STEP_UP_REQUIRED_DETAIL)

    new_email = normalize_email(body.email) if body.email is not None else None
    if new_email is not None and new_email != invitation.email:
        # A new address withdraws the invitation: not the owner's (§703).
        await _refuse_owner_invitation(db, invitation, current_user)
        # The checks a rename runs, with the same answers and budget.
        await _refuse_taken_email(db, org_id, new_email)
        return await _invitation_to_account(
            db,
            invitation,
            email=new_email,
            full_name=body.full_name if body.full_name is not None else invitation.full_name,
            roles=new_roles,
            is_active=body.is_active if body.is_active is not None else invitation.is_active,
            current_user=current_user,
            org_id=org_id,
            step_up_proof=step_up_proof,
        )

    changed: list[str] = []
    previous_role_names = sorted(r.name for r in roles)
    was_active = invitation.is_active
    roles_change = (
        body.role_names is not None and sorted(r.name for r in new_roles) != previous_role_names
    )
    # Each stops the client's owner from joining, or puts the invitation
    # outside the hold on its link (decisions §1003). The way back stays open:
    # reactivating it, and giving it the role it was sent with.
    if (body.is_active is False and was_active) or (
        roles_change and not _is_owner_invitation_grant(new_roles)
    ):
        await _refuse_owner_invitation(db, invitation, current_user, ends_handover=False)
    if roles_change:
        invitation.role_ids = [str(r.id) for r in new_roles]
        # Whoever chose these roles is whose authority acceptance re-checks
        # (money-path review 3).
        invitation.roles_set_by_id = current_user.id
        changed.append("role_names")
    if body.full_name is not None and body.full_name != invitation.full_name:
        invitation.full_name = body.full_name
        changed.append("full_name")
    if body.is_active is not None and body.is_active != invitation.is_active:
        invitation.is_active = body.is_active
        changed.append("is_active")
    if changed:
        # A change to what acceptance will grant is recorded before it
        # commits, and a failure refuses it (money-path review).
        try:
            await record_auth_audit_or_raise(
                organization_id=org_id,
                actor_id=current_user.id,
                # An account's own change row: the kind is operator-only (M4).
                action="user.updated",
                entity_id=invitation.id,
                details={
                    **user_updated_details(
                        changed,
                        previous_email=invitation.email,
                        email=invitation.email,
                        previous_role_names=previous_role_names,
                        role_names=[r.name for r in new_roles],
                        previous_is_active=was_active,
                        is_active=invitation.is_active,
                    ),
                    **({"step_up": step_up_proof} if step_up_proof else {}),
                    **restricted(account=ACCOUNT_EXISTING),
                },
            )
        except Exception:
            await db.rollback()
            raise HTTPException(
                status_code=503,
                detail="The change could not be recorded in the audit trail, so it was not made.",
            ) from None
    owner_held = await _owner_invitation_held_from(db, invitation, current_user)
    await db.commit()
    return _invitation_to_response(invitation, new_roles, owner_invitation_held=owner_held)


async def _invitation_to_account(
    db: AsyncSession,
    invitation: MembershipInvitation,
    *,
    email: str,
    full_name: str,
    roles: list[Role],
    is_active: bool,
    current_user: User,
    org_id: uuid.UUID,
    step_up_proof: str | None,
) -> AdminUserResponse:
    """A pending invitation's address changed to one no account holds: the row
    becomes the new account that address would have been added as, keeping
    its id, and the invitation is withdrawn."""
    org_row = await _load_org(db, org_id)
    require_link_base(org_row.slug, org_row.settings)
    row_id = invitation.id
    new_user = User(
        id=row_id,
        email=email,
        full_name=full_name,
        hashed_password=None,
        organization_id=org_id,
        must_change_password=False,
    )
    try:
        async with db.begin_nested():
            db.add(new_user)
            await db.flush()
            membership = add_home_membership(db, new_user, invited_by_id=invitation.invited_by_id)
            membership.is_active = is_active
            await db.flush()
    except IntegrityError:
        await _refuse_held_email(db, org_id, email)
        raise
    for role in roles:
        db.add(UserRole(membership_id=membership.id, role_id=role.id))
    await admin_independence.note_admin_grant(
        db,
        org_id,
        membership,
        had_admin=False,
        has_admin=_grants_admin(roles),
        granted_by_id=current_user.id,
        via=admin_independence.GRANT_VIA_MEMBER,
    )
    await membership_invitations.revoke(invitation)
    await db.flush()
    await db.refresh(membership, attribute_names=["roles"])
    new_user = bind_membership(new_user, membership)
    link = await mint_employee_link(
        org_row.slug,
        org_row.settings,
        new_user.id,
        organization_id=org_row.id,
        set_password=True,
    )
    await _send_set_password_email(
        org_row,
        new_user,
        link,
        subject="You've been invited to {org} on FeohLedger",
        lead=(
            "An administrator has created an account for you on {org}'s FeohLedger "
            "workspace. Choose your password with this link:"
        ),
    )
    await db.commit()
    await dispatch_auth_audit(
        organization_id=org_id,
        actor_id=current_user.id,
        # A rename's row (M4): that it became a new account is operator-only.
        action="user.updated",
        entity_id=row_id,
        details={
            **user_updated_details(
                ["email"],
                previous_email=invitation.email,
                email=email,
                previous_role_names=[],
                role_names=[],
                previous_is_active=is_active,
                is_active=is_active,
            ),
            **({"step_up": step_up_proof} if step_up_proof else {}),
            **restricted(account=ACCOUNT_NEW, replaced_invitation=True),
        },
    )
    return _user_to_response(new_user)


async def _resend_invitation(
    db: AsyncSession,
    invitation: MembershipInvitation,
    *,
    current_user: User,
    org_id: uuid.UUID,
) -> ResetUserPasswordResponse:
    """`POST /admin/users/{id}/reset-password` on a pending invitation: the
    invitation is sent again with a fresh link (the old one stops working),
    answered in the shape a new account's link re-send has.

    * A client owner's invitation mailed within the last hour is left alone,
      whoever asks (``membership_invitations.owner_resend_held``, the partner
      route's rule): nothing is sent or replaced, the answer is
      ``sent: false`` with the live link's expiry, and the trail names who
      asked (``user.invitation_resend_held``). While a handover waits, the
      partner's staffer is this workspace's interim admin.
    * One its person can no longer accept is refused (coded 409
      ``invitation_needs_replacing``) with nothing changed. The refusal does
      not say why, and comes after the authority check (decisions §986)."""
    roles = await membership_invitations.invited_roles(db, invitation)
    _authorize_target_mutation(current_user, _InvitedTarget(invitation, roles))
    org_row = await _load_org(db, org_id)
    require_link_base(org_row.slug, org_row.settings)
    account = await membership_invitations.recipient(db, invitation)
    if account is None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=membership_invitations.needs_replacing_detail(),
        )
    held = membership_invitations.owner_resend_held(invitation, org_row)
    if not held:
        token = await membership_invitations.reissue(db, invitation)
        await send_set_password_email(
            await membership_invitations.build_email(
                db, invitation=invitation, token=token, account=account, org=org_row
            ),
            log_ref=f"invitation={invitation.id}",
        )
        await membership_invitations.note_mailed(db, invitation.id, token)
    owner_held = await _owner_invitation_held_from(db, invitation, current_user)
    await db.commit()
    await dispatch_auth_audit(
        organization_id=org_id,
        actor_id=current_user.id,
        action="user.invitation_resend_held" if held else "user.invitation_resent",
        entity_id=invitation.id,
        details={
            "delivery": "none" if held else "email_link",
            "email": invitation.email,
            **restricted(account=ACCOUNT_EXISTING),
        },
    )
    resp = _invitation_to_response(invitation, roles, owner_invitation_held=owner_held)
    return ResetUserPasswordResponse(
        **resp.model_dump(),
        set_password_link_expires_at=invitation.expires_at,
        sent=not held,
        # Nothing to end: no one has signed in through it (admin review B2).
        sessions_revoked=None,
    )


def _is_owner_invitation_grant(roles: list[Role]) -> bool:
    """What an owner invitation is sent with: the system ``admin`` role alone
    (``api/partner._begin_owner_handover``)."""
    return len(roles) == 1 and _grants_admin(roles)


async def _owner_invitation_held_from(
    db: AsyncSession, invitation: MembershipInvitation, current_user: User
) -> bool:
    """Whether ``invitation`` is a waiting handover's owner invitation that
    ``current_user`` may only re-send. The one rule for the refusal
    (:func:`_refuse_owner_invitation`) and for what the roster offers
    (``owner_invitation_held``, decisions §1003)."""
    if not await workspace_owner.handover_invitation_pending(db, invitation):
        return False
    org_id = invitation.organization_id
    parent = (
        await db.execute(select(Organization.parent_org_id).where(Organization.id == org_id))
    ).scalar_one_or_none()
    membership = getattr(current_user, "membership", None)
    return parent is not None or not await admin_independence.is_owner_or_independent_admin(
        db, org_id, membership.id if membership is not None else None
    )


async def _refuse_owner_invitation(
    db: AsyncSession,
    invitation: MembershipInvitation,
    current_user: User,
    *,
    ends_handover: bool = True,
) -> None:
    """The live owner invitation of a pending partner handover is never
    withdrawn, moved to another address, deactivated or given other roles
    while the workspace is still the partner's child, only re-sent (coded 409
    ``workspace_owner_invitation_protected``, decisions §703, Owner model,
    and §1003).

    Once the partner has detached it, the workspace's owner-root or one of
    its independent admins may do all of these (money-path review M1a): the
    partner chose that address, and the client may not want it. Withdrawing or
    re-addressing it ends the handover: nobody becomes owner by that
    invitation, and an independent admin claims ownership the usual way. A
    deactivation or a change of roles can be undone, so it does not
    (``ends_handover=False``)."""
    from app.tenant import lock_organization

    if not await workspace_owner.handover_invitation_pending(db, invitation):
        return
    org = await lock_organization(db, await _load_org(db, invitation.organization_id))
    if await _owner_invitation_held_from(db, invitation, current_user):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=workspace_owner.invitation_protected_detail(),
        )
    if ends_handover:
        workspace_owner.end_handover(org)
        invitation.makes_owner = False


async def _withdraw_invitation(
    db: AsyncSession,
    invitation: MembershipInvitation,
    *,
    current_user: User,
    org_id: uuid.UUID,
) -> None:
    """Withdraw a pending invitation (the roster's delete). Authority as for
    deleting the member it would have made; the caller commits."""
    roles = await membership_invitations.invited_roles(db, invitation)
    _authorize_target_mutation(current_user, _InvitedTarget(invitation, roles))
    await _refuse_owner_invitation(db, invitation, current_user)
    await membership_invitations.revoke(invitation)
    await db.flush()
    await record_auth_audit_or_raise(
        organization_id=org_id,
        actor_id=current_user.id,
        # A removal's row, as for an account not yet joined (M4).
        action="user.deleted",
        entity_id=invitation.id,
        details={
            **user_deleted_details(
                email=invitation.email,
                role_names=[r.name for r in roles],
                was_active=invitation.is_active,
            ),
            **restricted(account=ACCOUNT_EXISTING, invitation_withdrawn=True),
        },
    )


@router.post(
    "/users/{user_id}/reset-password",
    response_model=ResetUserPasswordResponse,
    responses=refusal_responses(
        {
            400: "The caller's own account.",
            404: "No such person or pending invitation in this workspace.",
            409: "The account is protected or shared with another workspace, or the "
            "pending invitation can no longer be accepted.",
        }
    ),
)
async def reset_user_password(
    user_id: uuid.UUID,
    db: AsyncSession = Depends(get_control_db),
    current_user: User = Depends(require_permission(PERM_USER_MANAGE)),
    org_id: uuid.UUID = Depends(get_org_id),
) -> ResetUserPasswordResponse:
    """Reset a user's password: clear it, and email them a set-password link.

    The admin never sees a credential for someone else's account — not a value
    they type (#566, `docs/decisions.md` §276), and since the set-password
    links not a generated temporary password either (§283): the reset leaves
    the account with NO usable password (the old one dies at once, which is
    what a reset of a possibly-compromised account is for) and mails a
    single-use, expiring link to the account's own address. The link is never
    in the response.

    Org-scoped (a foreign user is the same 404 as a missing one), out-rank
    guarded (resetting an admin's password is a takeover primitive), refused on
    the caller's own account, revokes every session the target holds, and
    audited `user.password_reset` with no credential in it. Nothing changes
    unless the link was minted and mailed (503 / 502 otherwise).

    On a pending invitation it re-sends that instead (`_resend_invitation`).
    """
    # ACCOUNT-level action (#614 Security item 5): the password is the
    # account's, so a reset here would also lock the person out of every other
    # workspace they belong to, and the revoke below is account-wide. Refused
    # when the account has any other membership, an ended one included
    # (`assert_sole_membership`, coded 409; stricter than the rename's rule,
    # decisions §762, because this replaces the credential): the person
    # resets their own password with Forgot password, and this workspace can
    # still end its own sessions or remove them (decisions §703).
    target = await load_listed_member(db, user_id, org_id, active_only=False)
    if target is None:
        # A pending invitation's "reset" re-sends it (decisions §703).
        invitation = await _pending_invitation(db, org_id, user_id)
        if invitation is None:
            raise HTTPException(status_code=404, detail="User not found")
        return await _resend_invitation(db, invitation, current_user=current_user, org_id=org_id)
    if target.id == current_user.id:
        raise HTTPException(
            status_code=400,
            detail=coded_refusal(
                ADMIN_PASSWORD_RESET_SELF,
                "You cannot reset your own password here. Change it from your profile instead.",
            ),
        )
    _authorize_target_mutation(current_user, target)
    # The owner's password is the owner's alone (decisions §703): they
    # change it from their profile or with Forgot password.
    if await workspace_owner.is_owner(db, org_id, target.id):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=workspace_owner.account_protected_detail(),
        )
    # Nor a backed ownership claim's claimant or co-signer's (decisions §709).
    if await workspace_owner.is_claim_party(db, org_id, target.id):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=workspace_owner.ClaimPartyProtected().detail(),
        )
    # After the authority check, so a caller who may not touch this person
    # learns nothing about their other workspaces from a 409.
    await assert_sole_membership(db, target.id)

    org_row = await _load_org(db, org_id)
    require_link_base(org_row.slug, org_row.settings)

    target.hashed_password = None
    target.must_change_password = False
    await db.flush()

    # Any earlier invite / reset / forgot-password link for this account dies
    # with the old password — a 72-hour link must not outlive the reset.
    try:
        await password_reset.revoke_outstanding(target.id)
    except Exception as exc:  # noqa: BLE001
        logger.exception("Could not supersede earlier links for user %s", target.id)
        raise link_unavailable() from exc

    # Mint and mail before the commit, so a failure of either leaves the old
    # password working rather than an account nobody can sign in to.
    link = await mint_employee_link(
        org_row.slug,
        org_row.settings,
        target.id,
        organization_id=org_row.id,
        set_password=False,
    )
    await _send_set_password_email(
        org_row,
        target,
        link,
        subject="Your {org} FeohLedger password was reset",
        lead=(
            "An administrator has reset the password for your account on "
            "{org}'s FeohLedger workspace. Choose a new password with this link:"
        ),
    )
    expires_at = link_expires_at()
    # Someone who has never signed in has no session and no password to lose:
    # this only sends a fresh link, and the answer says so (admin review B2).
    never_joined = target.membership.accepted_at is None
    if never_joined:
        target.membership.invite_expires_at = expires_at
    await db.commit()
    if never_joined:
        # The same row an invitation's re-send writes: a fresh link for
        # someone who has not joined yet, whichever kind of row it is.
        await dispatch_auth_audit(
            organization_id=org_id,
            actor_id=current_user.id,
            action="user.invitation_resent",
            entity_id=user_id,
            details={
                "delivery": "email_link",
                "email": target.email,
                **restricted(account=ACCOUNT_NEW),
            },
        )
        resp = await _member_response(db, org_id, target, caller=current_user)
        return ResetUserPasswordResponse(
            **resp.model_dump(), set_password_link_expires_at=expires_at, sessions_revoked=None
        )

    # After the commit, like every other forced logout here: a token an
    # attacker already holds is exactly what a reset exists to kill (#160).
    # A revoke failure (Redis down) must not turn into a 500: the password is
    # already cleared and the link already mailed, so a 500 would hide a reset
    # that happened. It is caught, recorded on the audit row, and reported on
    # the response (`sessions_revoked: false`) so the admin knows to retry the
    # standalone force-logout.
    try:
        revoked_count: int | None = len(await revoke_user_sessions(user_id))
    except Exception:  # noqa: BLE001
        logger.exception("Session revoke after password reset failed for user %s", user_id)
        revoked_count = None
    await dispatch_auth_audit(
        organization_id=org_id,
        actor_id=current_user.id,
        action="user.password_reset",
        entity_id=user_id,
        details={
            "changed_fields": ["password"],
            "delivery": "set_password_link",
            "sessions_revoked": revoked_count,
        },
    )

    resp = await _member_response(db, org_id, target, caller=current_user)
    return ResetUserPasswordResponse(
        **resp.model_dump(),
        set_password_link_expires_at=expires_at,
        sessions_revoked=revoked_count is not None,
    )


class UserDeleteConflict(BaseModel):
    """Why a user can't be deleted — surfaced in the 409 body so the UI can list it."""

    open_invoice_assignments: int  # invoices.assigned_to_id, status not in (done, rejected, paid)
    pending_approval_steps: int  # workflow_steps.assigned_to (incomplete)
    active_workflow_approver_in: int  # workflow_definitions.steps_config approver_ids contains user
    # Open records that still rest on the person's account id, as
    # `{kind: count}` (`services/segregation_holds`, decisions §754). Deleting
    # the member would retire the id a segregation-of-duties set holds.
    open_records: dict[str, int] = {}

    def blocks(self) -> bool:
        return bool(
            self.open_invoice_assignments
            or self.pending_approval_steps
            or self.active_workflow_approver_in
            or self.open_records
        )

    def detail(self) -> dict:
        """The 409 detail. With open records it is the coded
        ``user_delete_open_records`` refusal, which says to deactivate
        instead; ``references`` rides both shapes."""
        if self.open_records:
            return {
                **user_delete_open_records_detail(self.open_records),
                "references": self.model_dump(),
            }
        return {
            "message": (
                "Cannot delete user — they are still referenced by "
                "in-flight work. Reassign these first, then retry."
            ),
            "references": self.model_dump(),
        }


async def _user_reference_counts(
    db_name: str, user_id: uuid.UUID, *, open_records: dict[str, int] | None = None
) -> UserDeleteConflict:
    """Count tenant-DB rows that reference this user and would be orphaned by delete.

    All three counts must be zero for a delete to proceed, and
    ``open_records`` empty. The audit log is never a reference: it is history
    and survives the user. An uploader, recorder, raiser or run-creator
    reference is history too once its record is settled, but while the record
    is still OPEN it is half of a segregation-of-duties rule, and deleting a
    sole member retires the account id that rule compares (adding the address
    again makes a new one). ``services/segregation_holds`` counts those; the
    admin deactivates the member instead, which keeps the id (decisions §754).
    Asked the same way for a member other workspaces share, so the answer does
    not say which kind of account it is.

    ``open_records`` is this person's slice of a scan the caller already ran
    for a whole batch (the bulk delete); left out, it is read here.
    """
    from app.services.segregation_holds import open_records_for

    if open_records is None:
        open_records = await open_records_for(db_name, user_id)
    engine = get_tenant_engine(db_name)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    async with factory() as session:
        # Open invoices currently assigned to this user.
        invoice_q = await session.execute(
            text(
                "SELECT COUNT(*) FROM invoices "
                "WHERE assigned_to_id = :uid "
                "AND status NOT IN ('done', 'rejected', 'paid')"
            ),
            {"uid": user_id},
        )
        open_invoices = int(invoice_q.scalar() or 0)

        # Workflow steps awaiting their approval.
        step_q = await session.execute(
            text(
                "SELECT COUNT(*) FROM workflow_steps "
                "WHERE (assigned_to = :uid OR original_assigned_to = :uid) "
                "AND completed_at IS NULL"
            ),
            {"uid": user_id},
        )
        pending_steps = int(step_q.scalar() or 0)

        # Active workflow definitions whose approver_ids list contains this user.
        # @> requires a JSONB containment check; the user_id can appear at the
        # step.config.approver_ids level OR inside step.config.approval_chain[].approver_ids.
        # JSON path '$ ?? @ == "uid"' isn't portable across pg versions; the
        # straightforward route is a text-match, which is good enough for a
        # blocklist (false positives only happen if a user's UUID literally
        # appears as a substring elsewhere — UUIDs are uncorrelated, so the
        # collision rate is effectively zero).
        defn_q = await session.execute(
            text(
                "SELECT COUNT(*) FROM workflow_definitions "
                "WHERE is_active = true "
                "AND steps_config::text LIKE :pattern"
            ),
            {"pattern": f"%{user_id}%"},
        )
        active_defs = int(defn_q.scalar() or 0)

        return UserDeleteConflict(
            open_invoice_assignments=open_invoices,
            pending_approval_steps=pending_steps,
            active_workflow_approver_in=active_defs,
            open_records=open_records,
        )


class RevokeSessionsResponse(BaseModel):
    """How many of the target's sessions the force-logout ended."""

    revoked: int


@router.post(
    "/users/{user_id}/confirm-independent",
    response_model=AdminUserResponse,
    responses=refusal_responses(
        {
            400: "The second factor did not verify.",
            404: "No such person in this workspace.",
            409: "This person cannot be confirmed as independent, or already is.",
        }
    ),
)
async def confirm_independent_admin(
    user_id: uuid.UUID,
    body: ConfirmIndependentRequest,
    db: AsyncSession = Depends(get_control_db),
    current_user: User = Depends(require_permission(PERM_USER_MANAGE)),
    org_id: uuid.UUID = Depends(get_org_id),
    host: Annotated[str | None, Header()] = None,
) -> AdminUserResponse:
    """Confirm a member as the workspace's own person (decisions §703, admin
    independence): an admin a partner's staff onboarded then counts as an
    independent admin, and money roles held because a partner's leaver
    added the person count again. Only the workspace's owner-root or an
    independent admin may confirm (``403 independent_admin_required``), with
    the sensitive step-up; audited ``user.independence_confirmed`` before it
    commits. A member whose access comes through a partner cannot be
    confirmed (``409 partner_member_not_confirmable``): they stay the
    partner's, and leave with it."""
    caller_membership = getattr(current_user, "membership", None)
    caller_mid = caller_membership.id if caller_membership is not None else None
    if not await admin_independence.is_owner_or_independent_admin(db, org_id, caller_mid):
        raise HTTPException(status_code=403, detail=_independent_required())
    target = await load_listed_member(db, user_id, org_id, active_only=True)
    if target is None:
        raise HTTPException(status_code=404, detail="User not found")
    await _refuse_unconfirmable(db, org_id, target)
    # The step-up before anything is locked or written: a passkey proof
    # commits the control-plane session (decisions §678).
    proof = await require_sensitive_step_up(
        current_user,
        body.step_up,
        db=db,
        operation=STEP_UP_OPERATION_ADMIN_INDEPENDENCE_CONFIRM,
        host=host,
    )
    caller_id = current_user.id
    await _lock_org_for_adds(db, org_id, caller_id)
    # Re-read under the org row lock, which a transfer and a role change take.
    if not await admin_independence.is_owner_or_independent_admin(db, org_id, caller_mid):
        raise HTTPException(status_code=403, detail=_independent_required())
    target = await load_listed_member(db, user_id, org_id, active_only=True)
    if target is None:
        raise HTTPException(status_code=404, detail="User not found")
    await _refuse_unconfirmable(db, org_id, target)
    if target.membership.client_confirmed_at is None:
        admin_independence.confirm_client_admin(target.membership, confirmed_by_id=caller_id)
    released = partner_staff.release_held_roles(target.membership, released_by_id=caller_id)
    try:
        await db.flush()
        await record_auth_audit_or_raise(
            organization_id=org_id,
            actor_id=caller_id,
            action="user.independence_confirmed",
            entity_id=user_id,
            details={"user_id": str(user_id), "step_up": proof, "roles_released": released},
        )
    except Exception:
        await db.rollback()
        raise HTTPException(
            status_code=503,
            detail="The change could not be recorded in the audit trail, so it was not made.",
        ) from None
    await db.commit()
    target = await load_listed_member(db, user_id, org_id, active_only=False)
    return await _member_response(db, org_id, target, caller=current_user)


async def _refuse_unconfirmable(db: AsyncSession, org_id: uuid.UUID, target: User) -> None:
    if target.id in await admin_independence.partner_path_user_ids(db, org_id):
        raise HTTPException(
            status_code=409,
            detail=coded_refusal(
                admin_independence.PARTNER_MEMBER_NOT_CONFIRMABLE,
                admin_independence.PARTNER_MEMBER_NOT_CONFIRMABLE_MESSAGE,
            ),
        )
    m = target.membership
    if m.client_confirmed_at is not None and m.roles_held_at is None:
        raise HTTPException(status_code=409, detail=_already_independent())
    # The roles a domain-backed ownership claim holds stay held until it ends
    # (decisions §709): the owner, or anyone, confirming them would undo it.
    from app.services.owner_claims import (
        OWNER_CLAIM_ROLES_HELD,
        OWNER_CLAIM_ROLES_HELD_MESSAGE,
        claim_holds_roles_of,
    )

    if await claim_holds_roles_of(db, m):
        raise HTTPException(
            status_code=409,
            detail=coded_refusal(OWNER_CLAIM_ROLES_HELD, OWNER_CLAIM_ROLES_HELD_MESSAGE),
        )


def _independent_required() -> dict:
    return coded_refusal(
        admin_independence.INDEPENDENT_ADMIN_REQUIRED,
        admin_independence.INDEPENDENT_ADMIN_REQUIRED_MESSAGE,
    )


def _already_independent() -> dict:
    return coded_refusal(
        admin_independence.ALREADY_INDEPENDENT, admin_independence.ALREADY_INDEPENDENT_MESSAGE
    )


@router.post(
    "/users/{user_id}/revoke-sessions",
    response_model=RevokeSessionsResponse,
    responses=refusal_responses(
        {
            404: "No such person in this workspace.",
            409: "Only the workspace's owner can end the owner's sessions.",
        }
    ),
)
async def revoke_user_sessions_endpoint(
    user_id: uuid.UUID,
    db: AsyncSession = Depends(get_control_db),
    current_user: User = Depends(require_permission(PERM_USER_MANAGE)),
    org_id: uuid.UUID = Depends(get_org_id),
) -> RevokeSessionsResponse:
    """Force-log-out a user without touching their account.

    Forced logout already happens as a *side effect* of a role change, a
    password reset and deactivation — but incident response often needs it on
    its own ("this laptop was stolen; keep the account, kill the sessions").
    Making an admin deactivate-and-reactivate to get there means the account
    spends the window locked out and the audit trail records a suspension that
    never happened.

    Org-scoped: a user outside the caller's org is the same 404 as a missing
    one. Idempotent — with nothing signed in it reports ``revoked: 0``. Ends
    only the sessions acting in THIS workspace (#614 Phase 2, Security item
    6): the person's sessions in their other workspaces are not this
    workspace's to end.
    """
    target = await load_listed_member(db, user_id, org_id, active_only=False)
    if target is None:
        # A pending invitation has signed nothing in: nothing to end, answered
        # as for a member with no session (decisions §703).
        invitation = await _pending_invitation(db, org_id, user_id)
        if invitation is None:
            raise HTTPException(status_code=404, detail="User not found")
        roles = await membership_invitations.invited_roles(db, invitation)
        _authorize_target_mutation(current_user, _InvitedTarget(invitation, roles))
        return RevokeSessionsResponse(revoked=0)
    # Force-logout is a denial primitive: repeated against an org admin it locks
    # the only account that can undo the attacker's other changes out of the app.
    _authorize_target_mutation(current_user, target)
    # Ending the owner's sessions is the owner's alone (decisions §703).
    if target.id != current_user.id and await workspace_owner.is_owner(db, org_id, target.id):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=workspace_owner.account_protected_detail(),
        )

    revoked = await revoke_membership_sessions(user_id, org_id)
    await dispatch_auth_audit(
        organization_id=org_id,
        actor_id=current_user.id,
        action="user.sessions_revoked",
        entity_id=user_id,
        details={"revoked": len(revoked)},
    )
    return RevokeSessionsResponse(revoked=len(revoked))


@router.delete(
    "/users/{user_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    responses=refusal_responses(
        {
            404: "No such person or pending invitation in this workspace.",
            409: "The caller's own account, a protected account or invitation, the last "
            "administrator, or a person whose open records or a report being sent hold "
            "the removal.",
        }
    ),
)
async def delete_user(
    user_id: uuid.UUID,
    db: AsyncSession = Depends(get_control_db),
    current_user: User = Depends(require_permission(PERM_USER_MANAGE)),
    org_id: uuid.UUID = Depends(get_org_id),
):
    await _delete_one_user(db, user_id, current_user=current_user, org_id=org_id)


@router.post(
    "/users/{user_id}/delete-override",
    status_code=status.HTTP_204_NO_CONTENT,
    responses=refusal_responses(
        {
            400: "The second factor did not verify.",
            404: "No such person or pending invitation in this workspace.",
            409: "The caller's own account, a protected account or invitation, the last "
            "administrator, or a record the override may not pass.",
        }
    ),
)
async def override_user_delete(
    user_id: uuid.UUID,
    body: UserDeleteOverrideRequest,
    db: AsyncSession = Depends(get_control_db),
    current_user: User = Depends(require_roles(ROLE_ADMIN)),
    org_id: uuid.UUID = Depends(get_org_id),
    host: Annotated[str | None, Header()] = None,
):
    """Delete a member past the open records that refuse a plain delete
    (``user_delete_open_records``), decisions §864.

    Admin only, the erasure override's gate (§859), and behind a
    second-factor step-up (``user_delete_override``). Refused (409
    ``user_delete_override_blocked``, ``params.blockers``) by exactly what
    refuses that override, read by the same function
    (``privacy_erasure.override_blockers_holding``): work still waiting on
    the person, or a payment run they created that can still move money.
    Work the plain delete counts as in flight (an invoice assigned to them,
    an approval step, a workflow naming them) refuses it too, with the plain
    delete's reassign message. Every other open record keeps the person's
    id. Writes a ``user.delete_override`` audit row with the reason, the
    counts outstanding (``held_by``) and the proof, beside ``user.deleted``.
    With nothing open it is the plain delete, and no override row is written.
    """
    # The step-up before anything is locked or written: a passkey proof
    # commits the control-plane session (decisions §678).
    step_up_proof = await require_sensitive_step_up(
        current_user,
        body.step_up,
        db=db,
        operation=STEP_UP_OPERATION_USER_DELETE_OVERRIDE,
        host=host,
    )
    await _delete_one_user(
        db,
        user_id,
        current_user=current_user,
        org_id=org_id,
        override={"reason": body.reason, "step_up": step_up_proof},
    )


async def _delete_one_user(
    db: AsyncSession,
    user_id: uuid.UUID,
    *,
    current_user: User,
    org_id: uuid.UUID,
    override: dict | None = None,
) -> None:
    """The single-member delete, plain or as an admin's override of open
    records (``override``: the reason and the step-up proof, decisions
    §864)."""
    # Deletes the person from THIS workspace. A sole member's account goes
    # with it (by cascade, its membership and grants). An account other
    # workspaces share keeps existing: only its membership here is deleted,
    # and only this workspace's sessions end, since the person's other
    # workspaces are not this admin's (#614 Security item 5, decisions §703).
    # It is not an erasure: this workspace's records of the person stay, so a
    # deferred erasure of them is left open and the Privacy page says what
    # remains (`subject_removed`, decisions §876).
    target = await load_listed_member(db, user_id, org_id, active_only=False)
    if target is None:
        # A pending invitation is withdrawn (decisions §703).
        invitation = await _hold_invitation(
            db,
            await _unlocked_invitation(db, org_id, user_id),
            current_user=current_user,
            org_id=org_id,
        )
        try:
            await _withdraw_invitation(db, invitation, current_user=current_user, org_id=org_id)
        except HTTPException:
            raise
        except Exception:
            await db.rollback()
            raise HTTPException(
                status_code=503,
                detail="The deletion could not be recorded in the audit trail, so it was not made.",
            ) from None
        await db.commit()
        return
    if target.id == current_user.id:
        raise HTTPException(status_code=409, detail="Cannot delete yourself")
    # Deleting an account you couldn't otherwise touch is the bluntest form of
    # the same takeover — same rule as the PATCH branches above.
    _authorize_target_mutation(current_user, target)
    # The account row locked before its memberships are counted, so two
    # workspaces removing the same person at once (or an acceptance adding a
    # membership) serialize: the second sees what the first left.
    await _lock_account(db, target.id)
    # Re-read under the lock: a delete that held it first (a second override
    # of the same person, decisions §864) has removed them, and this one
    # answers 404 rather than acting on the row it read before waiting.
    if await load_listed_member(db, user_id, org_id, active_only=False) is None:
        raise HTTPException(status_code=404, detail="User not found")
    shared = await membership_count_any_state(db, target.id) > 1

    # Pre-flight safety: refuse if the user is referenced by anything that
    # would be silently orphaned. The admin must reassign references first.
    # Read here, before the guards below take the workspace's locks, and
    # answered after them: its refusal says to deactivate instead, which is
    # itself refused for the owner and for the last admin, so they are told
    # what does apply (transfer ownership; make someone else an admin) first.
    org_q = await db.execute(select(Organization).where(Organization.id == org_id))
    org = org_q.scalar_one()
    blockers: dict[str, int] = {}
    if override is None:
        conflict = await _user_reference_counts(org.db_name, user_id)
    else:
        # The override's rule is the erasure override's, read by the same
        # function (decisions §859, §864); the holds it reads are the ones
        # the plain delete would have refused on. The account row lock above
        # serializes two overrides of the same person: the second finds them
        # gone (404).
        from app.services.privacy_erasure import override_blockers_holding

        holds, blockers = await override_blockers_holding(db, org_id, user_id)
        conflict = await _user_reference_counts(org.db_name, user_id, open_records=holds)

    await _guard_owner(
        db,
        org_id=org_id,
        target_id=target.id,
        actor_id=current_user.id,
        ends_membership=True,
        drops_admin=True,
    )
    role_names = [r.name for r in _granted_roles(target)]
    # The caller is an admin when the request starts, but a concurrent request
    # can be deleting or demoting THEM at the same moment — the lock this takes
    # is what stops the pair of them leaving the org with no admin.
    await _guard_against_last_admin_lockout(
        db,
        org_id=org_id,
        target=target,
        was_active=_member_active(target),
        previous_role_names=role_names,
        new_is_active=False,
        new_role_names=[],
    )
    if override is not None and blockers:
        raise HTTPException(status_code=409, detail=user_delete_override_blocked_detail(blockers))
    in_flight = conflict.model_copy(update={"open_records": {}})
    if override is not None and in_flight.blocks():
        # Work the plain delete counts as in flight is never overridden: the
        # admin reassigns it, as the plain delete's message says.
        raise HTTPException(status_code=409, detail=in_flight.detail())
    if override is None and conflict.blocks():
        raise HTTPException(status_code=409, detail=conflict.detail())
    held_by = conflict.open_records if override is not None else {}

    details = user_deleted_details(
        email=target.email, role_names=role_names, was_active=_member_active(target)
    )

    try:
        ended_elsewhere = await _members_leaving(db, org_id, [user_id], current_user.id)
    except Exception:
        await db.rollback()
        raise HTTPException(status_code=503, detail=_LEAVING_UNRECORDED) from None
    await _delete_member(db, target, shared=shared)
    if shared:
        # Operator-only (`user_audit.restricted`): this workspace's readers of
        # its own trail are not told the account lives on elsewhere
        # (decisions §735).
        details.update(restricted(account=ACCOUNT_EXISTING))

    # The record is written before the delete commits, and a failed write
    # refuses the delete: once the row is gone this audit row is the only place
    # that says who the account was. A commit failing after it leaves a row for
    # a delete that did not land — the safe direction to be wrong in.
    try:
        await record_auth_audit_or_raise(
            organization_id=org_id,
            actor_id=current_user.id,
            action="user.deleted",
            entity_id=user_id,
            details=details,
        )
        if held_by:
            # The override's own row (decisions §864): why the workspace
            # proceeded, what was still open, and the proof. Written in the
            # delete's transaction, so a delete never lands without it.
            await record_auth_audit_or_raise(
                organization_id=org_id,
                actor_id=current_user.id,
                action="user.delete_override",
                entity_id=user_id,
                details={
                    "reason": override["reason"],
                    "held_by": dict(held_by),
                    "step_up": override["step_up"],
                },
            )
    except Exception:
        await db.rollback()
        raise HTTPException(
            status_code=503,
            detail="The deletion could not be recorded in the audit trail, so it was not made.",
        ) from None
    await db.commit()
    await partner_staff.revoke_ended_sessions(ended_elsewhere)

    # Deletion → revoke any active JWT so the removed person can't keep
    # hitting the API until their token expires: every session of a deleted
    # account, only this workspace's of a shared one.
    if shared:
        await revoke_membership_sessions(user_id, org_id)
    else:
        await revoke_user_sessions(user_id)


async def _members_leaving(
    db: AsyncSession, org_id: uuid.UUID, user_ids: list[uuid.UUID], actor_id: uuid.UUID
) -> list:
    """People this workspace is removing or deactivating (#614 Phase 3,
    decisions §703):

    * a partner invitation that brought them in no longer lets the partner
      bring them back (the child's own decision, fraudster review L6);
    * if this workspace is a partner, their memberships in its children that
      came through it end too, and each child's trail records it first
      (admin review B1); a child whose trail cannot be written gets its row
      queued in the audit outbox with this change instead, so one client's
      trail never keeps the leaver in every client (decisions §703).
    """
    await partner_staff.mark_ended_by_workspace(db, organization_id=org_id, user_ids=user_ids)
    return await partner_staff.offboard_partner_staff(
        db, partner_id=org_id, user_ids=user_ids, actor_id=actor_id
    )


_LEAVING_UNRECORDED = (
    "The change could not be recorded in the audit trail of every workspace it reaches, "
    "so it was not made."
)


async def _lock_account(db: AsyncSession, user_id: uuid.UUID) -> None:
    """``FOR UPDATE`` on the account row, held to the commit: the
    lock every write that changes how many workspaces an account is in takes
    first (removal here, ``membership_invitations.accept``)."""
    await db.execute(select(User.id).where(User.id == user_id).with_for_update(key_share=False))


async def _delete_member(db: AsyncSession, target: User, *, shared: bool) -> None:
    """Remove ``target`` from this workspace: the membership alone when other
    workspaces share the account (decisions §703), the account otherwise."""
    if shared:
        await remove_membership(db, target, target.membership)
        return
    # Remove this membership's role assignments first; the account's delete
    # then cascades its membership (`memberships.user_id ON DELETE CASCADE`).
    await db.execute(
        UserRole.__table__.delete().where(UserRole.membership_id == target.membership.id)
    )
    await db.delete(target)
    await db.flush()


class BulkDeleteRequest(BaseModel):
    user_ids: list[str]


class BulkDeleteFailure(BaseModel):
    user_id: str
    # "not_found" | "self" | "forbidden" | "blocked" | "last_admin" | "audit_unavailable"
    reason: str
    references: UserDeleteConflict | None = None


class BulkDeleteResponse(BaseModel):
    deleted: list[str]
    failed: list[BulkDeleteFailure]


@router.post(
    "/users/bulk-delete",
    response_model=BulkDeleteResponse,
    responses=refusal_responses(
        {
            404: "The workspace no longer exists.",
            409: "The batch names the workspace's owner or a protected invitation, so nobody "
            "was removed.",
        }
    ),
)
async def bulk_delete_users(
    body: BulkDeleteRequest,
    db: AsyncSession = Depends(get_control_db),
    current_user: User = Depends(require_permission(PERM_USER_MANAGE)),
    org_id: uuid.UUID = Depends(get_org_id),
):
    """Best-effort delete of multiple users.

    Each id is processed independently; a single failure does not
    short-circuit the others. The response splits successes from failures
    so the UI can refresh the table and show a per-row reason for the
    ones that didn't go through.
    """
    org_q = await db.execute(select(Organization).where(Organization.id == org_id))
    org = org_q.scalar_one()

    # The owner in the batch refuses the whole batch (decisions §703, Owner
    # model): an admin selecting everyone must not be told the rest went
    # through while the one person nothing removes was skipped silently. The
    # caller's own row is refused per row ("self") as before. So does the
    # owner invitation of a pending partner handover.
    named: set[uuid.UUID] = set()
    for raw_id in body.user_ids:
        try:
            named.add(uuid.UUID(raw_id))
        except ValueError:
            continue
    named.discard(current_user.id)
    # One lock order with the single update and delete: the named members'
    # account rows first (sorted, so two batches over the same people cannot
    # wait on each other), then the workspace row the owner guard takes.
    member_ids = sorted(
        (
            await db.execute(
                select(Membership.user_id).where(
                    Membership.organization_id == org_id, Membership.user_id.in_(named)
                )
            )
        )
        .scalars()
        .all()
    )
    # And the accounts the batch's pending invitations name, in the same id
    # order (decisions §884): a member being removed in the stronger mode.
    invitations = await membership_invitations.pending_unlocked(db, org_id, named - set(member_ids))
    also_named = {a for i in invitations for a in _invitation_accounts(i, current_user)}
    invitation_ids = sorted(i.id for i in invitations)
    owner_invited = any(i.makes_owner for i in invitations)
    for account_id in sorted({*member_ids, *also_named}):
        if account_id in member_ids:
            await _lock_account(db, account_id)
        else:
            await hold_people(db, account_id)
    try:
        # The strongest lock on the workspace the batch will need, at once.
        await workspace_owner.guard_owner_not_in(db, org_id, named, exclusive=owner_invited)
    except workspace_owner.WorkspaceOwnerProtected as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=exc.detail()) from None
    if invitation_ids:
        await require_still_in_force(
            db, current_user, lambda u: holds_any_permission(u, {PERM_USER_MANAGE})
        )
    for invitation_id in invitation_ids:
        invitation = await _pending_invitation(db, org_id, invitation_id)
        if invitation is not None:
            await _refuse_owner_invitation(db, invitation, current_user)

    # One scan of the workspace's open records for the whole batch, not one
    # per row (`services/segregation_holds`, decisions §754).
    from app.services.segregation_holds import open_records as scan_open_records

    held = await scan_open_records(org.db_name, member_ids)

    deleted: list[str] = []
    failed: list[BulkDeleteFailure] = []
    shared_ids: set[str] = set()
    withdrawn_ids: set[str] = set()
    ended_elsewhere: list = []

    for raw_id in body.user_ids:
        try:
            user_uuid = uuid.UUID(raw_id)
        except ValueError:
            failed.append(BulkDeleteFailure(user_id=raw_id, reason="not_found"))
            continue

        if user_uuid == current_user.id:
            failed.append(BulkDeleteFailure(user_id=raw_id, reason="self"))
            continue

        # A member of this workspace, active or not: a sole member's account
        # is deleted, a shared account loses only its membership here (as on
        # the single delete above). A pending invitation is withdrawn.
        target = await load_listed_member(db, user_uuid, org_id, active_only=False)
        if not target:
            # Only one whose accounts and row the loop above took: any other
            # has appeared since, and would be locked out of order.
            invitation = (
                await _pending_invitation(db, org_id, user_uuid)
                if user_uuid in invitation_ids
                else None
            )
            if invitation is None:
                failed.append(BulkDeleteFailure(user_id=raw_id, reason="not_found"))
                continue
            savepoint = await db.begin_nested()
            try:
                await _withdraw_invitation(db, invitation, current_user=current_user, org_id=org_id)
            except HTTPException:
                await savepoint.rollback()
                failed.append(BulkDeleteFailure(user_id=raw_id, reason="forbidden"))
                continue
            except Exception:  # noqa: BLE001 — its record failed: this row only, reported
                await savepoint.rollback()
                failed.append(BulkDeleteFailure(user_id=raw_id, reason="audit_unavailable"))
                continue
            await savepoint.commit()
            deleted.append(raw_id)
            withdrawn_ids.add(raw_id)
            continue
        # Same privilege guard the single delete applies — reported per row so
        # one out-ranking target doesn't abort the rest of the batch.
        try:
            _authorize_target_mutation(current_user, target)
        except HTTPException:
            failed.append(BulkDeleteFailure(user_id=raw_id, reason="forbidden"))
            continue
        await _lock_account(db, target.id)
        shared = await membership_count_any_state(db, target.id) > 1

        # Read before the last-admin guard takes its lock, answered after
        # it, as on the single delete: a "blocked" row is advised to
        # deactivate, which the last admin cannot.
        conflict = await _user_reference_counts(
            org.db_name, user_uuid, open_records=held.get(user_uuid)
        )
        role_names = [r.name for r in _granted_roles(target)]
        try:
            await _guard_against_last_admin_lockout(
                db,
                org_id=org_id,
                target=target,
                was_active=_member_active(target),
                previous_role_names=role_names,
                new_is_active=False,
                new_role_names=[],
            )
        except HTTPException:
            failed.append(BulkDeleteFailure(user_id=raw_id, reason="last_admin"))
            continue
        if conflict.blocks():
            failed.append(BulkDeleteFailure(user_id=raw_id, reason="blocked", references=conflict))
            continue

        details = user_deleted_details(
            email=target.email, role_names=role_names, was_active=_member_active(target)
        )

        # Each row's delete and its audit record stand or fall together, the
        # same rule as the single delete: the delete is flushed inside a
        # savepoint, the record is written while it is still open, and a failed
        # write undoes just this row's delete. The rows used to be audited
        # after the commit, so a failed write lost the record while the delete
        # stood.
        if shared:
            details.update(restricted(account=ACCOUNT_EXISTING))
        savepoint = await db.begin_nested()
        try:
            ended_rows = await _members_leaving(db, org_id, [user_uuid], current_user.id)
        except Exception:  # noqa: BLE001 — its offboarding failed: this row only, reported
            await savepoint.rollback()
            failed.append(BulkDeleteFailure(user_id=raw_id, reason="audit_unavailable"))
            continue
        await _delete_member(db, target, shared=shared)
        try:
            await record_auth_audit_or_raise(
                organization_id=org_id,
                actor_id=current_user.id,
                action="user.deleted",
                entity_id=user_uuid,
                details=details,
            )
        except Exception:
            await savepoint.rollback()
            failed.append(BulkDeleteFailure(user_id=raw_id, reason="audit_unavailable"))
            continue
        await savepoint.commit()
        deleted.append(raw_id)
        ended_elsewhere.extend(ended_rows)
        if shared:
            shared_ids.add(raw_id)

    await db.commit()
    await partner_staff.revoke_ended_sessions(ended_elsewhere)

    for raw_id in deleted:
        if raw_id in shared_ids:
            await revoke_membership_sessions(uuid.UUID(raw_id), org_id)
        elif raw_id not in withdrawn_ids:
            await revoke_user_sessions(uuid.UUID(raw_id))

    return BulkDeleteResponse(deleted=deleted, failed=failed)

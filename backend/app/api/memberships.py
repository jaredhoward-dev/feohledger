"""A person's own workspaces: the list, and leaving one — #614 Phases 3 and
4, ``docs/decisions.md`` §703, §717.

``GET /api/auth/memberships`` lists the workspaces the signed-in ACCOUNT may
act in, for the workspace switcher and the profile page. It is an account
fact, so only a session the account itself established is told it: a session
a workspace's identity provider established is answered with the current
workspace alone, in the same shape (see `list_my_workspaces`).

Leaving (#614 Phase 3, §703):

Once an account can belong to several workspaces, its owner must be able to
leave one (an invitation accepted by mistake, a client relationship that
ended) without anyone else's help and without touching the others.
``POST /api/auth/memberships/leave`` ends the membership the session acts
through:

* the account's step-up first (password, plus a second factor when it has
  one; ``api/auth.require_account_step_up``): the session alone may have been
  signed in by this workspace's own identity provider, and leaving is the
  account's act (decisions §703, Owner model);
* refused for the workspace's owner, who transfers ownership first:
  ``409 workspace_owner_protected``;
* refused when it is the account's only workspace (that is closing the
  workspace or the account, not leaving it): ``409 membership_leave_only_workspace``;
* refused when the person is that workspace's last active admin, the same
  guard as every admin removal: ``409`` with the last-admin sentence;
* refused while open records here still rest on the account id
  (``409 membership_leave_open_records``, §754), except approvals someone else
  put on the person, which go to the workspace's owner with the leave (§868);
* otherwise the membership is deleted (the account is re-homed if this was its
  home), this workspace's sessions end, a partner invitation that brought them
  in no longer lets the partner bring them back, and the workspace's trail
  records ``user.left_workspace`` before it commits.
"""

from __future__ import annotations

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Header, HTTPException, Request
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.auth import require_account_step_up, session_is_own_proof, workspace_sign_in_url
from app.api.deps import get_current_user
from app.api.openapi_refusals import refusal_responses
from app.api.refusals import coded_refusal, membership_leave_open_records_detail
from app.database import get_control_db
from app.models.organization import Organization
from app.models.user import User
from app.schemas.auth import STEP_UP_OPERATION_MEMBERSHIP_LEAVE, MFAStepUpRequest
from app.services import partner_staff, workspace_owner
from app.services.admin_lockout import (
    LAST_ADMIN_MESSAGE,
    LastAdminLockout,
    guard_against_last_admin_lockout,
    role_names_for,
)
from app.services.approval_handover import CannotHandOver, could_hand_over, prepare_in
from app.services.audit_dispatch import record_auth_audit_or_raise
from app.services.memberships import (
    active_memberships,
    home_after_leaving,
    membership_count_any_state,
    remove_membership,
)
from app.services.rate_limit import check_rate_limit
from app.services.session_management import revoke_membership_sessions
from app.services.workspace_locks import hold_workspaces
from app.tenant import get_tenant

router = APIRouter(prefix="/auth/memberships", tags=["auth"])

MEMBERSHIP_LEAVE_ONLY_WORKSPACE = "membership_leave_only_workspace"
#: The workspace's last active admin may not leave it (the same guard as every
#: admin removal); coded so the profile page states it in the reader's language.
MEMBERSHIP_LEAVE_LAST_ADMIN = "membership_leave_last_admin"
#: The leave could not be written to the workspace's audit trail, so nothing
#: changed; retry.
MEMBERSHIP_LEAVE_UNRECORDED = "membership_leave_unrecorded"


#: `GET /auth/memberships` calls per membership per minute. The switcher reads it
#: when opened; this only stops a loop.
MEMBERSHIP_LIST_RATE_LIMIT_PER_MINUTE = 30
#: The most workspaces the list returns (the current one, then oldest first).
MEMBERSHIP_LIST_MAX = 50


class WorkspaceMembershipResponse(BaseModel):
    """One workspace the signed-in account may act in."""

    #: The workspace's display name and its slug (what a client sends as
    #: `X-Tenant-Slug` when it signs in there).
    name: str
    slug: str
    #: The workspace's sign-in page on the platform host, the account's
    #: address prefilled (`api/auth.workspace_sign_in_url`); null when the
    #: deployment configures no tenant URL. Entering another workspace is
    #: always a sign-in on that page: there is no token exchange.
    sign_in_url: str | None
    #: True for the workspace this session acts in. Exactly one entry.
    current: bool
    #: Whether the account is that workspace's owner.
    is_owner: bool
    #: The role names held in the CURRENT workspace; always empty for every
    #: other entry. What someone may do elsewhere is that workspace's to say,
    #: once they have signed in there.
    role_names: list[str]


@router.get("", response_model=list[WorkspaceMembershipResponse])
async def list_my_workspaces(
    user: User = Depends(get_current_user),
    org: Organization = Depends(get_tenant),
    db: AsyncSession = Depends(get_control_db),
) -> list[WorkspaceMembershipResponse]:
    """The workspaces the signed-in account may act in: the current one first,
    then the others, oldest membership first.

    Listed: a membership in force in a workspace that still exists. Not
    listed: one a workspace has ended, a pending invitation (the invitation
    flow has its own screens), a closed workspace (its row is gone).

    **Who is told.** The list of a person's workspaces belongs to the person.
    A session signed in with the account's own password (and second factor
    where one is due, `session_is_own_proof`) gets all of them. Any other
    session (one this workspace's identity provider established, since that
    workspace's admin controls the IdP and can have it assert any address) is
    answered with the current workspace ALONE, in exactly the same shape, so
    "there are no others" and "the others are not shown to this session"
    cannot be told apart (#614 Security items 1 and 4).
    """
    await check_rate_limit(
        "membership_list",
        limit=MEMBERSHIP_LIST_RATE_LIMIT_PER_MINUTE,
        window_seconds=60,
        # Per membership, not per account: a session in one workspace cannot
        # spend the budget of the same person's session in another.
        subject=f"{user.id}:{org.id}",
    )
    current = user.membership
    entries = [
        WorkspaceMembershipResponse(
            name=org.name,
            slug=org.slug,
            sign_in_url=workspace_sign_in_url(org, email=user.email),
            current=True,
            is_owner=org.owner_membership_id == current.id,
            role_names=sorted(role.name for role in current.roles),
        )
    ]
    if not await session_is_own_proof(db, user):
        return entries
    others = [m for m in await active_memberships(db, user.id) if m.id != current.id]
    others = others[: MEMBERSHIP_LIST_MAX - 1]
    if not others:
        return entries
    orgs = {
        o.id: o
        for o in (
            await db.execute(
                select(Organization).where(Organization.id.in_([m.organization_id for m in others]))
            )
        ).scalars()
    }
    for membership in others:
        other = orgs.get(membership.organization_id)
        if other is None:
            continue
        entries.append(
            WorkspaceMembershipResponse(
                name=other.name,
                slug=other.slug,
                sign_in_url=workspace_sign_in_url(other, email=user.email),
                current=False,
                is_owner=other.owner_membership_id == membership.id,
                role_names=[],
            )
        )
    return entries


class LeaveRequest(BaseModel):
    #: The account's step-up (`require_account_step_up`): the password, and a
    #: code or passkey assertion when the account has a second factor.
    step_up: MFAStepUpRequest | None = None


async def _refuse_while_open_records_hold(
    db: AsyncSession, org_id: uuid.UUID, db_name: str, user_id: uuid.UUID
) -> dict[str, int]:
    """409 ``membership_leave_open_records`` (``params.holds``, counts per
    kind) while this workspace's open records rest on the account id
    (``services/segregation_holds``), unless they are only approvals someone
    else put on the person and the workspace's owner can take every one
    (``services/approval_handover``, decisions §868)."""
    from app.services.privacy_erasure import open_records_holding

    holds = await open_records_holding(db, org_id, user_id)
    if holds and not await could_hand_over(
        db_name, organization_id=org_id, person_id=user_id, holds=holds
    ):
        raise HTTPException(status_code=409, detail=membership_leave_open_records_detail(holds))
    return holds


@router.post(
    "/leave",
    status_code=204,
    responses=refusal_responses(
        {
            400: "The password or second factor did not verify.",
            409: "The caller owns it, is its last admin, has open records, or has no other.",
        }
    ),
)
async def leave_workspace(
    request: Request,
    body: LeaveRequest | None = None,
    user: User = Depends(get_current_user),
    org: Organization = Depends(get_tenant),
    db: AsyncSession = Depends(get_control_db),
    host: Annotated[str | None, Header()] = None,
) -> None:
    await check_rate_limit("membership_leave", request, limit=10, window_seconds=60)
    # The owner cannot leave whatever they prove, so they are told before
    # being asked for a password (re-checked under the lock below).
    own = getattr(user, "membership", None)
    if own is not None and org.owner_membership_id == own.id:
        raise HTTPException(
            status_code=409, detail=workspace_owner.protected_detail(self_target=True)
        )
    # Nor while open records here still rest on their account id (decisions
    # §754): leaving deletes the membership row, after which nothing ties
    # this workspace to the account when it is later deleted or erased
    # somewhere else, and approvals waiting on the person would be stranded
    # (unless the owner can take them, §868).
    # Told before a password is asked for, and asked again under the lock.
    await _refuse_while_open_records_hold(db, org.id, org.db_name, user.id)
    # Before any lock: a passkey proof commits this session (its counter).
    proofs = await require_account_step_up(
        user,
        body.step_up if body else None,
        db=db,
        operation=STEP_UP_OPERATION_MEMBERSHIP_LEAVE,
        host=host,
    )
    user_id, org_id, email = user.id, org.id, user.email
    db_name = org.db_name
    membership = user.membership
    await db.execute(select(User.id).where(User.id == user_id).with_for_update())
    # Every workspace row this leave will need, at once and before anything is
    # locked in the tenant (`services/workspace_locks`, decisions §872).
    new_home = await home_after_leaving(db, user, membership)
    await hold_workspaces(db, org_id, leaving=[user_id], also=[new_home] if new_home else [])
    holds = await _refuse_while_open_records_hold(db, org_id, db_name, user_id)
    try:
        await workspace_owner.guard_owner(
            db,
            org_id,
            target_user_id=user_id,
            actor_user_id=user_id,
            ends_membership=True,
            drops_admin=False,
            workspaces_held=True,
        )
    except workspace_owner.WorkspaceOwnerProtected:
        raise HTTPException(
            status_code=409, detail=workspace_owner.protected_detail(self_target=True)
        ) from None
    if await membership_count_any_state(db, user_id) <= 1:
        raise HTTPException(
            status_code=409,
            detail=coded_refusal(
                MEMBERSHIP_LEAVE_ONLY_WORKSPACE,
                "This is the only workspace your account belongs to, so it can't be left. "
                "Ask its admin to remove you, or close the workspace.",
            ),
        )
    roles = await role_names_for(db, user_id, org_id)
    try:
        await guard_against_last_admin_lockout(
            db,
            org_id=org_id,
            target_id=user_id,
            was_active=True,
            previous_role_names=roles,
            new_is_active=False,
            new_role_names=[],
        )
    except LastAdminLockout:
        raise HTTPException(
            status_code=409,
            detail=coded_refusal(MEMBERSHIP_LEAVE_LAST_ADMIN, LAST_ADMIN_MESSAGE),
        ) from None
    # Every other refusal has been asked: what waits on them moves to the
    # owner, uncommitted, and lands with the leave's own trail row below. The
    # tenant commits first, as on an erasure: should the control plane then
    # fail, the person is still a member, the owner can act on what moved, and
    # leaving again finds nothing left to hand over.
    handover = None
    if holds:
        try:
            handover = await prepare_in(
                db_name, organization_id=org_id, person_id=user_id, requested_by=user_id
            )
        except CannotHandOver:
            await db.rollback()
            raise HTTPException(
                status_code=409, detail=membership_leave_open_records_detail(holds)
            ) from None
    try:
        if handover is not None:
            await handover.record(actor_id=user_id, reason="left_workspace")
        await partner_staff.mark_ended_by_workspace(db, organization_id=org_id, user_ids=[user_id])
        ended = await partner_staff.offboard_partner_staff(
            db, partner_id=org_id, user_ids=[user_id], actor_id=user_id
        )
        await remove_membership(db, user, membership, new_home=new_home)
        await record_auth_audit_or_raise(
            organization_id=org_id,
            actor_id=user_id,
            action="user.left_workspace",
            entity_id=user_id,
            details={"email": email, "role_names": sorted(roles), "step_up": proofs},
            tenant_db=handover.session if handover is not None else None,
        )
        if handover is not None:
            # The admins' email says the member left, which is true only once
            # the control plane commits below: it goes with that commit, and
            # not at all if it fails. The in-app rows land with the move they
            # describe (decisions §962).
            handover.send_admin_notice_with(db)
            await handover.session.commit()
    except Exception:
        await db.rollback()
        raise HTTPException(
            status_code=503,
            detail=coded_refusal(
                MEMBERSHIP_LEAVE_UNRECORDED,
                "Leaving could not be recorded in the workspace's audit trail, so it did "
                "not happen. Try again.",
            ),
        ) from None
    finally:
        if handover is not None:
            await handover.session.close()
    await db.commit()
    await partner_staff.revoke_ended_sessions(ended)
    await revoke_membership_sessions(user_id, org_id)

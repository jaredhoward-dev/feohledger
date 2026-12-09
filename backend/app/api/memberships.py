"""A person leaving one workspace of their own accord — #614 Phase 3,
``docs/decisions.md`` §703.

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
* otherwise the membership is deleted (the account is re-homed if this was its
  home), this workspace's sessions end, a partner invitation that brought them
  in no longer lets the partner bring them back, and the workspace's trail
  records ``user.left_workspace`` before it commits.
"""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, Header, HTTPException, Request
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.auth import require_account_step_up
from app.api.deps import get_current_user
from app.api.refusals import coded_refusal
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
from app.services.audit_dispatch import record_auth_audit_or_raise
from app.services.memberships import membership_count, remove_membership
from app.services.rate_limit import check_rate_limit
from app.services.session_management import revoke_membership_sessions
from app.tenant import get_tenant

router = APIRouter(prefix="/auth/memberships", tags=["auth"])

MEMBERSHIP_LEAVE_ONLY_WORKSPACE = "membership_leave_only_workspace"
#: The workspace's last active admin may not leave it (the same guard as every
#: admin removal); coded so the profile page states it in the reader's language.
MEMBERSHIP_LEAVE_LAST_ADMIN = "membership_leave_last_admin"
#: The leave could not be written to the workspace's audit trail, so nothing
#: changed; retry.
MEMBERSHIP_LEAVE_UNRECORDED = "membership_leave_unrecorded"


class LeaveRequest(BaseModel):
    #: The account's step-up (`require_account_step_up`): the password, and a
    #: code or passkey assertion when the account has a second factor.
    step_up: MFAStepUpRequest | None = None


@router.post("/leave", status_code=204)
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
    # Before any lock: a passkey proof commits this session (its counter).
    proofs = await require_account_step_up(
        user,
        body.step_up if body else None,
        db=db,
        operation=STEP_UP_OPERATION_MEMBERSHIP_LEAVE,
        host=host,
    )
    user_id, org_id, email = user.id, org.id, user.email
    membership = user.membership
    await db.execute(select(User.id).where(User.id == user_id).with_for_update())
    try:
        await workspace_owner.guard_owner(
            db,
            org_id,
            target_user_id=user_id,
            actor_user_id=user_id,
            ends_membership=True,
            drops_admin=False,
        )
    except workspace_owner.WorkspaceOwnerProtected:
        raise HTTPException(
            status_code=409, detail=workspace_owner.protected_detail(self_target=True)
        ) from None
    if await membership_count(db, user_id) <= 1:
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
    try:
        await partner_staff.mark_ended_by_workspace(db, organization_id=org_id, user_ids=[user_id])
        ended = await partner_staff.offboard_partner_staff(
            db, partner_id=org_id, user_ids=[user_id], actor_id=user_id
        )
        await remove_membership(db, user, membership)
        await record_auth_audit_or_raise(
            organization_id=org_id,
            actor_id=user_id,
            action="user.left_workspace",
            entity_id=user_id,
            details={"email": email, "role_names": sorted(roles), "step_up": proofs},
        )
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
    await db.commit()
    await partner_staff.revoke_ended_sessions(ended)
    await revoke_membership_sessions(user_id, org_id)

"""``POST /api/organization/owner/rehome`` (decisions §949): the workspace's
owner makes a partner's former staffer the workspace's own.

The owner's alone, signed in on that workspace, with the ACCOUNT step-up, like
the other owner acts (``api/workspace_owner``). The rules are
``services/partner_rehoming``'s."""

from __future__ import annotations

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Header, HTTPException, Request
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.auth import require_account_step_up
from app.api.deps import get_current_user
from app.api.openapi_refusals import refusal_responses
from app.api.refusals import coded_refusal
from app.database import get_control_db
from app.models.organization import Organization
from app.models.user import User
from app.schemas.auth import STEP_UP_OPERATION_WORKSPACE_MEMBER_REHOME, MFAStepUpRequest
from app.services import partner_rehoming
from app.services.audit_dispatch import record_auth_audit_or_raise
from app.services.rate_limit import check_rate_limit
from app.tenant import get_tenant

router = APIRouter(prefix="/organization/owner", tags=["organization"])


class RehomeRequest(BaseModel):
    user_id: uuid.UUID
    step_up: MFAStepUpRequest | None = None


class RehomeResponse(BaseModel):
    user_id: str


async def _check(db: AsyncSession, org: Organization, caller_mid, user_id: uuid.UUID) -> None:
    try:
        await partner_rehoming.check(db, org, caller_membership_id=caller_mid, user_id=user_id)
    except partner_rehoming.RehomeRefused as refused:
        raise HTTPException(
            status_code=refused.status_code, detail=coded_refusal(refused.code, refused.message)
        ) from None


@router.post(
    "/rehome",
    response_model=RehomeResponse,
    responses=refusal_responses(
        {
            400: "The password or second factor did not verify.",
            404: "No such member.",
            409: "A claim is backed, or the member is not the partner's to re-home.",
        }
    ),
)
async def rehome_member(
    body: RehomeRequest,
    request: Request,
    user: User = Depends(get_current_user),
    org: Organization = Depends(get_tenant),
    db: AsyncSession = Depends(get_control_db),
    host: Annotated[str | None, Header()] = None,
) -> RehomeResponse:
    """Make a person a partner brought in, who no longer works for it, one of
    the workspace's own. Their roles stay as they are, an admin role a
    partner's people gave still needs confirming, and a suspended setting stays
    suspended. They become the partner's again if they rejoin it, or if the
    workspace is linked to a partner they work for."""
    await check_rate_limit(
        "workspace_member_rehome", request, limit=10, window_seconds=60, subject=str(user.id)
    )
    membership = getattr(user, "membership", None)
    caller_id, caller_mid = user.id, membership.id if membership is not None else None
    await _check(db, org, caller_mid, body.user_id)
    # Before the locks: a passkey proof commits this session.
    proofs = await require_account_step_up(
        user,
        body.step_up,
        db=db,
        operation=STEP_UP_OPERATION_WORKSPACE_MEMBER_REHOME,
        host=host,
    )
    org = await partner_rehoming.hold(db, org, caller_id=caller_id, user_id=body.user_id)
    await _check(db, org, caller_mid, body.user_id)
    await partner_rehoming.rehome(db, org.id, body.user_id)
    try:
        await record_auth_audit_or_raise(
            organization_id=org.id,
            actor_id=caller_id,
            action="user.rehomed_from_partner",
            entity_id=body.user_id,
            details={"user_id": str(body.user_id), "step_up": proofs},
        )
    except Exception:
        await db.rollback()
        raise HTTPException(
            status_code=503,
            detail="The change could not be recorded in the audit trail, so it was not made.",
        ) from None
    await db.commit()
    return RehomeResponse(user_id=str(body.user_id))

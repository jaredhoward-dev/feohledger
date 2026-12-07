"""Accepting an invitation to another workspace — #614 Phase 3,
``docs/decisions.md`` §703.

The invitee opens the emailed link on a workspace they ALREADY belong to (the
link is built for one), signed in there with every factor that workspace
requires. These two routes then act for that signed-in account:

* ``POST /api/auth/invitations/check`` — which workspace the token invites
  this account to, so the page can say so before anything changes. Uses
  nothing.
* ``POST /api/auth/invitations/accept`` — the membership is written, with the
  roles the inviter chose, and the invitation is spent. The session the
  request came on stays in its own workspace: entering the new one is a
  sign-in on that workspace's own page, meeting its own requirements (SSO,
  MFA), never a switch carried over from here (#614 Security item 1).

Every way a token can be unusable (unknown, expired, revoked, used, or meant
for another address) is the same 410 ``invitation_invalid``.
"""

from __future__ import annotations

import logging

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_user
from app.api.refusals import coded_refusal
from app.database import get_control_db
from app.models.organization import Organization
from app.models.user import User
from app.services import membership_invitations
from app.services.audit_dispatch import dispatch_auth_audit
from app.services.rate_limit import check_rate_limit
from app.tenant import get_tenant
from app.utils.tenant_urls import sign_in_url

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/auth/invitations", tags=["auth"])

#: Generous for a person clicking twice; a loop guessing tokens is not one.
INVITATION_RATE_LIMIT_PER_MINUTE = 20


class InvitationTokenRequest(BaseModel):
    token: str = Field(min_length=1, max_length=512)


class InvitationCheckResponse(BaseModel):
    workspace_name: str


class InvitationAcceptResponse(BaseModel):
    workspace_name: str
    #: The new workspace's own sign-in page, the address prefilled. Where the
    #: person goes next: a session there is a sign-in there.
    sign_in_url: str | None


def _invalid() -> HTTPException:
    return HTTPException(
        status_code=410,
        detail=coded_refusal(
            membership_invitations.INVITATION_INVALID,
            "This invitation can't be used. It may have expired, been withdrawn or already "
            "been accepted, or it was sent to a different address than the one you are "
            "signed in with.",
        ),
    )


@router.post("/check", response_model=InvitationCheckResponse)
async def check_invitation(
    body: InvitationTokenRequest,
    request: Request,
    user: User = Depends(get_current_user),
    # The page's workspace must be the session's (`token_tenant_mismatch`
    # otherwise), as on every employee route.
    _org: Organization = Depends(get_tenant),
    db: AsyncSession = Depends(get_control_db),
) -> InvitationCheckResponse:
    await check_rate_limit(
        "invitation_accept", request, limit=INVITATION_RATE_LIMIT_PER_MINUTE, window_seconds=60
    )
    try:
        org = await membership_invitations.check(db, token=body.token, user=user)
    except membership_invitations.InvitationInvalid:
        raise _invalid() from None
    return InvitationCheckResponse(workspace_name=org.name)


@router.post("/accept", response_model=InvitationAcceptResponse)
async def accept_invitation(
    body: InvitationTokenRequest,
    request: Request,
    user: User = Depends(get_current_user),
    _org: Organization = Depends(get_tenant),
    db: AsyncSession = Depends(get_control_db),
) -> InvitationAcceptResponse:
    await check_rate_limit(
        "invitation_accept", request, limit=INVITATION_RATE_LIMIT_PER_MINUTE, window_seconds=60
    )
    user_id, email = user.id, user.email
    try:
        async with db.begin_nested():
            invitation, _membership, org, roles = await membership_invitations.accept(
                db, token=body.token, user=user
            )
    except membership_invitations.InvitationInvalid:
        raise _invalid() from None
    except IntegrityError:
        # A concurrent acceptance of another invitation to the same workspace
        # wrote the membership first (`uq_memberships_user_org`): the person is
        # a member now, which is what they asked for, but this token is not
        # spent; answered as unusable so the page re-checks.
        raise _invalid() from None
    org_id, org_name, org_slug, org_settings = org.id, org.name, org.slug, org.settings
    invitation_id, via = invitation.id, invitation.via
    role_names = sorted(r.name for r in roles)
    await db.commit()

    # Recorded in the workspace JOINED, and only there: the person's other
    # workspaces are not told about this one (#614 Security item 7).
    await dispatch_auth_audit(
        organization_id=org_id,
        actor_id=user_id,
        action="user.invitation_accepted",
        entity_id=user_id,
        details={"invitation_id": str(invitation_id), "role_names": role_names, "via": via},
    )
    return InvitationAcceptResponse(
        workspace_name=org_name,
        sign_in_url=sign_in_url(org_slug, org_settings, email=email, prefer_custom_domain=True),
    )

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
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_user
from app.api.refusals import coded_refusal
from app.database import get_control_db
from app.models.membership import Membership
from app.models.organization import Organization
from app.models.user import User
from app.services import config_suspension, email_change, membership_invitations, workspace_owner
from app.services.audit_dispatch import record_auth_audit_or_raise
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
    #: The roles accepting grants, by name (admin review U6).
    role_names: list[str]
    #: Who sent it: the inviting admin's name, or the partner's for a partner
    #: invitation. None when that person's account is gone.
    invited_by: str | None


class InvitationAcceptResponse(BaseModel):
    workspace_name: str
    #: The new workspace's own sign-in page, the address prefilled. Where the
    #: person goes next: a session there is a sign-in there.
    sign_in_url: str | None


_LINKS_NOT_ENDED = "The invitation could not be accepted just now. Try again in a moment."
_AUDIT_UNAVAILABLE = (
    "The invitation could not be recorded in the workspace's audit trail, so nothing "
    "changed. Try again."
)


def _invalid() -> HTTPException:
    return HTTPException(
        status_code=410,
        detail=coded_refusal(
            membership_invitations.INVITATION_INVALID,
            "This invitation can't be used. It may have expired, been withdrawn or already "
            "been accepted, or it was sent to a different address than the one you are "
            "signed in with. Ask whoever invited you to send a new one.",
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
        org, invitation = await membership_invitations.check(db, token=body.token, user=user)
    except membership_invitations.InvitationInvalid:
        raise _invalid() from None
    roles = await membership_invitations.invited_roles(db, invitation)
    return InvitationCheckResponse(
        workspace_name=org.name,
        role_names=[r.name for r in roles],
        invited_by=await membership_invitations.inviter_label(db, invitation),
    )


@router.post("/decline", status_code=204)
async def decline_invitation(
    body: InvitationTokenRequest,
    request: Request,
    user: User = Depends(get_current_user),
    _org: Organization = Depends(get_tenant),
    db: AsyncSession = Depends(get_control_db),
) -> None:
    """The invited account turns the invitation down (admin review U6): it is
    withdrawn, and the inviting workspace's trail says the person declined."""
    await check_rate_limit(
        "invitation_accept", request, limit=INVITATION_RATE_LIMIT_PER_MINUTE, window_seconds=60
    )
    user_id = user.id
    try:
        invitation = await membership_invitations.decline(db, token=body.token, user=user)
    except membership_invitations.InvitationInvalid:
        raise _invalid() from None
    org_id, invitation_id, email = invitation.organization_id, invitation.id, invitation.email
    try:
        await record_auth_audit_or_raise(
            organization_id=org_id,
            actor_id=user_id,
            action="user.invitation_declined",
            entity_type="membership_invitation",
            entity_id=invitation_id,
            details={"email": email},
        )
    except Exception:
        await db.rollback()
        raise HTTPException(status_code=503, detail=_AUDIT_UNAVAILABLE) from None
    await db.commit()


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
            invitation, membership, org, roles = await membership_invitations.accept(
                db, token=body.token, user=user
            )
            # The client owner a partner's provisioning named joins: the
            # workspace is theirs from now (decisions §703, Owner model).
            handover = await workspace_owner.complete_handover(db, org, invitation, membership)
            if handover is not None:
                await db.flush()
    except membership_invitations.InvitationInvalid:
        raise _invalid() from None
    except email_change.LinksNotEnded:
        # They come back to a workspace that ended them, and links in a mailbox
        # they were moved away from could not be ended (decisions §1004).
        raise HTTPException(status_code=503, detail=_LINKS_NOT_ENDED) from None
    except IntegrityError:
        # A concurrent acceptance of another invitation to the same workspace
        # wrote the membership first (`uq_memberships_user_org`): the person is
        # a member now, which is what they asked for, but this token is not
        # spent; answered as unusable so the page re-checks.
        raise _invalid() from None
    org_id, org_name, org_slug, org_settings = org.id, org.name, org.slug, org.settings
    role_names = sorted(r.name for r in roles)
    # The audit view names the partner on a via-partner row (admin review U3).
    partner = (
        await db.get(Organization, invitation.partner_org_id) if invitation.partner_org_id else None
    )
    # A role grant, so its record is written before it commits, and a failure
    # refuses it (money-path review): recorded in the workspace JOINED, and
    # only there; the person's other workspaces are not told (Security item 7).
    try:
        await record_auth_audit_or_raise(
            organization_id=org_id,
            actor_id=user_id,
            action="user.invitation_accepted",
            entity_id=user_id,
            details={
                "invitation_id": str(invitation.id),
                "email": email,
                "role_names": role_names,
                "via": invitation.via,
                "invited_by_id": str(invitation.invited_by_id)
                if invitation.invited_by_id
                else None,
                "roles_set_by_id": (
                    str(invitation.roles_set_by_id) if invitation.roles_set_by_id else None
                ),
                "partner_org_id": (
                    str(invitation.partner_org_id) if invitation.partner_org_id else None
                ),
                **({"partner_name": partner.name} if partner is not None else {}),
            },
        )
        if handover is not None:
            from_user_id = (
                await db.execute(
                    select(Membership.user_id).where(Membership.id == handover.from_membership_id)
                )
            ).scalar_one_or_none()
            await record_auth_audit_or_raise(
                organization_id=org_id,
                actor_id=user_id,
                action="workspace.owner_handed_over",
                entity_type="organization",
                entity_id=org_id,
                details={
                    "from_user_id": str(from_user_id) if from_user_id else None,
                    "to_user_id": str(user_id),
                    "invitation_id": str(invitation.id),
                },
            )
    except Exception:
        await db.rollback()
        raise HTTPException(status_code=503, detail=_AUDIT_UNAVAILABLE) from None
    await db.commit()
    suspended_domains = await config_suspension.suspended_custom_domains(db, org_id)
    return InvitationAcceptResponse(
        workspace_name=org_name,
        sign_in_url=sign_in_url(
            org_slug,
            org_settings,
            email=email,
            prefer_custom_domain=True,
            suspended_domains=suspended_domains,
        ),
    )

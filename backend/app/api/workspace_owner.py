"""The workspace owner's own acts (#614 Phase 3, ``docs/decisions.md`` §703,
Owner model): transferring ownership, and restoring their own admin access
to a workspace left with no admin.

Every route here is the OWNER's (``403 workspace_owner_only`` for anyone
else), signed in on that workspace, and takes the ACCOUNT step-up
(``api/auth.require_account_step_up``: the password, plus a second factor when
the account has one) before anything changes. The rules live in
``services/workspace_owner``; this module gives them their HTTP shape.

* ``POST /api/organization/owner/transfer`` moves ownership to another active
  member. Roles do not move with it.
* ``POST /api/organization/owner/recover`` (no active admin only) mails the
  owner a single-use link; ``POST /api/organization/owner/recover/confirm``
  redeems it, signed in as the owner, and grants the owner the system
  ``admin`` role. The workspace's other user managers and its partner's
  admins are told.
* ``POST /api/organization/owner/confirm``: the owner of a workspace whose
  owner a partner named confirms it is theirs; until then they do not count
  as its own (independent) admin.
* ``GET / POST /api/organization/owner/claim``, ``POST .../claim/cancel`` and
  ``POST .../claim/withdraw``: an independent admin claims ownership of a
  workspace whose owner has left; the owner cancels, or the claimant
  withdraws (``services/owner_claims``). The claim's routes are the
  exception to "the owner's alone".
"""

from __future__ import annotations

import logging
import uuid
from datetime import datetime
from typing import Annotated

from fastapi import APIRouter, Depends, Header, HTTPException, Request, status
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.auth import require_account_step_up
from app.api.deps import ROLE_ADMIN, get_current_user
from app.api.refusals import coded_refusal
from app.api.set_password_links import require_link_base, send_set_password_email
from app.database import get_control_db
from app.models.organization import Organization
from app.models.user import Role, User, UserRole
from app.schemas.auth import (
    STEP_UP_OPERATION_WORKSPACE_ADMIN_RECOVERY,
    STEP_UP_OPERATION_WORKSPACE_OWNER_CLAIM,
    STEP_UP_OPERATION_WORKSPACE_OWNER_CLAIM_CANCEL,
    STEP_UP_OPERATION_WORKSPACE_OWNER_CONFIRM,
    STEP_UP_OPERATION_WORKSPACE_OWNER_TRANSFER,
    MFAStepUpRequest,
)
from app.services import admin_independence
from app.services import owner_claims as claims_svc
from app.services import workspace_owner as owner_svc
from app.services.audit_dispatch import record_auth_audit_or_raise
from app.services.memberships import load_member
from app.services.rate_limit import check_rate_limit
from app.tenant import get_tenant, lock_organization
from app.utils.tenant_urls import tenant_base_url

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/organization/owner", tags=["organization"])

_AUDIT_UNAVAILABLE = (
    "The change could not be recorded in the workspace's audit trail, so it was not made."
)
MEMBER_NOT_FOUND = "Member not found."


def _owner_only() -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_403_FORBIDDEN,
        detail=coded_refusal(owner_svc.WORKSPACE_OWNER_ONLY, owner_svc.OWNER_ONLY_MESSAGE),
    )


def _has_admin() -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_409_CONFLICT,
        detail=coded_refusal(owner_svc.WORKSPACE_HAS_ADMIN, owner_svc.HAS_ADMIN_MESSAGE),
    )


def _handover_pending() -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_409_CONFLICT, detail=owner_svc.handover_pending_detail()
    )


def _target_held() -> HTTPException:
    """An owner's roles are never held (decisions §703), and a transfer is not
    the confirmation that releases them: that is the Users page's own act,
    stepped up and audited as such."""
    return HTTPException(
        status_code=status.HTTP_409_CONFLICT,
        detail=coded_refusal(
            owner_svc.OWNER_TRANSFER_TARGET_HELD, owner_svc.OWNER_TRANSFER_TARGET_HELD_MESSAGE
        ),
    )


def _recovery_invalid() -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_410_GONE,
        detail=coded_refusal(owner_svc.OWNER_RECOVERY_INVALID, owner_svc.RECOVERY_INVALID_MESSAGE),
    )


def _caller_owns(user: User, org: Organization) -> bool:
    membership = getattr(user, "membership", None)
    return (
        membership is not None
        and org.owner_membership_id is not None
        and membership.id == org.owner_membership_id
    )


class OwnerTransferRequest(BaseModel):
    user_id: uuid.UUID
    step_up: MFAStepUpRequest | None = None


class OwnerTransferResponse(BaseModel):
    owner_user_id: str


@router.post("/transfer", response_model=OwnerTransferResponse)
async def transfer_ownership(
    body: OwnerTransferRequest,
    request: Request,
    user: User = Depends(get_current_user),
    org: Organization = Depends(get_tenant),
    db: AsyncSession = Depends(get_control_db),
    host: Annotated[str | None, Header()] = None,
) -> OwnerTransferResponse:
    """Make another active member of this workspace its owner. The caller
    keeps their roles; the new owner keeps theirs."""
    await check_rate_limit(
        "workspace_owner_transfer", request, limit=10, window_seconds=60, subject=str(user.id)
    )
    if not _caller_owns(user, org):
        raise _owner_only()
    # A partner handover in progress: the named client owner's acceptance
    # moves ownership; nobody else may move it first (decisions §703).
    if org.owner_handover_email:
        raise _handover_pending()
    if body.user_id == user.id:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=coded_refusal(
                owner_svc.WORKSPACE_OWNER_ALREADY, owner_svc.OWNER_ALREADY_MESSAGE
            ),
        )
    target = await load_member(db, body.user_id, org.id, load_roles=False)
    if target is None or not target.is_active:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=MEMBER_NOT_FOUND)
    if target.membership.roles_held_at is not None:
        raise _target_held()
    # Before the lock: a passkey proof commits this session.
    proofs = await require_account_step_up(
        user,
        body.step_up,
        db=db,
        operation=STEP_UP_OPERATION_WORKSPACE_OWNER_TRANSFER,
        host=host,
    )
    from_user_id, to_user_id, caller_membership_id = user.id, body.user_id, user.membership.id
    org = await lock_organization(db, org)
    if org.owner_membership_id != caller_membership_id:
        raise _owner_only()
    if org.owner_handover_email:
        raise _handover_pending()
    target = await load_member(db, to_user_id, org.id, load_roles=False)
    if target is None or not target.is_active:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=MEMBER_NOT_FOUND)
    if target.membership.roles_held_at is not None:
        raise _target_held()
    # The new owner is a root only if the one handing it over was (§703).
    owner_svc.set_owner(
        org, target.membership.id, confirmed=await admin_independence.owner_is_root(db, org.id)
    )
    org_id = org.id
    try:
        # An open ownership claim ends with the transfer: the owner acted.
        await claims_svc.cancel_open_claim(
            db, org_id, actor_id=from_user_id, reason=claims_svc.REASON_TRANSFERRED
        )
        await record_auth_audit_or_raise(
            organization_id=org_id,
            actor_id=from_user_id,
            action="workspace.owner_transferred",
            entity_type="organization",
            entity_id=org_id,
            details={
                "from_user_id": str(from_user_id),
                "to_user_id": str(to_user_id),
                "step_up": proofs,
            },
        )
    except Exception:
        await db.rollback()
        raise HTTPException(status_code=503, detail=_AUDIT_UNAVAILABLE) from None
    await db.commit()
    return OwnerTransferResponse(owner_user_id=str(to_user_id))


class OwnerConfirmRequest(BaseModel):
    step_up: MFAStepUpRequest | None = None


class OwnerConfirmResponse(BaseModel):
    confirmed: bool


@router.post("/confirm", response_model=OwnerConfirmResponse)
async def confirm_ownership(
    body: OwnerConfirmRequest,
    request: Request,
    user: User = Depends(get_current_user),
    org: Organization = Depends(get_tenant),
    db: AsyncSession = Depends(get_control_db),
    host: Annotated[str | None, Header()] = None,
) -> OwnerConfirmResponse:
    """The owner of a workspace a partner named them owner of confirms, with
    the account step-up, that it is theirs: from then they count as its own
    (independent) admin (decisions §703). An owner whose access comes through
    the partner (an interim owner) cannot."""
    await check_rate_limit(
        "workspace_owner_confirm", request, limit=10, window_seconds=3600, subject=str(user.id)
    )
    if not _caller_owns(user, org):
        raise _owner_only()
    if org.owner_confirmed_at is not None:
        raise _owner_confirmed()
    if user.id in await admin_independence.partner_path_user_ids(db, org.id):
        raise _owner_confirm_partner()
    proofs = await require_account_step_up(
        user,
        body.step_up,
        db=db,
        operation=STEP_UP_OPERATION_WORKSPACE_OWNER_CONFIRM,
        host=host,
    )
    user_id, membership_id = user.id, user.membership.id
    org = await lock_organization(db, org)
    if org.owner_membership_id != membership_id:
        raise _owner_only()
    if org.owner_confirmed_at is not None:
        raise _owner_confirmed()
    owner_svc.confirm_owner(org)
    org_id = org.id
    try:
        await record_auth_audit_or_raise(
            organization_id=org_id,
            actor_id=user_id,
            action="workspace.owner_confirmed",
            entity_type="organization",
            entity_id=org_id,
            details={"user_id": str(user_id), "step_up": proofs},
        )
    except Exception:
        await db.rollback()
        raise HTTPException(status_code=503, detail=_AUDIT_UNAVAILABLE) from None
    await db.commit()
    return OwnerConfirmResponse(confirmed=True)


def _owner_confirmed() -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_409_CONFLICT,
        detail=coded_refusal(
            owner_svc.WORKSPACE_OWNER_CONFIRMED, owner_svc.OWNER_CONFIRMED_MESSAGE
        ),
    )


def _owner_confirm_partner() -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_409_CONFLICT,
        detail=coded_refusal(
            owner_svc.OWNER_CONFIRM_PARTNER_HELD, owner_svc.OWNER_CONFIRM_PARTNER_HELD_MESSAGE
        ),
    )


class OwnerRecoverRequest(BaseModel):
    step_up: MFAStepUpRequest | None = None


class OwnerRecoverResponse(BaseModel):
    email_sent: bool
    expires_at: datetime


@router.post("/recover", response_model=OwnerRecoverResponse, status_code=status.HTTP_202_ACCEPTED)
async def request_admin_recovery(
    body: OwnerRecoverRequest,
    request: Request,
    user: User = Depends(get_current_user),
    org: Organization = Depends(get_tenant),
    db: AsyncSession = Depends(get_control_db),
    host: Annotated[str | None, Header()] = None,
) -> OwnerRecoverResponse:
    """The owner of a workspace with no active admin asks to restore their
    admin access: after the account step-up, a single-use link goes to the
    account's own address."""
    await check_rate_limit(
        "workspace_admin_recovery", request, limit=5, window_seconds=3600, subject=str(user.id)
    )
    if not _caller_owns(user, org):
        raise _owner_only()
    if await admin_independence.has_independent_admin(db, org.id):
        raise _has_admin()
    # The link is built on the PLATFORM host (like an invitation's), never a
    # URL the workspace configured for itself: it carries a credential.
    require_link_base(org.slug, None)
    proofs = await require_account_step_up(
        user,
        body.step_up,
        db=db,
        operation=STEP_UP_OPERATION_WORKSPACE_ADMIN_RECOVERY,
        host=host,
    )
    user_id, email, full_name = user.id, user.email, user.full_name
    membership_id = user.membership.id
    org = await lock_organization(db, org)
    if org.owner_membership_id != membership_id:
        raise _owner_only()
    if await admin_independence.has_independent_admin(db, org.id):
        raise _has_admin()
    org_id, org_name, slug = org.id, org.name, org.slug
    try:
        await record_auth_audit_or_raise(
            organization_id=org_id,
            actor_id=user_id,
            action="workspace.admin_recovery_requested",
            entity_type="organization",
            entity_id=org_id,
            details={"step_up": proofs},
        )
    except Exception:
        await db.rollback()
        raise HTTPException(status_code=503, detail=_AUDIT_UNAVAILABLE) from None
    await db.commit()
    # One live link per owner: this one replaces any earlier one. Discarded on
    # any failure to send it, so no link exists that its owner never got.
    token, expires_at = await owner_svc.mint_recovery_token(org_id, membership_id)
    try:
        await send_set_password_email(
            owner_svc.recovery_email(
                to=email,
                full_name=full_name,
                org_name=org_name,
                link=owner_svc.recovery_url(tenant_base_url(slug, None), token),
            ),
            log_ref=f"owner_recovery org={org_id}",
        )
    except BaseException:
        await owner_svc.discard_recovery_token(token)
        raise
    return OwnerRecoverResponse(email_sent=True, expires_at=expires_at)


class OwnerRecoverConfirmRequest(BaseModel):
    token: str = Field(min_length=1, max_length=200)


class OwnerRecoverConfirmResponse(BaseModel):
    recovered: bool


@router.post("/recover/confirm", response_model=OwnerRecoverConfirmResponse)
async def confirm_admin_recovery(
    body: OwnerRecoverConfirmRequest,
    request: Request,
    user: User = Depends(get_current_user),
    org: Organization = Depends(get_tenant),
    db: AsyncSession = Depends(get_control_db),
) -> OwnerRecoverConfirmResponse:
    """Redeem the emailed link, signed in on the workspace as its owner: the
    owner's membership gets the system ``admin`` role. Any unusable link is
    ``410 owner_recovery_invalid``; the link is spent whatever the outcome."""
    await check_rate_limit(
        "workspace_admin_recovery_confirm",
        request,
        limit=10,
        window_seconds=60,
        subject=str(user.id),
    )
    redeemed = await owner_svc.redeem_recovery_token(body.token)
    membership = getattr(user, "membership", None)
    if redeemed is None or membership is None:
        raise _recovery_invalid()
    token_org_id, token_membership_id = redeemed
    if token_org_id != org.id or token_membership_id != membership.id:
        raise _recovery_invalid()
    user_id, user_active = user.id, user.is_active
    org = await lock_organization(db, org)
    if org.owner_membership_id != token_membership_id:
        raise _recovery_invalid()
    owner = await load_member(db, user_id, org.id, active_only=False)
    if owner is None or not user_active or not owner.membership.is_active:
        raise _recovery_invalid()
    if owner.membership.roles_held_at is not None:
        # Unreachable: an owner's roles are never held (no hold is placed on
        # the owner, a transfer to a held member is refused, a handover skips
        # one, and the operator releases the hold it overrides; decisions
        # §703). Refused rather than "recovered": the grant below would change
        # nothing while the hold stands.
        raise _recovery_invalid()
    if await admin_independence.has_independent_admin(db, org.id):
        raise _has_admin()
    admin_role = (
        await db.execute(
            select(Role).where(Role.name == ROLE_ADMIN, Role.organization_id.is_(None))
        )
    ).scalar_one()
    if not any(r.id == admin_role.id for r in owner.granted_roles):
        db.add(UserRole(membership_id=token_membership_id, role_id=admin_role.id))
        await admin_independence.note_admin_grant(
            db,
            org.id,
            owner.membership,
            had_admin=False,
            has_admin=True,
            granted_by_id=None,
            via=admin_independence.GRANT_VIA_RECOVERY,
        )
    org_id = org.id
    try:
        await db.flush()
        await record_auth_audit_or_raise(
            organization_id=org_id,
            actor_id=user_id,
            action="workspace.admin_recovered",
            entity_type="organization",
            entity_id=org_id,
            details={"user_id": str(user_id), "role_granted": ROLE_ADMIN},
        )
    except Exception:
        await db.rollback()
        raise HTTPException(status_code=503, detail=_AUDIT_UNAVAILABLE) from None
    await db.commit()
    await owner_svc.notify_admin_recovered(org_id, user_id)
    return OwnerRecoverConfirmResponse(recovered=True)


# --- ownership claims (services/owner_claims) --------------------------------


class OwnerClaimOut(BaseModel):
    claimant_user_id: str
    claimant_name: str
    started_at: datetime
    completes_at: datetime
    expedited: bool


class OwnerClaimState(BaseModel):
    claim: OwnerClaimOut | None


class OwnerClaimRequest(BaseModel):
    step_up: MFAStepUpRequest | None = None


def _claim_out(view: claims_svc.ClaimView | None) -> OwnerClaimState:
    if view is None:
        return OwnerClaimState(claim=None)
    return OwnerClaimState(
        claim=OwnerClaimOut(
            claimant_user_id=str(view.claimant_user_id),
            claimant_name=view.claimant_name,
            started_at=view.started_at,
            completes_at=view.completes_at,
            expedited=view.expedited,
        )
    )


def _is_admin(user: User) -> bool:
    return any(r.name == ROLE_ADMIN and r.organization_id is None for r in user.roles)


@router.get("/claim", response_model=OwnerClaimState)
async def get_owner_claim(
    user: User = Depends(get_current_user),
    org: Organization = Depends(get_tenant),
    db: AsyncSession = Depends(get_control_db),
) -> OwnerClaimState:
    """The open ownership claim, for the workspace's admins and its owner."""
    if not (_caller_owns(user, org) or _is_admin(user)):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Admins only.")
    return _claim_out(await claims_svc.claim_view(db, org.id))


@router.post("/claim", response_model=OwnerClaimState, status_code=status.HTTP_201_CREATED)
async def start_owner_claim(
    body: OwnerClaimRequest,
    request: Request,
    user: User = Depends(get_current_user),
    org: Organization = Depends(get_tenant),
    db: AsyncSession = Depends(get_control_db),
    host: Annotated[str | None, Header()] = None,
) -> OwnerClaimState:
    """An active independent admin who is not the owner claims ownership.
    The owner is emailed at once and daily, and can cancel; with no cancel,
    ownership moves after the wait (``services/owner_claims``)."""
    await check_rate_limit(
        "workspace_owner_claim", request, limit=5, window_seconds=3600, subject=str(user.id)
    )
    membership = getattr(user, "membership", None)
    if membership is None:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=coded_refusal(
                claims_svc.OWNER_CLAIM_NOT_ALLOWED, claims_svc.OWNER_CLAIM_NOT_ALLOWED_MESSAGE
            ),
        )
    # The cheap refusals before the step-up, so nobody proves who they are
    # for an answer that was always no; all re-checked under the lock.
    if _caller_owns(user, org):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=coded_refusal(
                owner_svc.WORKSPACE_OWNER_ALREADY, owner_svc.OWNER_ALREADY_MESSAGE
            ),
        )
    if await claims_svc.claim_blocked_by_handover(db, org):
        raise _handover_pending()
    if not await claims_svc._claimant_eligible(db, org, membership.id):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=coded_refusal(
                claims_svc.OWNER_CLAIM_NOT_ALLOWED, claims_svc.OWNER_CLAIM_NOT_ALLOWED_MESSAGE
            ),
        )
    if await claims_svc.open_claim(db, org.id) is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=coded_refusal(claims_svc.OWNER_CLAIM_OPEN, claims_svc.OWNER_CLAIM_OPEN_MESSAGE),
        )
    cooldown = await claims_svc.claim_cooldown_refusal(db, org, user.id)
    if cooldown is not None:
        raise HTTPException(status_code=cooldown.status, detail=cooldown.detail)
    # Before the lock: a passkey proof commits this session.
    proofs = await require_account_step_up(
        user,
        body.step_up,
        db=db,
        operation=STEP_UP_OPERATION_WORKSPACE_OWNER_CLAIM,
        host=host,
    )
    user_id, membership_id = user.id, membership.id
    try:
        started = await claims_svc.start_claim(
            db, org, user_id=user_id, membership_id=membership_id, proofs=proofs
        )
    except claims_svc.OwnerClaimRefused as exc:
        await db.rollback()
        raise HTTPException(status_code=exc.status, detail=exc.detail) from None
    except Exception:
        await db.rollback()
        raise HTTPException(status_code=503, detail=_AUDIT_UNAVAILABLE) from None
    # The owner hears at once; a failed send is retried by the sweep. The
    # workspace's other independent admins hear once (decisions §703).
    await claims_svc.notify_owner(started.claim_id)
    await claims_svc.notify_other_admins(started.claim_id)
    return _claim_out(await claims_svc.claim_view(db, org.id))


@router.post("/claim/cancel", status_code=status.HTTP_204_NO_CONTENT)
async def cancel_owner_claim(
    request: Request,
    body: OwnerClaimRequest | None = None,
    user: User = Depends(get_current_user),
    org: Organization = Depends(get_tenant),
    db: AsyncSession = Depends(get_control_db),
    host: Annotated[str | None, Header()] = None,
) -> None:
    """The owner cancels the open claim: one action, with the owner's account
    step-up. An owner who is not an admin and has cancelled too many is
    refused (``409 owner_claim_cancel_limit``, ``services/owner_claims``)."""
    await check_rate_limit(
        "workspace_owner_claim_cancel", request, limit=20, window_seconds=60, subject=str(user.id)
    )
    membership = getattr(user, "membership", None)
    if not _caller_owns(user, org) or membership is None:
        raise _owner_only()
    # The cheap refusals before the step-up; re-checked under the lock.
    owner_is_admin = _is_admin(user)
    if await claims_svc.open_claim(db, org.id) is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=coded_refusal(claims_svc.OWNER_CLAIM_NONE, claims_svc.OWNER_CLAIM_NONE_MESSAGE),
        )
    if await claims_svc.cancel_capped(db, org, owner_is_admin=owner_is_admin):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=coded_refusal(
                claims_svc.OWNER_CLAIM_CANCEL_LIMIT, claims_svc.OWNER_CLAIM_CANCEL_LIMIT_MESSAGE
            ),
        )
    # Before the lock: a passkey proof commits this session.
    proofs = await require_account_step_up(
        user,
        body.step_up if body is not None else None,
        db=db,
        operation=STEP_UP_OPERATION_WORKSPACE_OWNER_CLAIM_CANCEL,
        host=host,
    )
    user_id, membership_id = user.id, membership.id
    try:
        await claims_svc.cancel_claim(
            db,
            org,
            user_id=user_id,
            membership_id=membership_id,
            owner_is_admin=owner_is_admin,
            proofs=proofs,
        )
    except claims_svc.OwnerClaimRefused as exc:
        await db.rollback()
        raise HTTPException(status_code=exc.status, detail=exc.detail) from None
    except Exception:
        await db.rollback()
        raise HTTPException(status_code=503, detail=_AUDIT_UNAVAILABLE) from None


@router.post("/claim/withdraw", status_code=status.HTTP_204_NO_CONTENT)
async def withdraw_owner_claim(
    request: Request,
    user: User = Depends(get_current_user),
    org: Organization = Depends(get_tenant),
    db: AsyncSession = Depends(get_control_db),
) -> None:
    """The claimant withdraws their own open claim, with one click
    (``workspace.owner_claim_withdrawn``). Anyone else is refused (403)."""
    await check_rate_limit(
        "workspace_owner_claim_withdraw", request, limit=20, window_seconds=60, subject=str(user.id)
    )
    try:
        await claims_svc.withdraw_claim(db, org, user_id=user.id)
    except claims_svc.OwnerClaimRefused as exc:
        await db.rollback()
        raise HTTPException(status_code=exc.status, detail=exc.detail) from None
    except Exception:
        await db.rollback()
        raise HTTPException(status_code=503, detail=_AUDIT_UNAVAILABLE) from None

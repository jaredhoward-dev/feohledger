"""The person changing their own account's address (`/api/auth/account/email`),
``docs/decisions.md`` §952. The rules are ``services/email_change``.

- ``GET``: whether this session may, and the request that is waiting.
- ``POST``: ask. The account's own session, then its step-up; mails a link to
  the new address and a notice to the present one. Changes nothing.
- ``DELETE``: cancel the waiting request.
- ``POST /confirm``: change it. The account's own session again, plus the
  mailed token. A POST from a page the person presses a button on, because
  mail scanners open links.

A session a workspace's identity provider opened is refused 403
``account_proof_required`` on every one of them, whatever the account: it
speaks for one membership (§717), and the refusal depends only on how the
session signed in.
"""

from __future__ import annotations

import logging
import uuid
from datetime import datetime
from typing import Annotated
from urllib.parse import quote

from fastapi import APIRouter, Depends, Header, HTTPException, Request, status
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.auth import (
    ACCOUNT_PROOF_REQUIRED,
    _client_ip,
    _revoke_other_sessions_after,
    require_account_step_up,
    session_is_own_proof,
)
from app.api.deps import get_current_user
from app.api.openapi_refusals import refusal_responses
from app.api.refusals import coded_refusal
from app.database import get_control_db
from app.models.organization import Organization
from app.models.user import User
from app.schemas.auth import STEP_UP_OPERATION_ACCOUNT_EMAIL_CHANGE, MFAStepUpRequest
from app.services import audit_outbox, email_change
from app.services.audit_dispatch import dispatch_auth_audit, record_auth_audit_or_raise
from app.services.rate_limit import auth_identity_key, check_rate_limit
from app.tenant import get_tenant
from app.utils.detached_tasks import spawn_detached
from app.utils.emails import is_reserved_erasure_address, looks_like_email, normalize_email
from app.utils.tenant_urls import tenant_base_url

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/auth/account/email", tags=["auth"])

#: Requests per account per hour, wrong passwords included.
REQUEST_RATE_LIMIT_PER_HOUR = 5
#: Mails to one address per hour, whoever asks: nobody's mailbox is flooded by
#: several accounts. Spent for every address alike, so it says nothing of it.
ADDRESS_RATE_LIMIT_PER_HOUR = 3
CONFIRM_RATE_LIMIT_PER_MINUTE = 20

EMAIL_CHANGE_ADDRESS_INVALID = "email_change_address_invalid"
EMAIL_CHANGE_SAME_ADDRESS = "email_change_same_address"
EMAIL_CHANGE_MANAGED = "email_change_managed"
EMAIL_CHANGE_OWNERSHIP_OPEN = "email_change_ownership_open"
EMAIL_CHANGE_INVALID = "email_change_invalid"
EMAIL_CHANGE_UNAVAILABLE = "email_change_unavailable"
#: The address WAS changed; ending the other sessions or the old links failed.
EMAIL_CHANGED_NOT_SIGNED_OUT = "email_changed_not_signed_out"

_REFUSALS = {
    EMAIL_CHANGE_MANAGED: (
        "A workspace you belong to, or belonged to, signs people in through its own identity "
        "provider or directory, which finds you by this address. Ask its administrator."
    ),
    EMAIL_CHANGE_OWNERSHIP_OPEN: (
        "An ownership claim, dispute or invitation that involves you is open. Your address "
        "can be changed once it is settled."
    ),
}


class EmailChangePending(BaseModel):
    new_email: str
    expires_at: datetime


class EmailChangeStatus(BaseModel):
    can_change: bool
    #: Why not: a refusal code of this module, or ``account_proof_required``.
    reason: str | None = None
    pending: EmailChangePending | None = None


class EmailChangeRequestBody(BaseModel):
    #: No minimum: a blank one gets this route's own refusal, in the reader's language.
    new_email: str = Field(max_length=320)
    step_up: MFAStepUpRequest | None = None


class EmailChangeConfirmBody(BaseModel):
    token: str = Field(min_length=1, max_length=512)


class EmailChangeConfirmed(BaseModel):
    email: str


def _refused(code: str) -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_409_CONFLICT, detail=coded_refusal(code, _REFUSALS[code])
    )


def _unavailable() -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
        detail=coded_refusal(
            EMAIL_CHANGE_UNAVAILABLE, "Your address could not be changed just now. Try again."
        ),
    )


async def _require_own_proof(db: AsyncSession, user: User) -> None:
    if not await session_is_own_proof(db, user):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=coded_refusal(
                ACCOUNT_PROOF_REQUIRED,
                "Sign in with your own password or passkey to change your address.",
            ),
        )


@router.get("", response_model=EmailChangeStatus)
async def email_change_status(
    user: User = Depends(get_current_user),
    _org: Organization = Depends(get_tenant),
    db: AsyncSession = Depends(get_control_db),
) -> EmailChangeStatus:
    if not await session_is_own_proof(db, user):
        return EmailChangeStatus(can_change=False, reason=ACCOUNT_PROOF_REQUIRED)
    now = email_change.utcnow()
    reason = await email_change.refusal(db, user.id, now=now)
    waiting = await email_change.standing_request(db, user, now=now)
    return EmailChangeStatus(
        can_change=reason is None,
        reason=reason,
        pending=EmailChangePending(new_email=waiting.new_email, expires_at=waiting.expires_at)
        if waiting is not None
        else None,
    )


@router.post(
    "",
    response_model=EmailChangePending,
    status_code=status.HTTP_202_ACCEPTED,
    responses=refusal_responses(
        {
            400: "The password or second factor did not verify.",
            409: "The address cannot be changed now; the code says why.",
        }
    ),
)
async def request_email_change(
    body: EmailChangeRequestBody,
    request: Request,
    user: User = Depends(get_current_user),
    org: Organization = Depends(get_tenant),
    db: AsyncSession = Depends(get_control_db),
    host: Annotated[str | None, Header()] = None,
) -> EmailChangePending:
    """Ask for the change. The answer is the same whether or not the address
    already has an account, and nothing on this path looks."""
    # Own-proof first, so another workspace's identity provider cannot spend
    # the person's hourly budget.
    await _require_own_proof(db, user)
    await check_rate_limit(
        "account_email_change",
        limit=REQUEST_RATE_LIMIT_PER_HOUR,
        window_seconds=3600,
        subject=str(user.id),
    )
    new_email = normalize_email(body.new_email)
    if not looks_like_email(new_email) or is_reserved_erasure_address(new_email):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=coded_refusal(EMAIL_CHANGE_ADDRESS_INVALID, "Enter a valid email address."),
        )
    if new_email == normalize_email(user.email):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=coded_refusal(
                EMAIL_CHANGE_SAME_ADDRESS, "That is already your account's address."
            ),
        )
    now = email_change.utcnow()
    if (code := await email_change.refusal(db, user.id, now=now)) is not None:
        raise _refused(code)
    # The account's mail is linked on the platform's own host, never one a
    # workspace chose (§703).
    base = tenant_base_url(org.slug, None)
    if not base:
        logger.error("Address change refused: no tenant base URL configured")
        raise _unavailable()
    # A passkey proof commits this session, so it comes before any write.
    proofs = await require_account_step_up(
        user,
        body.step_up,
        db=db,
        operation=STEP_UP_OPERATION_ACCOUNT_EMAIL_CHANGE,
        host=host,
    )
    # After the proof, so a session alone cannot spend an address's budget.
    await check_rate_limit(
        "account_email_change_address",
        limit=ADDRESS_RATE_LIMIT_PER_HOUR,
        window_seconds=3600,
        subject=auth_identity_key(new_email),
    )
    token, expires_at = await email_change.record_request(db, user, new_email=new_email, now=now)
    try:
        # This workspace's trail, and without the address: it is unproved, and
        # the person's to name.
        await record_auth_audit_or_raise(
            organization_id=org.id,
            actor_id=user.id,
            action=email_change.REQUESTED_ACTION,
            entity_id=user.id,
            details={"step_up": proofs, "ip": _client_ip(request)},
        )
    except Exception:
        await db.rollback()
        raise _unavailable() from None
    await db.commit()
    spawn_detached(
        email_change.send_request_mails(
            user_id=user.id,
            previous_email=user.email,
            new_email=new_email,
            full_name=user.full_name,
            url=f"{base}/profile/confirm-email?token={quote(token)}",
        ),
        name="account_email.request_mails",
    )
    return EmailChangePending(new_email=new_email, expires_at=expires_at)


@router.delete("", status_code=status.HTTP_204_NO_CONTENT)
async def cancel_email_change(
    user: User = Depends(get_current_user),
    org: Organization = Depends(get_tenant),
    db: AsyncSession = Depends(get_control_db),
) -> None:
    """Drop the waiting request. No step-up: it only ever keeps things as they
    are, and whoever finds a request they did not make should stop it at once."""
    await _require_own_proof(db, user)
    cancelled = await email_change.cancel(db, user.id)
    await db.commit()
    if cancelled:
        await dispatch_auth_audit(
            organization_id=org.id,
            actor_id=user.id,
            action=email_change.CANCELLED_ACTION,
            entity_id=user.id,
            details={},
        )


@router.post(
    "/confirm",
    response_model=EmailChangeConfirmed,
    responses=refusal_responses({409: "The address cannot be changed now; the code says why."}),
)
async def confirm_email_change(
    body: EmailChangeConfirmBody,
    user: User = Depends(get_current_user),
    _org: Organization = Depends(get_tenant),
    db: AsyncSession = Depends(get_control_db),
) -> EmailChangeConfirmed:
    """Change the address. Every other session of the account ends, in every
    workspace; this one stays."""
    await _require_own_proof(db, user)
    user_id: uuid.UUID = user.id
    await check_rate_limit(
        "account_email_confirm",
        limit=CONFIRM_RATE_LIMIT_PER_MINUTE,
        window_seconds=60,
        subject=str(user_id),
    )
    try:
        changed = await email_change.confirm(
            db, user_id=user_id, token=body.token, now=email_change.utcnow()
        )
    except email_change.ChangeRefused as exc:
        await db.rollback()
        raise _refused(exc.code) from None
    except email_change.LinksNotEnded:
        await db.rollback()
        raise _unavailable() from None
    except email_change.RequestInvalid as exc:
        # One answer for every reason, an address taken meanwhile included.
        if isinstance(exc, email_change.AddressTaken):
            await db.commit()
        else:
            await db.rollback()
        raise HTTPException(
            status_code=status.HTTP_410_GONE,
            detail=coded_refusal(
                EMAIL_CHANGE_INVALID,
                "This link can't be used. It may have expired or been used or replaced, or it "
                "was asked for by a different account than the one you are signed in to. Ask "
                "for the change again on your profile page.",
            ),
        ) from None
    await db.commit()
    # The change is made: nothing from here may stop the rest, or read as "not
    # changed". Access first, before anything that waits on a mail server or on
    # each workspace's database.
    ended = True
    for step, finish in (
        ("sessions", lambda: _revoke_other_sessions_after(user, reason="email_changed")),
        ("links", lambda: email_change.end_mailed_links(user_id)),
    ):
        try:
            await finish()
        except Exception as exc:  # noqa: BLE001 -- answered below
            ended = False
            logger.error(
                "Address changed, %s not ended (user=%s): %s", step, user_id, type(exc).__name__
            )
    spawn_detached(
        email_change.send_changed_notice(user_id=user_id, changed=changed),
        name="account_email.changed_notice",
    )
    await audit_outbox.deliver_now(changed.owed)
    if not ended:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=coded_refusal(
                EMAIL_CHANGED_NOT_SIGNED_OUT,
                "Your address was changed, but your other sessions may still be signed in. "
                "Sign out everywhere on your profile page.",
            ),
        )
    return EmailChangeConfirmed(email=changed.email)

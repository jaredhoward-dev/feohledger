"""Out-of-office delegation: the caller's own, in the workspace they are
signed in to (``/api/auth/delegation``).

A delegation belongs to one MEMBERSHIP (#614 Phase 5, decisions §727,
``memberships.delegate_to_id`` / ``delegate_until``): it is read and written
through the session's membership, names a colleague who is an active member
of the same workspace, and routes only that workspace's approvals. A person
who works in several workspaces sets one in each; what they set here is
invisible to, and changes nothing in, the others. That is why an account
several workspaces share is no longer refused (§698 refused it while the
delegation was an account-level field that named no workspace).

The routes keep the paths and shapes they had in ``api/auth.py``. Eligibility
is ``services/delegation.is_eligible_delegate``, the one predicate the write,
the picker and approval routing all read (decisions §511).
"""

import uuid
from datetime import UTC, datetime

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_user, require_permission
from app.api.openapi_refusals import refusal_responses
from app.api.permissions import PERM_INVOICE_APPROVE
from app.api.refusals import coded_refusal
from app.database import get_control_db
from app.models.membership import Membership
from app.models.user import User
from app.services.audit_dispatch import dispatch_auth_audit
from app.services.delegation import (
    delegation_of,
    is_eligible_delegate,
    lock_workspace_delegations,
)
from app.services.memberships import (
    MEMBERSHIP_ENDED,
    bound_members,
    load_member,
    lock_own_membership,
    members_query,
)

router = APIRouter(prefix="/auth", tags=["auth"])


class SetDelegateRequest(BaseModel):
    delegate_to_id: str
    until: str  # ISO datetime


class DelegationResponse(BaseModel):
    delegate_to_id: str | None = None
    delegate_to_name: str | None = None
    until: str | None = None
    is_active: bool = False


class DelegateCandidateResponse(BaseModel):
    """Who the caller may name as their delegate: id and display name only,
    the same minimal projection as `/api/invoices/assignable-reviewers`."""

    id: str
    full_name: str


# The coded refusals `POST /api/auth/delegation` answers with, so `/profile`
# states each in the reader's language (`frontend/src/lib/api/authRefusals.ts`).
DELEGATION_INVALID_ID = "delegation_invalid_id"
DELEGATION_SELF = "delegation_self"
DELEGATION_UNTIL_INVALID = "delegation_until_invalid"
DELEGATION_UNTIL_PAST = "delegation_until_past"
DELEGATION_DELEGATE_NOT_FOUND = "delegation_delegate_not_found"
DELEGATION_DELEGATE_CANNOT_APPROVE = "delegation_delegate_cannot_approve"


@router.get("/delegation", response_model=DelegationResponse)
async def get_delegation(
    db: AsyncSession = Depends(get_control_db),
    user: User = Depends(get_current_user),
):
    """The caller's delegation status in this workspace."""
    delegate_to_id, until = delegation_of(user)
    is_active = bool(delegate_to_id and until and until > datetime.now(UTC))
    delegate_name = None
    if delegate_to_id:
        # Named only as a member of THIS workspace: a delegate who is not one
        # is not someone routing here would send work to (#614, §698).
        delegate = await load_member(db, delegate_to_id, user.workspace_id)
        if delegate:
            delegate_name = delegate.full_name
        else:
            is_active = False

    return DelegationResponse(
        delegate_to_id=str(delegate_to_id) if delegate_to_id else None,
        delegate_to_name=delegate_name,
        until=until.isoformat() if until else None,
        is_active=is_active,
    )


@router.get("/delegation/candidates", response_model=list[DelegateCandidateResponse])
async def list_delegate_candidates(
    db: AsyncSession = Depends(get_control_db),
    user: User = Depends(require_permission(PERM_INVOICE_APPROVE)),
):
    """The colleagues `POST /api/auth/delegation` would accept as the caller's
    delegate: exactly `delegation.is_eligible_delegate` (active, in the
    caller's workspace, not the caller, able to approve), the predicate the
    write and routing read too.

    Gated on `invoice.approve`, like the write: delegation is for people who
    approve, and the list is a roster of every approver in the org — not
    something to hand a clerk or a read-only role (decisions §511). It carries
    only id and display name."""
    candidates = await bound_members(
        db,
        members_query(user.workspace_id).where(User.id != user.id).order_by(User.full_name),
    )
    return [
        DelegateCandidateResponse(id=str(candidate.id), full_name=candidate.full_name)
        for candidate in candidates
        if is_eligible_delegate(user, candidate)
    ]


def _parse_delegate_until(raw: str) -> datetime:
    """Parse the `until` instant, or raise a 422.

    Two things this must not do, both of which it used to. First, raise a bare
    `ValueError` out of the handler on an unparseable string — that is a 500 on
    attacker-controlled input, not a validation error. Second, hand a NAIVE
    datetime to a `timestamptz` column: asyncpg accepts it and Postgres reads it
    in the *session's* timezone, so the same submitted wall-clock time means a
    different instant depending on server config, while `get_delegation` and
    `approval_chain.resolve_assignee` both compare it against `now(UTC)`. A
    naive value is therefore interpreted as UTC here, explicitly.

    An `until` already in the past is refused rather than stored: it would leave
    the caller believing they are out of office while `resolve_assignee`'s
    `delegate_until > now` test never fires.
    """
    try:
        parsed = datetime.fromisoformat(raw)
    except (TypeError, ValueError) as exc:
        raise HTTPException(
            status_code=422,
            detail=coded_refusal(DELEGATION_UNTIL_INVALID, "`until` must be an ISO-8601 datetime."),
        ) from exc
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=UTC)
    if parsed <= datetime.now(UTC):
        raise HTTPException(
            status_code=422,
            detail=coded_refusal(DELEGATION_UNTIL_PAST, "`until` must be in the future."),
        )
    return parsed


@router.post(
    "/delegation",
    response_model=DelegationResponse,
    responses=refusal_responses(
        {404: "No such delegate.", 409: "The caller is no longer a member of the workspace."}
    ),
)
async def set_delegation(
    body: SetDelegateRequest,
    db: AsyncSession = Depends(get_control_db),
    user: User = Depends(require_permission(PERM_INVOICE_APPROVE)),
):
    """Set out-of-office delegation in this workspace — its approvals route to
    the delegate.

    Who receives your approval assignments is an access-control fact, so the
    change is audited (PII-free — ids and the window only). It is not a
    privilege grant: the delegate acts with their own roles, limits and
    segregation-of-duties set. And it is refused for a delegate who could not
    approve at all (no `invoice.approve`): approvals routed to them would sit
    with someone who can never act on them (decisions §511). The caller must
    hold `invoice.approve` too — there is nothing of a non-approver's to hand
    on. The same predicate (`delegation.is_eligible_delegate`) is re-read every
    time routing follows the delegation, so one that goes stale later falls
    back to the delegator instead of stranding the invoice.

    Reading and clearing your own delegation stay open to every signed-in
    user, so someone who has since lost `invoice.approve` can still see and
    end a stale one.
    """
    try:
        delegate_id = uuid.UUID(body.delegate_to_id)
    except (TypeError, ValueError) as exc:
        # An unparseable id is a validation error, not a 500.
        raise HTTPException(
            status_code=422,
            detail=coded_refusal(DELEGATION_INVALID_ID, "`delegate_to_id` must be a UUID."),
        ) from exc
    if delegate_id == user.id:
        raise HTTPException(
            status_code=422,
            detail=coded_refusal(DELEGATION_SELF, "Cannot delegate to yourself."),
        )

    until = _parse_delegate_until(body.until)

    # Serialized with membership endings in this workspace, before the
    # delegate is read: the delegate's membership cannot be ended between the
    # check below and this write committing without that ending then seeing,
    # and clearing, this delegation (`services/delegation`).
    await lock_workspace_delegations(db, user.workspace_id)

    # Verify the delegate exists, is in the same workspace, and can actually
    # sign in. A DEACTIVATED delegate is the quiet failure mode this guard
    # exists for: `review.assign_reviewer` reassigns the invoice to them
    # unconditionally, so every routed approval would land on an account that
    # can never open it, and the invoice sits in the queue owned by nobody.
    # Loaded AS A MEMBER of the caller's workspace (#614 Phase 2): someone
    # who is not an active member here does not exist for this route, whatever
    # they are in another workspace the caller also belongs to.
    delegate = await load_member(db, delegate_id, user.workspace_id)
    # Under the lock, straight from the table: `load_member` may hand back a
    # membership this session loaded before the lock was granted.
    delegate_is_member = (
        await db.execute(
            select(Membership.id).where(
                Membership.user_id == delegate_id,
                Membership.organization_id == user.workspace_id,
                Membership.is_active.is_(True),
            )
        )
    ).first() is not None
    if not delegate or not delegate.is_active or not delegate_is_member:
        raise HTTPException(
            status_code=404,
            detail=coded_refusal(DELEGATION_DELEGATE_NOT_FOUND, "Delegate user not found."),
        )
    if not is_eligible_delegate(user, delegate):
        # Exists, same workspace, active, not the caller (checked above): what
        # is left of the shared predicate is the approve permission.
        raise HTTPException(
            status_code=422,
            detail=coded_refusal(
                DELEGATION_DELEGATE_CANNOT_APPROVE,
                "That colleague cannot approve invoices, so approvals routed to them "
                "could never be acted on.",
            ),
        )

    # Written on the session's MEMBERSHIP, never the account: the person's
    # other workspaces neither see nor follow it (decisions §727).
    membership = await lock_own_membership(db, user)
    if membership is None:
        # Ended since this request was authenticated: an ended membership
        # holds no delegation, and writing one would wake on reactivation.
        raise HTTPException(
            status_code=409,
            detail=coded_refusal(MEMBERSHIP_ENDED, "You are no longer a member of this workspace."),
        )
    membership.delegate_to_id = delegate_id
    membership.delegate_until = until
    await db.commit()

    await dispatch_auth_audit(
        organization_id=user.workspace_id,
        actor_id=user.id,
        action="auth.delegation.set",
        entity_id=user.id,
        details={"delegate_to_id": str(delegate_id), "until": until.isoformat()},
    )

    return DelegationResponse(
        delegate_to_id=str(delegate_id),
        delegate_to_name=delegate.full_name,
        until=until.isoformat(),
        is_active=True,
    )


@router.delete("/delegation", status_code=204)
async def clear_delegation(
    db: AsyncSession = Depends(get_control_db),
    user: User = Depends(get_current_user),
):
    """Clear the caller's out-of-office delegation in this workspace. Audited
    for the same reason setting it is."""
    membership = await lock_own_membership(db, user)
    if membership is None:
        # Ended since this request was authenticated: already cleared.
        return
    had_delegate = membership.delegate_to_id
    membership.delegate_to_id = None
    membership.delegate_until = None
    await db.commit()

    if had_delegate:
        await dispatch_auth_audit(
            organization_id=user.workspace_id,
            actor_id=user.id,
            action="auth.delegation.cleared",
            entity_id=user.id,
            details={"delegate_to_id": str(had_delegate)},
        )

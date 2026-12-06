"""Out-of-office delegation: who may stand in for an approver (decisions §511).

The one eligibility predicate for a delegate. It is read at every place a
delegation is either accepted or followed:

* ``POST /api/auth/delegation`` (the write) and ``GET
  /api/auth/delegation/candidates`` (its picker), so the picker never offers
  someone the write would refuse;
* ``approval_chain.resolve_assignee`` (routing: ``review.assign_reviewer``) and
  ``approval_chain._resolve_authorized_approvers`` (a named approver's delegate
  clearing their level), so a delegation that WAS valid when saved is
  re-checked every time it is followed.

The re-check is the point. A delegation is stored once and followed for days;
in between the delegate can be deactivated, lose ``invoice.approve`` (a role
edit or a SCIM push), or — for a row saved before §511 added the check — never
have held it. Following such a delegation strands the invoice with someone who
can never act on it, so routing instead keeps the original reviewer.

Whether the delegate can clear one PARTICULAR invoice (segregation of duties,
the money gates) is a further, per-invoice question answered by
``review.delegate_refusal`` from the approval path's own gates.

Delegation is followed IN ONE WORKSPACE (#614 Phase 2, decisions §693): the
one the assignment is in. Both people are loaded as members of it
(``memberships.load_member``), so the delegate's ``invoice.approve`` is read
off THAT membership's roles, and a delegate who is not an active member there
is no delegate at all. ``User.delegate_to_id`` itself is still account-level
(one delegate for every workspace); a per-membership delegation is Phase 5.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime

from sqlalchemy.ext.asyncio import AsyncSession

from app.models.user import User
from app.services.memberships import load_member, membership_count


def can_approve(candidate) -> bool:
    """Whether ``candidate``'s roles grant ``invoice.approve`` — resolved through
    ``effective_permissions``, so a custom role granted it qualifies and an
    ap_clerk does not. ``candidate`` must have its membership in the workspace
    being asked about bound (``User.roles`` raises otherwise)."""
    from app.api.permissions import PERM_INVOICE_APPROVE, effective_permissions

    return PERM_INVOICE_APPROVE in effective_permissions(getattr(candidate, "roles", None))


def is_eligible_delegate(delegator, delegate) -> bool:
    """Whether ``delegate`` may stand in for ``delegator``: exists, is not the
    delegator, acts in the same workspace as the delegator (both bound to their
    membership there), is active, and can approve in it."""
    return (
        delegate is not None
        and delegate.id != delegator.id
        and delegate.workspace_id == delegator.workspace_id
        and bool(delegate.is_active)
        and can_approve(delegate)
    )


def delegation_in_force(user, *, now: datetime | None = None) -> bool:
    """Whether ``user`` has a delegation whose window is still open."""
    now = now or datetime.now(UTC)
    return bool(user.delegate_to_id and user.delegate_until and user.delegate_until > now)


async def eligible_delegate_of(
    user_id: uuid.UUID, control_db: AsyncSession, organization_id: uuid.UUID
) -> User | None:
    """The delegate an assignment to ``user_id`` in workspace
    ``organization_id`` should go to right now, or ``None`` — the person is not
    a member there, no delegation in force, or a delegate who fails
    :func:`is_eligible_delegate` in that workspace today (including one who is
    not an active member of it). Returned bound to their membership there.

    The DELEGATOR's membership may be inactive: a person removed from the
    workspace still has their standing delegation followed, exactly as a
    deactivated account's was before memberships carried the flag."""
    # The delegator's roles are never read here (only their delegation), so
    # they are not loaded: this runs once per approver on the approval path.
    delegator = await load_member(
        control_db, user_id, organization_id, active_only=False, load_roles=False
    )
    if delegator is None or not delegation_in_force(delegator):
        return None
    # The delegation lives on the ACCOUNT and records no workspace, so for an
    # account several workspaces share it cannot say which one it was meant
    # for: it routes nowhere (fail closed) until Phase 3 moves it onto the
    # membership. Without this, an out-of-office set in workspace A would hand
    # a named approver seat in B to someone B never chose (#614, decisions
    # §693; money-path review of Phase 2).
    if await membership_count(control_db, user_id) > 1:
        return None
    delegate = await load_member(control_db, delegator.delegate_to_id, organization_id)
    if not is_eligible_delegate(delegator, delegate):
        return None
    return delegate

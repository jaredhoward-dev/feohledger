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

A delegation belongs to ONE MEMBERSHIP (#614 Phase 5, decisions §727):
``memberships.delegate_to_id`` / ``delegate_until``. It is set in the
workspace the person is signed in to, names a colleague who is an active
member of that same workspace, and is followed only for assignments in that
workspace. An out-of-office in workspace A never routes B's approvals, so an
account several workspaces share may set one in each (the §698 refusal is
gone: it existed because the delegation used to live on the account and
named no workspace). Both people are loaded as members of the workspace
(``memberships.load_member``), so the delegate's ``invoice.approve`` is read
off THAT membership's roles, and a delegate who is not an active member there
is no delegate at all. Ending either membership ends the delegation
(``models/membership.py``: the delegator's is cleared with their membership,
and every delegation naming an ended member is cleared with theirs), so a
later reactivation cannot wake one.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.membership import Membership
from app.models.user import User
from app.services.audit_dispatch import dispatch_auth_audit
from app.services.memberships import load_member
from app.services.post_commit import enqueue_post_commit

# ---------------------------------------------------------------------------
# Ending a delegation with a membership (decisions §727)
# ---------------------------------------------------------------------------
#
# Two writes must not pass each other: someone naming D as their delegate, and
# the workspace ending D's membership (or the delegator's own). Either order
# is fine; interleaved, the clear runs before the pointer is committed and the
# pointer survives on a row that names an ended member, to wake when D is
# reactivated. Row locks cannot close that (the clear does not see a row that
# does not name D yet), so both take ONE transaction-scoped advisory lock per
# workspace, first: the write then re-reads D's membership, and the clear
# runs on a fresh snapshot. Taken before any membership row lock on both
# sides, and in workspace order when one flush ends several.


def delegations_lock_stmt(organization_id: uuid.UUID):
    """``SELECT pg_advisory_xact_lock(...)`` for one workspace's delegations."""
    return select(
        func.pg_advisory_xact_lock(func.hashtextextended(f"delegations:{organization_id}", 0))
    )


async def lock_workspace_delegations(db: AsyncSession, organization_id: uuid.UUID) -> None:
    """Serialize delegation writes and membership endings in one workspace
    until this transaction ends (see the note above)."""
    await db.execute(delegations_lock_stmt(organization_id))


def clear_delegations_naming_stmt(organization_id: uuid.UUID, user_id: uuid.UUID):
    """Clear every delegation in the workspace that names ``user_id``,
    returning the delegator's account id per row cleared, so each can be
    audited."""
    table = Membership.__table__
    return (
        table.update()
        .where(table.c.organization_id == organization_id, table.c.delegate_to_id == user_id)
        .values(delegate_to_id=None, delegate_until=None)
        .returning(table.c.user_id)
    )


def queue_delegate_ended_audits(
    session, organization_id: uuid.UUID, delegate_id: uuid.UUID, delegator_ids
) -> None:
    """Audit, after the commit, each delegation cleared because its DELEGATE's
    membership ended. Who receives a person's approvals is an access-control
    fact (decisions §511), and this change is made for them, not by them: the
    row is how they, and an auditor, find out their cover ended. No actor: the
    membership's own ending is audited by the path that ended it."""
    for delegator_id in delegator_ids:

        async def _audit(delegator_id=delegator_id) -> None:
            await dispatch_auth_audit(
                organization_id=organization_id,
                actor_id=None,
                action="auth.delegation.cleared",
                entity_id=delegator_id,
                details={
                    "delegate_to_id": str(delegate_id),
                    "reason": "delegate_membership_ended",
                },
            )

        enqueue_post_commit(session, _audit, name="delegation-cleared-audit")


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


def delegation_of(member) -> tuple[uuid.UUID | None, datetime | None]:
    """``(delegate_to_id, delegate_until)`` of the membership ``member`` is
    bound to: their out-of-office in THAT workspace. ``(None, None)`` for a
    person with no membership bound: with no workspace there is no delegation
    to read, and guessing one is the cross-workspace bleed #614 forbids."""
    membership = getattr(member, "membership", None)
    if membership is None:
        return None, None
    return membership.delegate_to_id, membership.delegate_until


def delegation_in_force(member, *, now: datetime | None = None) -> bool:
    """Whether ``member`` (bound to a membership) has a delegation in that
    workspace whose window is still open."""
    now = now or datetime.now(UTC)
    delegate_to_id, until = delegation_of(member)
    return bool(delegate_to_id and until and until > now)


async def eligible_delegate_of(
    user_id: uuid.UUID, control_db: AsyncSession, organization_id: uuid.UUID
) -> User | None:
    """The delegate an assignment to ``user_id`` in workspace
    ``organization_id`` should go to right now, or ``None`` — the person is not
    an active member there, has no delegation in force THERE, or named a
    delegate who fails :func:`is_eligible_delegate` in that workspace today
    (including one who is not an active member of it). Returned bound to
    their membership there.

    Only the delegation of the membership in ``organization_id`` is read: what
    the same account set in another workspace is that workspace's business
    (decisions §727). An ENDED membership has no delegation (it is cleared
    when the membership ends), so the delegator is loaded as an active member.
    An erased person has none either, whether the erasure removed the
    membership or left it under a tombstoned account: ``privacy_erasure`` ends
    their out-of-office, and an approval still waiting on them is settled or
    handed to the workspace's owner first (decisions §754, §868). The delegator's ACCOUNT-level
    ``is_active`` is not asked: only the erasure switches it off, and it ends
    the delegation in the same transaction."""
    # The delegator's roles are never read here (only their delegation), so
    # they are not loaded: this runs once per approver on the approval path.
    delegator = await load_member(control_db, user_id, organization_id, load_roles=False)
    if delegator is None or not delegation_in_force(delegator):
        return None
    delegate_to_id, _until = delegation_of(delegator)
    delegate = await load_member(control_db, delegate_to_id, organization_id)
    if not is_eligible_delegate(delegator, delegate):
        return None
    return delegate

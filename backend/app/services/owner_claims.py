"""Ownership claims (#614 Phase 3, ``docs/decisions.md`` §703, Ownership claim).

Nothing removes a workspace's owner (``services/workspace_owner``). So that an
owner who has left never leaves the workspace needing support, any active
INDEPENDENT admin (``services/admin_independence``) who is not the owner can
CLAIM ownership:

* the claim is the claimant's own act, with the account step-up, audited
  ``workspace.owner_claim_started``; one open claim per workspace (the
  ``uq_owner_claims_open`` partial unique index, and the org row lock);
* the owner is emailed at once and then every day while it is open, and
  cancels it with one click while signed in (``workspace.owner_claim_cancelled``);
  a transfer by the owner cancels it too;
* after the waiting period with no cancel, the ``owner-claims`` sweep moves
  ownership to the claimant under the org row lock, only if the claimant is
  STILL an active independent admin and the owner has not changed
  (``workspace.owner_claimed``); otherwise the claim lapses
  (``workspace.owner_claim_lapsed``). The old owner and the managing
  partner's admins are told.

The wait is :data:`CLAIM_WAIT` (14 days), or :data:`EXPEDITED_WAIT` (24 hours)
when the workspace has no owner, or the owner is not independent themselves:
their membership is partner-path, or a partner's staff made them admin and
the workspace never confirmed them. That owner may be a firm's leaver or a
compromised staff account; the workspace's own admins should not wait two
weeks to take their workspace back, and the owner still gets the same notice
and cancel.

**Cancelling is the owner's authenticated act.** A cancel takes the owner's
account step-up (still one action: the dialog, then done). Each cancel starts
a cooldown (:data:`CANCEL_COOLDOWN`, or :data:`EXPEDITED_CANCEL_COOLDOWN`
after an expedited claim) before a new claim may start; the claimant's own
withdrawal starts the same cooldown before that claimant may claim again.
There is no cap on cancels (§709): a lone admin never displaces an owner who
answers.

**A claim can be BACKED, and a backed claim cannot be cancelled** (§709). A
timer cannot tell which of two people speaks for the business, so the
evidence comes from outside them:

* *Domain backing* (:func:`back_with_domain`): only when the owner signs in
  with an address on a company domain (``utils/public_mail_domains``). The
  claimant publishes the claim's own TXT value at
  ``_feohledger-claim.<domain>``; it is read through the DNS resolver
  adapter (``services/dns_resolver_adapters``) when the backing is added and
  again when the claim settles, and a claim whose record has gone lapses.
  The backing holds the owner's money roles at once (the §703 role hold,
  ``roles_held_by_event`` :data:`CLAIM_HOLD_EVENT`), released if the claim
  ends without moving ownership.
* *Admin backing* (:func:`cosign`): a majority of the workspace's
  independent admins other than the owner, and at least two people, the
  claimant counting as one, each co-signing with their account step-up.

Once backed, the claim completes :data:`BACKED_WAIT` after the backing (never
sooner than it would have), the owner cannot cancel it or transfer ownership
around it, and nobody else may remove the claimant or a co-signer or take
their admin role (``workspace_owner.guard_owner``). The owner keeps their
access, is emailed every day, and sees who backed it and how.

**An owner the workspace's own identity provider deactivated has left**
(§709): the SCIM deprovision is refused (nothing removes an owner) but
recorded on the membership (``idp_deactivated_at``) when the SCIM token's
minter was independent, and that owner's cancel no longer stops a claim.

**A handover the partner never completes is not a dead end.** A claim is
refused while the workspace waits for its named owner, until
:data:`STALE_HANDOVER_AFTER` has passed with no re-send since the later of
the owner invitation's expiry and the handover's own stamp
(:func:`handover_stale`). From then any active admin of the workspace who
is not the partner's own staff may claim, with the full wait when they are not
independent; a re-send or the named owner's acceptance lapses the claim.
"""

from __future__ import annotations

import logging
import secrets
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.refusals import coded_refusal
from app.config import settings
from app.models.membership import Membership
from app.models.organization import Organization
from app.models.owner_claim import (
    BACKING_ADMINS,
    BACKING_DOMAIN,
    OUTCOME_CANCELLED,
    OUTCOME_CLAIMED,
    OUTCOME_LAPSED,
    OwnerClaim,
    OwnerClaimCosignature,
)
from app.models.user import User
from app.services.member_names import member_names
from app.services.sweep_health import SWEEP_OWNER_CLAIMS, run_sweep_loop

logger = logging.getLogger(__name__)

CLAIM_WAIT = timedelta(days=14)
EXPEDITED_WAIT = timedelta(hours=24)
REMIND_EVERY = timedelta(days=1)
#: How long after the owner cancels a claim a new one may start.
CANCEL_COOLDOWN = timedelta(days=7)
EXPEDITED_CANCEL_COOLDOWN = timedelta(hours=24)
#: A backed claim completes this long after it was backed (§709).
BACKED_WAIT = timedelta(days=14)
#: An admin backing needs at least this many signers, the claimant included.
MIN_ADMIN_BACKERS = 2
#: The DNS name and value of a domain backing's TXT record.
DOMAIN_RECORD_LABEL = "_feohledger-claim"
DOMAIN_RECORD_VALUE_PREFIX = "feohledger-claim="
#: ``memberships.roles_held_by_event`` for the hold a domain backing places.
CLAIM_HOLD_EVENT = "workspace.owner_claim_backed"
#: An owner invitation expired this long, with no re-send, no longer blocks a claim.
STALE_HANDOVER_AFTER = timedelta(days=7)

#: Coded refusals (``frontend/src/lib/api/codedRefusals.ts`` maps them).
OWNER_CLAIM_OPEN = "owner_claim_open"
OWNER_CLAIM_NOT_ALLOWED = "owner_claim_not_allowed"
OWNER_CLAIM_NONE = "owner_claim_none"
OWNER_CLAIM_COOLDOWN = "owner_claim_cooldown"
OWNER_CLAIM_WITHDRAWN_COOLDOWN = "owner_claim_withdrawn_cooldown"
OWNER_CLAIM_BACKED = "owner_claim_backed"
OWNER_CLAIM_OWNER_DEPARTED = "owner_claim_owner_departed"
OWNER_CLAIM_DOMAIN_UNAVAILABLE = "owner_claim_domain_unavailable"
OWNER_CLAIM_DOMAIN_NOT_FOUND = "owner_claim_domain_not_found"
OWNER_CLAIM_DNS_UNAVAILABLE = "owner_claim_dns_unavailable"
OWNER_CLAIM_COSIGN_NOT_ALLOWED = "owner_claim_cosign_not_allowed"
OWNER_CLAIM_ALREADY_COSIGNED = "owner_claim_already_cosigned"
OWNER_CLAIM_ROLES_HELD = "owner_claim_roles_held"

OWNER_CLAIM_OPEN_MESSAGE = (
    "An ownership claim is already open for this workspace. Only one can be open at a time."
)
OWNER_CLAIM_NOT_ALLOWED_MESSAGE = (
    "Only one of the workspace's own admins can claim ownership. An admin added by a "
    "partner's staff cannot."
)
OWNER_CLAIM_NONE_MESSAGE = "There is no open ownership claim on this workspace."
OWNER_CLAIM_BACKED_MESSAGE = (
    "This ownership claim is backed, so it cannot be cancelled and ownership cannot be "
    "transferred while it runs. Ownership moves to the claimant when it completes unless "
    "they withdraw it."
)
OWNER_CLAIM_OWNER_DEPARTED_MESSAGE = (
    "Your workspace's identity provider has deactivated your account, so you can no "
    "longer cancel an ownership claim. Ownership moves to the claimant when it completes "
    "unless they withdraw it."
)
OWNER_CLAIM_DOMAIN_UNAVAILABLE_MESSAGE = (
    "This claim cannot be backed by domain proof: the owner does not sign in with an "
    "address on a company domain."
)
OWNER_CLAIM_DOMAIN_NOT_FOUND_MESSAGE = (
    "The DNS record was not found. Publish the TXT record shown, wait for it to appear, "
    "then check again."
)
OWNER_CLAIM_DNS_UNAVAILABLE_MESSAGE = (
    "DNS could not be checked just now. Try again in a few minutes."
)
OWNER_CLAIM_COSIGN_NOT_ALLOWED_MESSAGE = (
    "Only one of the workspace's own admins, other than the owner and the claimant, can "
    "co-sign an ownership claim, and only before it is backed."
)
OWNER_CLAIM_ALREADY_COSIGNED_MESSAGE = "You have already co-signed this ownership claim."
OWNER_CLAIM_ROLES_HELD_MESSAGE = (
    "These roles are on hold while an ownership claim backed by domain proof runs. They "
    "are released if the claim ends without moving ownership."
)
#: Only the claimant withdraws a claim (plain detail: the page offers the
#: action to the claimant alone).
NOT_CLAIMANT_MESSAGE = "Only the admin who made the claim can withdraw it."

#: ``owner_claims.resolution_reason`` values.
REASON_OWNER_CANCELLED = "owner_cancelled"
REASON_CLAIMANT_WITHDREW = "claimant_withdrew"
REASON_TRANSFERRED = "transferred"
REASON_OWNER_CHANGED = "owner_changed"
REASON_CLAIMANT_NOT_INDEPENDENT = "claimant_not_independent"
REASON_WAIT_ELAPSED = "wait_elapsed"
REASON_DOMAIN_PROOF_GONE = "domain_proof_gone"
REASON_DISPUTE_DECIDED = "dispute_decided"
REASON_BACKING_LOST = "backing_lost"


class OwnerClaimRefused(Exception):
    """The claim cannot be started, cancelled or withdrawn: ``status`` and
    ``detail`` are the HTTP answer (a plain message when ``code`` is None)."""

    def __init__(self, status: int, code: str | None, message: str, **params: object) -> None:
        self.status = status
        self.detail = coded_refusal(code, message, **params) if code else message
        super().__init__(message)


def _now() -> datetime:
    return datetime.now(UTC)


async def open_claim(db: AsyncSession, org_id: uuid.UUID) -> OwnerClaim | None:
    return (
        await db.execute(
            select(OwnerClaim)
            .where(OwnerClaim.organization_id == org_id, OwnerClaim.resolved_at.is_(None))
            # Re-read under a lock the caller may have just taken: a session
            # that loaded the claim earlier would otherwise see its old state.
            .execution_options(populate_existing=True)
        )
    ).scalar_one_or_none()


async def owner_is_independent(db: AsyncSession, org: Organization) -> bool:
    """Whether ``org``'s owner is the client's own (``admin_independence``):
    a confirmed owner who is not partner-path, or an owner who would count as
    an independent admin apart from owning it. An owner a partner named and
    who has not confirmed it, or a partner-path owner, is not: the claim's
    wait is short against them. A workspace with no owner has nobody to
    wait for, so it reads as not independent too (the short wait)."""
    from dataclasses import replace

    from app.services import admin_independence as ai

    if org.owner_membership_id is None:
        return False
    row = (
        await db.execute(
            select(
                Membership.id,
                Membership.user_id,
                Membership.client_confirmed_at,
                Membership.admin_grant_independent,
            ).where(Membership.id == org.owner_membership_id)
        )
    ).first()
    if row is None:
        return False
    ctx = await ai._context(db, org.id)
    if ctx.owner_root:
        return True
    return ai._independent(
        replace(ctx, owner_root=False),
        membership_id=row.id,
        user_id=row.user_id,
        confirmed=row.client_confirmed_at is not None,
        grant_independent=row.admin_grant_independent,
    )


async def handover_stale(
    db: AsyncSession, org: Organization, *, now: datetime | None = None
) -> bool:
    """Whether ``org`` waits for a named owner whose handover the partner
    let lapse: :data:`STALE_HANDOVER_AFTER` has passed since the LATER of
    the newest owner invitation's expiry (revoked ones included) and the
    handover's own stamp (``owner_handover_sent_at``: set when the owner is
    named and on every re-send). A re-send moves both, so it restarts the
    count. Revoking or erasing an invitation moves neither: the stamp stands
    when no invitation is left, so the partner cannot hold the workspace
    waiting by withdrawing what it sent (§703, round 5). With neither on
    record nothing dates the handover, so it still counts as waiting."""
    from app.models.membership_invitation import MembershipInvitation
    from app.utils.emails import normalize_email

    if not org.owner_handover_email:
        return False
    latest = (
        await db.execute(
            select(func.max(MembershipInvitation.expires_at)).where(
                MembershipInvitation.organization_id == org.id,
                MembershipInvitation.makes_owner.is_(True),
                MembershipInvitation.accepted_at.is_(None),
                func.lower(MembershipInvitation.email) == normalize_email(org.owner_handover_email),
            )
        )
    ).scalar_one_or_none()
    dates = [d for d in (latest, org.owner_handover_sent_at) if d is not None]
    return bool(dates) and max(dates) + STALE_HANDOVER_AFTER <= (now or _now())


async def claim_blocked_by_handover(db: AsyncSession, org: Organization) -> bool:
    """A claim waits while the named owner may still accept."""
    return bool(org.owner_handover_email) and not await handover_stale(db, org)


async def _claimant_eligible(db: AsyncSession, org: Organization, membership_id: uuid.UUID) -> bool:
    """An active independent admin who is not the owner. Ownership is not
    what makes the claimant independent (they are not the owner), so
    ``independent_membership_ids`` is the whole test.

    While the workspace's handover is stale (:func:`handover_stale`) any
    active admin who is not the partner's own staff is eligible too: such a
    workspace often has no independent admin at all, and its partner has
    stopped answering."""
    from app.services import admin_independence as ai

    if membership_id == org.owner_membership_id:
        return False
    if membership_id in await ai.independent_membership_ids(db, org.id):
        return True
    if not await handover_stale(db, org):
        return False
    partner_staff = await ai.partner_path_user_ids(db, org.id)
    return any(
        s.membership_id == membership_id and s.user_id not in partner_staff
        for s in await ai.admin_standings(db, org.id)
    )


async def _owner_cancels(
    db: AsyncSession, org: Organization, *, since: datetime | None = None
) -> list[OwnerClaim]:
    """The claims ``org``'s CURRENT owner cancelled, newest first."""
    stmt = (
        select(OwnerClaim)
        .where(
            OwnerClaim.organization_id == org.id,
            OwnerClaim.outcome == OUTCOME_CANCELLED,
            OwnerClaim.resolution_reason == REASON_OWNER_CANCELLED,
            OwnerClaim.owner_membership_id == org.owner_membership_id,
        )
        .order_by(OwnerClaim.resolved_at.desc())
    )
    if since is not None:
        stmt = stmt.where(OwnerClaim.resolved_at > since)
    return list((await db.execute(stmt)).scalars().all())


async def cooldown_until(db: AsyncSession, org: Organization) -> datetime | None:
    """When a new claim may start after the owner's last cancel, or None when
    nothing holds it back."""
    if org.owner_membership_id is None:
        return None
    cancels = await _owner_cancels(db, org)
    if not cancels:
        return None
    last = cancels[0]
    until = last.resolved_at + (EXPEDITED_CANCEL_COOLDOWN if last.expedited else CANCEL_COOLDOWN)
    return until if until > _now() else None


def _cooldown_refusal(until: datetime) -> OwnerClaimRefused:
    return OwnerClaimRefused(
        409,
        OWNER_CLAIM_COOLDOWN,
        "The owner cancelled an ownership claim recently. A new claim can be started "
        f"after {_when(until)}.",
        until=until.isoformat(),
    )


async def withdrawal_cooldown_until(
    db: AsyncSession, org: Organization, user_id: uuid.UUID
) -> datetime | None:
    """When ``user_id`` may claim again after withdrawing their own last
    claim on ``org``, or None when nothing holds them back. The owner's
    cancel cooldown, for the claimant's withdrawal (round 5, §703): every
    start mails the owner and the admins, so start and withdraw cannot be
    traded by the minute either."""
    last = (
        await db.execute(
            select(OwnerClaim)
            .where(
                OwnerClaim.organization_id == org.id,
                OwnerClaim.claimant_user_id == user_id,
                OwnerClaim.outcome == OUTCOME_CANCELLED,
                OwnerClaim.resolution_reason == REASON_CLAIMANT_WITHDREW,
            )
            .order_by(OwnerClaim.resolved_at.desc())
            .limit(1)
        )
    ).scalar_one_or_none()
    if last is None:
        return None
    until = last.resolved_at + (EXPEDITED_CANCEL_COOLDOWN if last.expedited else CANCEL_COOLDOWN)
    return until if until > _now() else None


def _withdrawn_cooldown_refusal(until: datetime) -> OwnerClaimRefused:
    return OwnerClaimRefused(
        409,
        OWNER_CLAIM_WITHDRAWN_COOLDOWN,
        f"You withdrew an ownership claim recently. You can start a new one after {_when(until)}.",
        until=until.isoformat(),
    )


async def claim_cooldown_refusal(
    db: AsyncSession, org: Organization, user_id: uuid.UUID
) -> OwnerClaimRefused | None:
    """The cooldown that holds a new claim by ``user_id`` back, if any: the
    owner's last cancel, then the claimant's own last withdrawal."""
    until = await cooldown_until(db, org)
    if until is not None:
        return _cooldown_refusal(until)
    until = await withdrawal_cooldown_until(db, org, user_id)
    if until is not None:
        return _withdrawn_cooldown_refusal(until)
    return None


async def standing_refusal(
    db: AsyncSession, org: Organization, *, membership_id: uuid.UUID
) -> OwnerClaimRefused | None:
    """Why the member acting through ``membership_id`` may not claim ``org``
    at all, or None: they own it, a named owner may still accept, they are
    not an eligible admin, or a claim is open already. The one rule the
    claim route, :func:`start_claim` and ``GET /api/auth/me``'s
    ``can_claim_owner`` read (decisions §898)."""
    from app.services import workspace_owner as owner_svc

    if org.owner_membership_id == membership_id:
        return OwnerClaimRefused(
            409, owner_svc.WORKSPACE_OWNER_ALREADY, owner_svc.OWNER_ALREADY_MESSAGE
        )
    if await claim_blocked_by_handover(db, org):
        return OwnerClaimRefused(
            409, owner_svc.WORKSPACE_OWNER_HANDOVER_PENDING, owner_svc.HANDOVER_PENDING_MESSAGE
        )
    if not await _claimant_eligible(db, org, membership_id):
        return OwnerClaimRefused(403, OWNER_CLAIM_NOT_ALLOWED, OWNER_CLAIM_NOT_ALLOWED_MESSAGE)
    if await open_claim(db, org.id) is not None:
        return OwnerClaimRefused(409, OWNER_CLAIM_OPEN, OWNER_CLAIM_OPEN_MESSAGE)
    return None


async def start_refusal(
    db: AsyncSession, org: Organization, *, user_id: uuid.UUID, membership_id: uuid.UUID
) -> OwnerClaimRefused | None:
    """Why a claim by ``user_id`` cannot start now, or None:
    :func:`standing_refusal`, then a cooldown, which ends on a date the
    refusal names."""
    refusal = await standing_refusal(db, org, membership_id=membership_id)
    if refusal is not None:
        return refusal
    return await claim_cooldown_refusal(db, org, user_id)


async def can_claim(db: AsyncSession, org: Organization, *, membership_id: uuid.UUID) -> bool:
    """Whether the page offers "Claim ownership" to this member: no
    :func:`standing_refusal`. A cooldown does not hide the offer: its
    refusal says when the claim may start."""
    return await standing_refusal(db, org, membership_id=membership_id) is None


@dataclass
class StartedClaim:
    claim_id: uuid.UUID
    completes_at: datetime
    expedited: bool


async def start_claim(
    db: AsyncSession, org: Organization, *, user_id: uuid.UUID, membership_id: uuid.UUID, proofs
) -> StartedClaim:
    """Open a claim by the member acting through ``membership_id``. The
    caller has verified the account step-up; this takes the org row lock,
    re-checks everything under it, writes the claim and its audit row, and
    commits. Raises :class:`OwnerClaimRefused`, or lets an audit failure
    propagate (nothing committed)."""
    from sqlalchemy.exc import IntegrityError

    from app.services import workspace_owner as owner_svc
    from app.services.admin_independence import independent_membership_ids
    from app.services.audit_dispatch import record_auth_audit_or_raise
    from app.tenant import lock_organization

    org = await lock_organization(db, org)
    refusal = await start_refusal(db, org, user_id=user_id, membership_id=membership_id)
    if refusal is not None:
        raise refusal
    # The short wait is for the workspace's own admins against an owner who
    # is not: a claimant who is not independent (a stale handover) waits the
    # full period.
    claimant_independent = membership_id in await independent_membership_ids(db, org.id)
    expedited = claimant_independent and not await owner_is_independent(db, org)
    now = _now()
    claim = OwnerClaim(
        organization_id=org.id,
        claimant_membership_id=membership_id,
        claimant_user_id=user_id,
        owner_membership_id=org.owner_membership_id,
        expedited=expedited,
        started_at=now,
        completes_at=now + (EXPEDITED_WAIT if expedited else CLAIM_WAIT),
        domain_token=secrets.token_urlsafe(24),
    )
    db.add(claim)
    try:
        await db.flush()
    except IntegrityError:
        # The unique index: another claim committed first.
        await db.rollback()
        raise OwnerClaimRefused(409, OWNER_CLAIM_OPEN, OWNER_CLAIM_OPEN_MESSAGE) from None
    owner_user = await owner_svc.owner_user_id(db, org.id)
    await record_auth_audit_or_raise(
        organization_id=org.id,
        actor_id=user_id,
        action="workspace.owner_claim_started",
        entity_type="organization",
        entity_id=org.id,
        details={
            "claim_id": str(claim.id),
            "owner_user_id": str(owner_user) if owner_user else None,
            "completes_at": claim.completes_at.isoformat(),
            "expedited": expedited,
            "claimant_independent": claimant_independent,
            "handover_stale": bool(org.owner_handover_email),
            "step_up": list(proofs),
        },
    )
    started = StartedClaim(claim.id, claim.completes_at, expedited)
    await db.commit()
    return started


async def _resolve(
    db: AsyncSession,
    claim: OwnerClaim,
    *,
    outcome: str,
    reason: str,
    actor_id: uuid.UUID | None,
    action: str,
    details: dict | None = None,
    keep_hold: bool = False,
) -> None:
    """Close ``claim`` and write its audit row (before the caller commits).
    A claim that ends without moving ownership releases the hold its domain
    backing placed on the owner's money roles (:func:`_release_claim_hold`);
    one that completes leaves it, for the new owner to confirm or not."""
    from app.services.audit_dispatch import record_auth_audit_or_raise

    claim.resolved_at = _now()
    claim.outcome = outcome
    claim.resolution_reason = reason
    claim.resolved_by_id = actor_id
    released = False
    if outcome != OUTCOME_CLAIMED and not keep_hold:
        released = await _release_claim_hold(db, claim)
    if released:
        details = {**(details or {}), "owner_roles_released": True}
    await db.flush()
    await record_auth_audit_or_raise(
        organization_id=claim.organization_id,
        actor_id=actor_id,
        action=action,
        entity_type="organization",
        entity_id=claim.organization_id,
        details={
            "claim_id": str(claim.id),
            "claimant_user_id": str(claim.claimant_user_id),
            "reason": reason,
            **(details or {}),
        },
    )


async def cancel_open_claim(
    db: AsyncSession,
    org_id: uuid.UUID,
    *,
    actor_id: uuid.UUID,
    reason: str,
    details: dict | None = None,
    keep_hold_for: uuid.UUID | None = None,
) -> bool:
    """Cancel the open claim on ``org_id``, if any, audited
    ``workspace.owner_claim_cancelled``. The caller holds the org row lock
    and commits (the owner's cancel, a transfer, a dispute decided).
    ``keep_hold_for``: ownership is moving to this user; when they are the
    claimant, the claim's hold on the old owner's roles stays, as on a
    completion (a dispute granted to the claimant, §709)."""
    claim = await open_claim(db, org_id)
    if claim is None:
        return False
    await _resolve(
        db,
        claim,
        outcome=OUTCOME_CANCELLED,
        reason=reason,
        actor_id=actor_id,
        action="workspace.owner_claim_cancelled",
        details=details,
        keep_hold=keep_hold_for is not None and keep_hold_for == claim.claimant_user_id,
    )
    return True


async def cancel_claim(
    db: AsyncSession,
    org: Organization,
    *,
    user_id: uuid.UUID,
    membership_id: uuid.UUID,
    proofs=(),
) -> None:
    """The owner cancels the open claim. The caller has verified the owner's
    account step-up (``proofs``). Refused for a backed claim
    (:data:`OWNER_CLAIM_BACKED`) and for an owner the workspace's identity
    provider deactivated (:data:`OWNER_CLAIM_OWNER_DEPARTED`). Commits."""
    from app.services import workspace_owner as owner_svc
    from app.tenant import lock_organization

    org = await lock_organization(db, org)
    if org.owner_membership_id != membership_id:
        raise OwnerClaimRefused(403, owner_svc.WORKSPACE_OWNER_ONLY, owner_svc.OWNER_ONLY_MESSAGE)
    claim = await open_claim(db, org.id)
    if claim is None:
        raise OwnerClaimRefused(404, OWNER_CLAIM_NONE, OWNER_CLAIM_NONE_MESSAGE)
    refusal = await cancel_refusal(db, org, claim)
    if refusal is not None:
        raise refusal
    await cancel_open_claim(
        db,
        org.id,
        actor_id=user_id,
        reason=REASON_OWNER_CANCELLED,
        details={"step_up": list(proofs)},
    )
    await db.commit()


async def owner_departed(db: AsyncSession, org: Organization) -> bool:
    """Whether ``org``'s owner was deactivated by the workspace's own identity
    provider (``memberships.idp_deactivated_at``, §709)."""
    if org.owner_membership_id is None:
        return False
    at = (
        await db.execute(
            select(Membership.idp_deactivated_at).where(Membership.id == org.owner_membership_id)
        )
    ).scalar_one_or_none()
    return at is not None


async def note_owner_idp_departed(db: AsyncSession, org_id: uuid.UUID, user_id: uuid.UUID) -> bool:
    """The workspace's own identity provider deactivated ``user_id``, who
    owns it (the SCIM deprovision itself is refused): record it on the
    owner's membership, audited ``workspace.owner_idp_departed``, so their
    cancel no longer stops a claim (§709). In its own transaction; commits.
    Whether it was newly recorded (False also when it could not be)."""
    from app.services.audit_dispatch import record_auth_audit_or_raise

    org = await db.get(Organization, org_id)
    if org is None or org.owner_membership_id is None:
        return False
    membership = (
        await db.execute(
            select(Membership)
            .where(Membership.id == org.owner_membership_id, Membership.user_id == user_id)
            .with_for_update()
        )
    ).scalar_one_or_none()
    if membership is None or membership.idp_deactivated_at is not None:
        await db.rollback()
        return False
    membership.idp_deactivated_at = _now()
    try:
        await db.flush()
        await record_auth_audit_or_raise(
            organization_id=org_id,
            actor_id=None,
            action="workspace.owner_idp_departed",
            entity_type="organization",
            entity_id=org_id,
            details={"user_id": str(user_id), "via": "scim"},
        )
    except Exception:  # noqa: BLE001 — the refusal stands; the next deprovision retries
        await db.rollback()
        logger.warning("Owner IdP departure not recorded: org_id=%s", org_id)
        return False
    await db.commit()
    return True


async def cancel_refusal(
    db: AsyncSession, org: Organization, claim: OwnerClaim
) -> OwnerClaimRefused | None:
    """Why the owner may not cancel ``claim``, or None: a backed claim, or an
    owner the workspace's identity provider deactivated (§709)."""
    if claim.backing is not None:
        return OwnerClaimRefused(409, OWNER_CLAIM_BACKED, OWNER_CLAIM_BACKED_MESSAGE)
    if await owner_departed(db, org):
        return OwnerClaimRefused(
            409, OWNER_CLAIM_OWNER_DEPARTED, OWNER_CLAIM_OWNER_DEPARTED_MESSAGE
        )
    return None


async def withdraw_claim(db: AsyncSession, org: Organization, *, user_id: uuid.UUID) -> None:
    """The claimant withdraws their own open claim, audited
    ``workspace.owner_claim_withdrawn``. No step-up: like the owner's cancel,
    it only keeps things as they are. Under the org row lock, so a withdrawal
    and a completion racing take the same lock and exactly one wins. It
    starts the claimant's own cooldown (:func:`withdrawal_cooldown_until`)
    before they may claim again. Commits."""
    from app.tenant import lock_organization

    org = await lock_organization(db, org)
    claim = await open_claim(db, org.id)
    if claim is None:
        raise OwnerClaimRefused(404, OWNER_CLAIM_NONE, OWNER_CLAIM_NONE_MESSAGE)
    if claim.claimant_user_id != user_id:
        raise OwnerClaimRefused(403, None, NOT_CLAIMANT_MESSAGE)
    await _resolve(
        db,
        claim,
        outcome=OUTCOME_CANCELLED,
        reason=REASON_CLAIMANT_WITHDREW,
        actor_id=user_id,
        action="workspace.owner_claim_withdrawn",
    )
    await db.commit()


# --- backing (§709) -------------------------------------------------------------


async def _owner_account(db: AsyncSession, org: Organization) -> User | None:
    if org.owner_membership_id is None:
        return None
    return (
        await db.execute(
            select(User)
            .join(Membership, Membership.user_id == User.id)
            .where(Membership.id == org.owner_membership_id)
        )
    ).scalar_one_or_none()


async def owner_company_domain(db: AsyncSession, org: Organization) -> str | None:
    """The domain a domain backing proves: the owner's sign-in address's,
    when it is a company domain (not a public mail provider), else None."""
    from app.utils.public_mail_domains import email_domain, is_public_mail_domain

    owner = await _owner_account(db, org)
    domain = email_domain(owner.email if owner is not None else None)
    if domain is None or is_public_mail_domain(domain):
        return None
    return domain


def domain_record_name(domain: str) -> str:
    return f"{DOMAIN_RECORD_LABEL}.{domain}"


def domain_record_value(claim: OwnerClaim) -> str:
    return f"{DOMAIN_RECORD_VALUE_PREFIX}{claim.domain_token}"


async def domain_proof_present(domain: str, token: str) -> bool:
    """Whether the claim's TXT value is published at ``domain``. Raises
    :class:`~app.services.dns_resolver_adapters.DnsLookupError` when DNS
    cannot answer (the adapter never blocks the event loop)."""
    from app.services.dns_resolver_adapters import get_dns_resolver

    expected = f"{DOMAIN_RECORD_VALUE_PREFIX}{token}"
    records = await get_dns_resolver().txt(domain_record_name(domain))
    return any(r.strip() == expected for r in records)


async def _hold_owner_roles(db: AsyncSession, org: Organization) -> list[str]:
    """Hold the owner's money roles (§703's role hold) for a domain backing.
    Returns the roles held; nothing when the owner holds none or is already
    held (that hold is someone else's and stays theirs)."""
    from sqlalchemy.orm import selectinload

    from app.api.permissions import money_role

    if org.owner_membership_id is None:
        return []
    membership = (
        await db.execute(
            select(Membership)
            .where(Membership.id == org.owner_membership_id)
            .options(selectinload(Membership.roles))
            .with_for_update(of=Membership)
        )
    ).scalar_one_or_none()
    if membership is None or membership.roles_held_at is not None:
        return []
    held = sorted(r.name for r in membership.roles if money_role(r))
    if not held:
        return []
    membership.roles_held_at = _now()
    membership.roles_held_by_event = CLAIM_HOLD_EVENT
    membership.roles_released_by_id = None
    membership.roles_released_at = None
    return held


async def _release_claim_hold(db: AsyncSession, claim: OwnerClaim) -> bool:
    """Release the hold ``claim``'s domain backing placed, if it is still
    that hold. Whether anything was released."""
    if not claim.owner_roles_held or claim.owner_membership_id is None:
        return False
    membership = await db.get(Membership, claim.owner_membership_id)
    if membership is None or membership.roles_held_by_event != CLAIM_HOLD_EVENT:
        return False
    from app.services.partner_staff import release_held_roles

    return release_held_roles(membership, released_by_id=None)


async def claim_holds_roles_of(db: AsyncSession, membership: Membership) -> bool:
    """Whether ``membership``'s held roles are held by a backed claim that is
    still open: nobody releases them until it ends (§709)."""
    if membership.roles_held_by_event != CLAIM_HOLD_EVENT:
        return False
    claim = await open_claim(db, membership.organization_id)
    return (
        claim is not None and claim.owner_roles_held and claim.owner_membership_id == membership.id
    )


def _backed(claim: OwnerClaim, backing: str, now: datetime) -> None:
    claim.backing = backing
    claim.backed_at = now
    claim.completes_at = max(claim.completes_at, now + BACKED_WAIT)


async def back_with_domain(
    db: AsyncSession,
    org: Organization,
    *,
    user_id: uuid.UUID,
    proofs,
) -> OwnerClaim:
    """The claimant backs their open claim with proof of the owner's company
    domain. The caller has verified the claimant's account step-up. Reads
    the TXT record BEFORE taking the org row lock (no lock is held across a
    network call), then re-checks everything under it, holds the owner's
    money roles, writes the audit row and commits."""
    from app.services.audit_dispatch import record_auth_audit_or_raise
    from app.services.dns_resolver_adapters import DnsLookupError
    from app.tenant import lock_organization

    claim = await open_claim(db, org.id)
    require_backable_by(claim, user_id)
    domain = await owner_company_domain(db, org)
    if domain is None or not claim.domain_token:
        raise OwnerClaimRefused(
            409, OWNER_CLAIM_DOMAIN_UNAVAILABLE, OWNER_CLAIM_DOMAIN_UNAVAILABLE_MESSAGE
        )
    token, claim_id = claim.domain_token, claim.id
    try:
        present = await domain_proof_present(domain, token)
    except DnsLookupError:
        raise OwnerClaimRefused(
            503, OWNER_CLAIM_DNS_UNAVAILABLE, OWNER_CLAIM_DNS_UNAVAILABLE_MESSAGE
        ) from None
    if not present:
        raise OwnerClaimRefused(
            409,
            OWNER_CLAIM_DOMAIN_NOT_FOUND,
            OWNER_CLAIM_DOMAIN_NOT_FOUND_MESSAGE,
            name=domain_record_name(domain),
        )
    org = await lock_organization(db, org)
    claim = await open_claim(db, org.id)
    require_backable_by(claim, user_id)
    if claim.id != claim_id or await owner_company_domain(db, org) != domain:
        # The claim or the owner changed while DNS answered.
        raise OwnerClaimRefused(404, OWNER_CLAIM_NONE, OWNER_CLAIM_NONE_MESSAGE)
    await _require_claim_current(db, org, claim)
    now = _now()
    _backed(claim, BACKING_DOMAIN, now)
    claim.backing_domain = domain
    held = await _hold_owner_roles(db, org)
    claim.owner_roles_held = bool(held)
    await db.flush()
    await record_auth_audit_or_raise(
        organization_id=org.id,
        actor_id=user_id,
        action="workspace.owner_claim_backed",
        entity_type="organization",
        entity_id=org.id,
        details={
            "claim_id": str(claim.id),
            "backing": BACKING_DOMAIN,
            "domain": domain,
            "completes_at": claim.completes_at.isoformat(),
            "owner_roles_held": held,
            "step_up": list(proofs),
        },
    )
    await db.commit()
    return claim


def require_backable_by(claim: OwnerClaim | None, user_id: uuid.UUID) -> None:
    if claim is None:
        raise OwnerClaimRefused(404, OWNER_CLAIM_NONE, OWNER_CLAIM_NONE_MESSAGE)
    if claim.claimant_user_id != user_id:
        raise OwnerClaimRefused(403, None, NOT_CLAIMANT_MESSAGE)
    if claim.backing is not None:
        raise OwnerClaimRefused(409, OWNER_CLAIM_BACKED, OWNER_CLAIM_BACKED_MESSAGE)


async def _require_claim_current(db: AsyncSession, org: Organization, claim: OwnerClaim) -> None:
    """Under the org row lock, before a claim is backed: it is still over
    the owner it was started against, and its claimant is still eligible.
    Otherwise the sweep lapses it, and backing it now would hold a new
    owner's roles or make a dead claim uncancellable (§709)."""
    if org.owner_membership_id != claim.owner_membership_id:
        raise OwnerClaimRefused(404, OWNER_CLAIM_NONE, OWNER_CLAIM_NONE_MESSAGE)
    if not await _claimant_eligible(db, org, claim.claimant_membership_id):
        raise OwnerClaimRefused(403, OWNER_CLAIM_NOT_ALLOWED, OWNER_CLAIM_NOT_ALLOWED_MESSAGE)


@dataclass
class CosignTally:
    """Where an admin backing stands: ``signed`` of the ``eligible``
    independent admins other than the owner have signed (the claimant
    counting as one); ``needed`` is how many make it backed."""

    signed: int
    eligible: int
    needed: int


async def _independent_others(db: AsyncSession, org: Organization) -> set[uuid.UUID]:
    from app.services.admin_independence import independent_membership_ids

    ids = await independent_membership_ids(db, org.id)
    ids.discard(org.owner_membership_id)
    return ids


async def _cosigner_membership_ids(db: AsyncSession, claim_id: uuid.UUID) -> set[uuid.UUID]:
    return set(
        (
            await db.execute(
                select(OwnerClaimCosignature.membership_id).where(
                    OwnerClaimCosignature.claim_id == claim_id
                )
            )
        )
        .scalars()
        .all()
    )


async def cosign_tally(db: AsyncSession, org: Organization, claim: OwnerClaim) -> CosignTally:
    """Count an admin backing against the independent admins in force now:
    a majority of them, and at least :data:`MIN_ADMIN_BACKERS` people."""
    eligible = await _independent_others(db, org)
    signers = ({claim.claimant_membership_id} | await _cosigner_membership_ids(db, claim.id)) & (
        eligible
    )
    needed = max(MIN_ADMIN_BACKERS, len(eligible) // 2 + 1)
    return CosignTally(signed=len(signers), eligible=len(eligible), needed=needed)


async def may_cosign(
    db: AsyncSession, org: Organization, claim: OwnerClaim, membership_id: uuid.UUID
) -> bool:
    """An independent admin other than the owner and the claimant who has
    not signed yet, on a claim not yet backed."""
    return (
        claim.backing is None
        and membership_id not in (org.owner_membership_id, claim.claimant_membership_id)
        and membership_id in await _independent_others(db, org)
        and membership_id not in await _cosigner_membership_ids(db, claim.id)
    )


async def cosign(
    db: AsyncSession,
    org: Organization,
    *,
    user_id: uuid.UUID,
    membership_id: uuid.UUID,
    proofs,
) -> OwnerClaim:
    """An independent admin co-signs the open claim (the caller verified
    their account step-up). Under the org row lock; when the signatures
    reach a majority of the independent admins other than the owner, and at
    least two people, the claim is backed. Audited, commits."""
    from app.services.audit_dispatch import record_auth_audit_or_raise
    from app.tenant import lock_organization

    org = await lock_organization(db, org)
    claim = await open_claim(db, org.id)
    if claim is None:
        raise OwnerClaimRefused(404, OWNER_CLAIM_NONE, OWNER_CLAIM_NONE_MESSAGE)
    if membership_id in await _cosigner_membership_ids(db, claim.id):
        raise OwnerClaimRefused(
            409, OWNER_CLAIM_ALREADY_COSIGNED, OWNER_CLAIM_ALREADY_COSIGNED_MESSAGE
        )
    await _require_claim_current(db, org, claim)
    if not await may_cosign(db, org, claim, membership_id):
        raise OwnerClaimRefused(
            403, OWNER_CLAIM_COSIGN_NOT_ALLOWED, OWNER_CLAIM_COSIGN_NOT_ALLOWED_MESSAGE
        )
    db.add(
        OwnerClaimCosignature(
            claim_id=claim.id,
            organization_id=org.id,
            user_id=user_id,
            membership_id=membership_id,
        )
    )
    await db.flush()
    tally = await cosign_tally(db, org, claim)
    backed = tally.signed >= tally.needed
    await record_auth_audit_or_raise(
        organization_id=org.id,
        actor_id=user_id,
        action="workspace.owner_claim_cosigned",
        entity_type="organization",
        entity_id=org.id,
        details={
            "claim_id": str(claim.id),
            "claimant_user_id": str(claim.claimant_user_id),
            "signed": tally.signed,
            "needed": tally.needed,
            "eligible": tally.eligible,
            "step_up": list(proofs),
        },
    )
    if backed:
        _backed(claim, BACKING_ADMINS, _now())
        await db.flush()
        signers = sorted(
            str(u)
            for u in (
                await db.execute(
                    select(OwnerClaimCosignature.user_id).where(
                        OwnerClaimCosignature.claim_id == claim.id
                    )
                )
            )
            .scalars()
            .all()
        )
        await record_auth_audit_or_raise(
            organization_id=org.id,
            actor_id=user_id,
            action="workspace.owner_claim_backed",
            entity_type="organization",
            entity_id=org.id,
            details={
                "claim_id": str(claim.id),
                "backing": BACKING_ADMINS,
                "cosigner_user_ids": signers,
                "signed": tally.signed,
                "eligible": tally.eligible,
                "completes_at": claim.completes_at.isoformat(),
            },
        )
    await db.commit()
    return claim


async def backed_claim_party_ids(db: AsyncSession, org_id: uuid.UUID) -> set[uuid.UUID]:
    """The claimant and co-signers of ``org_id``'s open BACKED claim (empty
    when none): nobody else removes them or takes their admin role while it
    runs (§709, ``workspace_owner.guard_owner``)."""
    claim = await open_claim(db, org_id)
    if claim is None or claim.backing is None:
        return set()
    cosigners = (
        (
            await db.execute(
                select(OwnerClaimCosignature.user_id).where(
                    OwnerClaimCosignature.claim_id == claim.id
                )
            )
        )
        .scalars()
        .all()
    )
    return {claim.claimant_user_id, *cosigners}


@dataclass
class Backer:
    user_id: uuid.UUID
    name: str


@dataclass
class ClaimView:
    claim_id: uuid.UUID
    claimant_user_id: uuid.UUID
    claimant_name: str
    claimant_email: str
    started_at: datetime
    completes_at: datetime
    expedited: bool
    #: ``domain`` | ``admins`` | None (§709).
    backing: str | None = None
    backed_at: datetime | None = None
    backing_domain: str | None = None
    #: The co-signers, in signing order (the claimant is not listed).
    cosigners: list[Backer] | None = None
    #: The owner's company domain a domain backing could prove, or None.
    owner_domain: str | None = None
    domain_record_name: str | None = None
    domain_record_value: str | None = None
    tally: CosignTally | None = None
    #: The owner was deactivated by the workspace's identity provider.
    owner_departed: bool = False
    owner_roles_held: bool = False


async def claim_view(db: AsyncSession, org_id: uuid.UUID) -> ClaimView | None:
    """The open claim on ``org_id`` with the claimant's name and how it is
    backed, for the roster and the owner's banner. The caller decides what
    of it each reader sees (the TXT value is the claimant's)."""
    claim = await open_claim(db, org_id)
    if claim is None:
        return None
    org = await db.get(Organization, org_id)
    cosigner_ids = (
        (
            await db.execute(
                select(OwnerClaimCosignature.user_id)
                .where(OwnerClaimCosignature.claim_id == claim.id)
                .order_by(OwnerClaimCosignature.signed_at)
            )
        )
        .scalars()
        .all()
    )
    # Names of this workspace's members only (`services/member_names`,
    # decisions §734). A party to an open claim is a member (nobody else
    # removes one while a backed claim runs, §709); one whose membership is
    # gone since is shown without the account's name, and such a co-signer is
    # not listed. (A deactivated co-signer keeps a membership and is listed;
    # the tally, which counts active independent admins, is the authority.)
    names = await member_names(db, org_id, [claim.claimant_user_id, *cosigner_ids])
    claimant = names.get(claim.claimant_user_id)
    cosigners = [
        Backer(user_id=uid, name=names[uid].full_name) for uid in cosigner_ids if uid in names
    ]
    owner_domain = await owner_company_domain(db, org) if org is not None else None
    return ClaimView(
        claim_id=claim.id,
        claimant_user_id=claim.claimant_user_id,
        claimant_name=claimant.full_name if claimant is not None else "",
        claimant_email=claimant.email if claimant is not None else "",
        started_at=claim.started_at,
        completes_at=claim.completes_at,
        expedited=claim.expedited,
        backing=claim.backing,
        backed_at=claim.backed_at,
        backing_domain=claim.backing_domain,
        cosigners=cosigners,
        owner_domain=owner_domain,
        domain_record_name=domain_record_name(owner_domain) if owner_domain else None,
        domain_record_value=domain_record_value(claim)
        if owner_domain and claim.domain_token
        else None,
        tally=await cosign_tally(db, org, claim) if org is not None else None,
        owner_departed=await owner_departed(db, org) if org is not None else False,
        owner_roles_held=claim.owner_roles_held,
    )


# --- emails ------------------------------------------------------------------


def _when(at: datetime) -> str:
    return at.astimezone(UTC).strftime("%Y-%m-%d %H:%M UTC")


def claim_notice_email(
    *,
    to: str,
    full_name: str,
    org_name: str,
    claimant_name: str,
    claimant_email: str,
    completes_at: datetime,
    link: str,
    backing: str | None = None,
    backing_domain: str | None = None,
    backers: tuple[str, ...] = (),
    owner_roles_held: bool = False,
    owner_departed: bool = False,
):
    """The owner's notice, at once and every day while the claim is open.
    A backed claim (§709) says who backed it and how, and that it cannot be
    cancelled; so does an owner the workspace's identity provider
    deactivated."""
    from app.services.email_adapters.base import EmailMessage
    from app.services.email_text import address_for_email, name_for_email

    full_name = name_for_email(full_name, fallback="there")
    org_name = name_for_email(org_name, fallback="your workspace")
    claimant_name = name_for_email(claimant_name, fallback="An admin")
    claimant_email = address_for_email(claimant_email)

    if backing is not None or owner_departed:
        if backing == BACKING_DOMAIN:
            why = (
                f"{claimant_name} has backed the claim by publishing a DNS record on "
                f"{name_for_email(backing_domain or '', fallback='your email domain')}, "
                "your email domain, so it cannot be cancelled."
            )
            if owner_roles_held:
                why += (
                    " Your approval and payment roles are on hold while it runs; you can "
                    "still sign in."
                )
        elif backing == BACKING_ADMINS:
            names = ", ".join(name_for_email(n, fallback="an admin") for n in backers)
            why = (
                f"The claim is backed by a majority of the workspace's own admins "
                f"({claimant_name}{', ' + names if names else ''}), so it cannot be cancelled."
            )
        else:
            why = (
                "Your workspace's identity provider has deactivated your account, so the "
                "claim can no longer be cancelled."
            )
        open_line = (
            why + "\n\nIf you believe this is wrong, contact the admins who backed it, or "
            "check the workspace's audit log" + (f":\n\n  {link}\n\n" if link else ".\n\n")
        )
    else:
        open_line = (
            f"To keep ownership, sign in to {org_name} and choose Cancel claim on the notice "
            f"at the top of the page:\n\n  {link}\n\n"
            if link
            else f"To keep ownership, sign in to {org_name} and choose Cancel claim on the "
            "notice at the top of the page.\n\n"
        )
    cancellable = backing is None and not owner_departed
    return EmailMessage(
        to=to,
        subject=f"An admin has claimed ownership of {org_name}",
        body_text=(
            f"Hi {full_name},\n\n"
            f"{claimant_name} ({claimant_email}), an admin of {org_name}, has claimed "
            "ownership of the workspace, which you own. "
            + (
                "If nobody cancels the claim, ownership moves to them on "
                f"{_when(completes_at)}.\n\n"
                if cancellable
                else f"Ownership moves to them on {_when(completes_at)} unless they "
                "withdraw it.\n\n"
            )
            + open_line
            + "If you have left and expect this, you need do nothing. You will get this "
            "reminder every day while the claim is open.\n"
        ),
        links=(link,) if link else (),
        preheader="Cancel the claim to keep ownership." if cancellable else "A backed claim runs.",
    )


def claim_started_admin_email(
    *,
    to: str,
    full_name: str,
    org_name: str,
    claimant_name: str,
    claimant_email: str,
    owner_name: str,
    completes_at: datetime,
):
    """To the workspace's other independent admins when a claim starts: they
    share the right to claim and should know one is running."""
    from app.services.email_adapters.base import EmailMessage
    from app.services.email_text import address_for_email, name_for_email

    full_name = name_for_email(full_name, fallback="there")
    org_name = name_for_email(org_name, fallback="your workspace")
    claimant_name = name_for_email(claimant_name, fallback="An admin")
    claimant_email = address_for_email(claimant_email)
    owner_name = name_for_email(owner_name, fallback="its owner")
    return EmailMessage(
        to=to,
        subject=f"An admin has claimed ownership of {org_name}",
        body_text=(
            f"Hi {full_name},\n\n"
            f"{claimant_name} ({claimant_email}), an admin of {org_name}, has claimed "
            f"ownership of the workspace from {owner_name}. If {owner_name} does not "
            f"cancel the claim, ownership moves to {claimant_name} on "
            f"{_when(completes_at)}. Roles do not change.\n\n"
            "You are told because you are one of the workspace's own admins. If you did "
            f"not expect this, contact {owner_name}, who can cancel it, or check the "
            "workspace's audit log. If you agree that the claim speaks for the business, "
            "you can co-sign it on the Users page: once a majority of the workspace's own "
            "admins have, it can no longer be cancelled.\n"
        ),
    )


def claim_started_partner_email(
    *,
    to: str,
    full_name: str,
    org_name: str,
    claimant_name: str,
    claimant_email: str,
    completes_at: datetime,
):
    """To the managing partner's admins when an admin claims a workspace
    whose owner invitation the partner let lapse."""
    from app.services.email_adapters.base import EmailMessage
    from app.services.email_text import address_for_email, name_for_email

    full_name = name_for_email(full_name, fallback="there")
    org_name = name_for_email(org_name, fallback="a client workspace")
    claimant_name = name_for_email(claimant_name, fallback="An admin")
    claimant_email = address_for_email(claimant_email)
    return EmailMessage(
        to=to,
        subject=f"An admin has claimed ownership of {org_name}",
        body_text=(
            f"Hi {full_name},\n\n"
            f"{org_name}, a workspace your firm manages, is still waiting for the owner "
            "your firm named, and that invitation expired more than a week ago. "
            f"{claimant_name} ({claimant_email}), an admin there, has claimed ownership. "
            f"Unless something changes, ownership moves to them on {_when(completes_at)}.\n\n"
            "If the named owner should still take over, send their invitation again from "
            "Client workspaces: the claim then ends.\n"
        ),
    )


def claim_completed_email(
    *, to: str, full_name: str, org_name: str, claimant_name: str, for_partner: bool
):
    from app.services.email_adapters.base import EmailMessage
    from app.services.email_text import name_for_email

    full_name = name_for_email(full_name, fallback="there")
    org_name = name_for_email(org_name, fallback="the workspace")
    claimant_name = name_for_email(claimant_name, fallback="An admin")

    where = f"{org_name}, a workspace your firm manages," if for_partner else org_name
    return EmailMessage(
        to=to,
        subject=f"{claimant_name} now owns {org_name}",
        body_text=(
            f"Hi {full_name},\n\n"
            f"{claimant_name}, an admin of {where}, claimed ownership of it and nobody "
            "cancelled the claim, so they now own it. Roles did not change.\n\n"
            "If you did not expect this, check the workspace's audit log.\n"
        ),
    )


async def _send(message, log_ref: str) -> bool:
    from app.services.email_adapters import get_email_adapter

    try:
        await get_email_adapter().send(message)
        return True
    except Exception as exc:  # noqa: BLE001 — retried on the next tick
        logger.error("Owner-claim email failed (%s): %s", log_ref, type(exc).__name__)
        return False


async def notify_owner(
    claim_id: uuid.UUID, *, now: datetime | None = None, force: bool = False
) -> bool:
    """Email the owner about the open claim ``claim_id`` if no reminder went
    in the last day (``force``: whatever was sent, as when the claim is
    backed and the owner must hear it can no longer be cancelled). Marks the
    reminder under the org row lock first (so two workers send one), and puts
    the mark back if the send fails, so the next tick tries again. Whether a
    mail went."""
    from app.database import control_session_factory
    from app.services.workspace_owner import active_owner_account
    from app.tenant import lock_organization
    from app.utils.tenant_urls import tenant_base_url

    now = now or _now()
    async with control_session_factory() as db:
        claim = await db.get(OwnerClaim, claim_id)
        if claim is None or claim.resolved_at is not None:
            return False
        org = await db.get(Organization, claim.organization_id)
        if org is None:
            return False
        org = await lock_organization(db, org)
        claim = await db.get(OwnerClaim, claim_id, populate_existing=True)
        if claim.resolved_at is not None:
            await db.rollback()
            return False
        if (
            not force
            and claim.last_notified_at is not None
            and claim.last_notified_at > now - REMIND_EVERY
        ):
            await db.rollback()
            return False
        owner = await active_owner_account(db, org)
        cosigner_ids = (
            (
                await db.execute(
                    select(OwnerClaimCosignature.user_id)
                    .where(OwnerClaimCosignature.claim_id == claim.id)
                    .order_by(OwnerClaimCosignature.signed_at)
                )
            )
            .scalars()
            .all()
        )
        # The people a notice names are named as members of this workspace
        # (decisions §734), never off the account alone.
        names = await member_names(db, org.id, [claim.claimant_user_id, *cosigner_ids])
        claimant = names.get(claim.claimant_user_id)
        if owner is not None and claimant is None:
            # Ids only. The sweep settles (lapses) a claim whose claimant has
            # left before it reminds, so this is a narrow window, not a loop.
            logger.warning(
                "Owner-claim notice not sent: claimant is not a member (claim=%s org=%s)",
                claim.id,
                org.id,
            )
        if owner is None or claimant is None:
            await db.rollback()
            return False
        previous = claim.last_notified_at
        claim.last_notified_at = now
        backers = tuple(names[uid].full_name for uid in cosigner_ids if uid in names)
        message = claim_notice_email(
            to=owner.email,
            full_name=owner.full_name,
            org_name=org.name,
            claimant_name=claimant.full_name,
            claimant_email=claimant.email,
            completes_at=claim.completes_at,
            link=tenant_base_url(org.slug, None),
            backing=claim.backing,
            backing_domain=claim.backing_domain,
            backers=backers if claim.backing == BACKING_ADMINS else (),
            owner_roles_held=claim.owner_roles_held,
            owner_departed=await owner_departed(db, org),
        )
        await db.commit()
        if await _send(message, f"owner_claim={claim_id}"):
            return True
        claim = await db.get(OwnerClaim, claim_id, populate_existing=True)
        if claim is not None and claim.last_notified_at == now:
            claim.last_notified_at = previous
            await db.commit()
        return False


async def notify_other_admins(claim_id: uuid.UUID) -> int:
    """After a claim starts, best-effort: email every other active
    independent admin of the workspace (not the claimant, not the owner, who
    has their own notice). How many were sent."""
    from app.database import control_session_factory
    from app.services.admin_independence import admin_standings
    from app.services.workspace_owner import active_owner_account

    sent = 0
    try:
        async with control_session_factory() as db:
            claim = await db.get(OwnerClaim, claim_id)
            if claim is None or claim.resolved_at is not None:
                return 0
            org = await db.get(Organization, claim.organization_id)
            if org is None:
                return 0
            claimant = (await member_names(db, org.id, [claim.claimant_user_id])).get(
                claim.claimant_user_id
            )
            if claimant is None:
                return 0
            owner = await active_owner_account(db, org)
            skip = {claim.claimant_user_id} | ({owner.id} if owner is not None else set())
            user_ids = sorted(
                {
                    s.user_id
                    for s in await admin_standings(db, org.id)
                    if s.independent and s.user_id not in skip
                },
                key=str,
            )
            for user_id in user_ids:
                user = await db.get(User, user_id)
                if user is None:
                    continue
                if await _send(
                    claim_started_admin_email(
                        to=user.email,
                        full_name=user.full_name,
                        org_name=org.name,
                        claimant_name=claimant.full_name,
                        claimant_email=claimant.email,
                        owner_name=owner.full_name if owner is not None else "",
                        completes_at=claim.completes_at,
                    ),
                    f"owner_claim={claim_id} admin={user_id}",
                ):
                    sent += 1
            # A claim over a handover the partner let lapse: its admins are
            # told, since a re-send is how they would object.
            if org.owner_handover_email and org.parent_org_id is not None:
                from app.services.partner_staff import _holds_admin, _user_managers

                for user in await _user_managers(db, org.parent_org_id):
                    if user.id == claim.claimant_user_id or not await _holds_admin(
                        db, user.id, org.parent_org_id
                    ):
                        continue
                    if await _send(
                        claim_started_partner_email(
                            to=user.email,
                            full_name=user.full_name,
                            org_name=org.name,
                            claimant_name=claimant.full_name,
                            claimant_email=claimant.email,
                            completes_at=claim.completes_at,
                        ),
                        f"owner_claim={claim_id} partner_admin={user.id}",
                    ):
                        sent += 1
    except Exception:  # noqa: BLE001 — best-effort after the commit
        logger.exception("Owner-claim admin notices failed")
    return sent


async def _notify_completed(
    org_id: uuid.UUID, old_owner_user_id: uuid.UUID | None, claimant_user_id: uuid.UUID
) -> int:
    """After the commit, best-effort: the old owner and the managing
    partner's admins are told the claim completed."""
    from app.database import control_session_factory
    from app.services.partner_staff import _holds_admin, _user_managers

    sent = 0
    try:
        async with control_session_factory() as db:
            org = await db.get(Organization, org_id)
            if org is None:
                return 0
            claimant = (await member_names(db, org_id, [claimant_user_id])).get(claimant_user_id)
            if claimant is None:
                return 0
            recipients: list[tuple[User, bool]] = []
            if old_owner_user_id is not None:
                old = await db.get(User, old_owner_user_id)
                if old is not None and old.is_active:
                    recipients.append((old, False))
            if org.parent_org_id is not None:
                recipients += [
                    (u, True)
                    for u in await _user_managers(db, org.parent_org_id)
                    if u.id != claimant_user_id and await _holds_admin(db, u.id, org.parent_org_id)
                ]
            for user, for_partner in recipients:
                if await _send(
                    claim_completed_email(
                        to=user.email,
                        full_name=user.full_name,
                        org_name=org.name,
                        claimant_name=claimant.full_name,
                        for_partner=for_partner,
                    ),
                    f"owner_claimed user={user.id}",
                ):
                    sent += 1
    except Exception:  # noqa: BLE001 — best-effort after the commit
        logger.exception("Owner-claimed notices failed")
    return sent


# --- the sweep -----------------------------------------------------------------


@dataclass
class ClaimSweepResult:
    claimed: int = 0
    lapsed: int = 0
    reminded: int = 0
    failures: int = 0


async def _settle(claim_id: uuid.UUID, now: datetime) -> tuple[str | None, tuple | None]:
    """Under the org row lock: lapse a claim that can no longer complete, or
    complete one whose wait is over. Commits. Returns the outcome (or None:
    still waiting) and, for a completion, what to notify."""
    from app.database import control_session_factory
    from app.services import workspace_owner as owner_svc
    from app.services.dns_resolver_adapters import DnsLookupError
    from app.tenant import lock_organization

    async with control_session_factory() as db:
        claim = await db.get(OwnerClaim, claim_id)
        if claim is None or claim.resolved_at is not None:
            return None, None
        org = await db.get(Organization, claim.organization_id)
        if org is None:
            return None, None
        # A domain-backed claim that is due reads its TXT record again, before
        # the lock (no lock is held across a network call): a record taken
        # down means the proof no longer stands, and the claim lapses. DNS
        # that cannot answer decides nothing this tick (§709).
        proof_present: bool | None = None
        if claim.backing == BACKING_DOMAIN and now >= claim.completes_at:
            try:
                proof_present = await domain_proof_present(
                    claim.backing_domain or "", claim.domain_token or ""
                )
            except DnsLookupError:
                await db.rollback()
                raise
        # The lock every ownership write takes: a cancel or a transfer either
        # landed before this read or waits for this commit.
        org = await lock_organization(db, org)
        claim = await db.get(OwnerClaim, claim_id, populate_existing=True)
        if claim.resolved_at is not None:
            await db.rollback()
            return None, None
        reason = None
        if org.owner_membership_id != claim.owner_membership_id:
            reason = REASON_OWNER_CHANGED
        elif not await _claimant_eligible(db, org, claim.claimant_membership_id):
            reason = REASON_CLAIMANT_NOT_INDEPENDENT
        elif (
            claim.backing == BACKING_ADMINS
            and now >= claim.completes_at
            and (tally := await cosign_tally(db, org, claim)).signed < tally.needed
        ):
            # A co-signer who left, was demoted or lost independence since no
            # longer counts: the backing must still stand when it completes.
            reason = REASON_BACKING_LOST
        elif claim.backing == BACKING_DOMAIN and now >= claim.completes_at:
            if proof_present is None:
                # Became due between the read and the lock: next tick.
                await db.rollback()
                return None, None
            if not proof_present:
                reason = REASON_DOMAIN_PROOF_GONE
        if reason is not None:
            await _resolve(
                db,
                claim,
                outcome=OUTCOME_LAPSED,
                reason=reason,
                actor_id=None,
                action="workspace.owner_claim_lapsed",
            )
            await db.commit()
            return OUTCOME_LAPSED, None
        if now < claim.completes_at:
            await db.rollback()
            return None, None
        old_owner = await owner_svc.owner_user_id(db, org.id)
        claimant_user_id = claim.claimant_user_id
        await _resolve(
            db,
            claim,
            outcome=OUTCOME_CLAIMED,
            reason=REASON_WAIT_ELAPSED,
            actor_id=None,
            action="workspace.owner_claimed",
        )
        # An independent claimant is the client's own, so a root at once. One
        # who claimed over a stale handover is not: like any owner the
        # partner's side produced, they confirm it first.
        from app.services.admin_independence import independent_membership_ids

        independent = claim.claimant_membership_id in await independent_membership_ids(db, org.id)
        owner_svc.set_owner(org, claim.claimant_membership_id, confirmed=independent)
        # The claim replaces a handover nobody completed.
        owner_svc.end_handover(org)
        # A dispute put to support about the old owner is moot (§709).
        from app.services.ownership_disputes import close_open_dispute

        await close_open_dispute(db, org.id, reason="owner_claimed")
        await db.commit()
        return OUTCOME_CLAIMED, (org.id, old_owner, claimant_user_id)


async def sweep_once(*, now: datetime | None = None) -> ClaimSweepResult:
    """One pass over every open claim: lapse or complete what is due, and
    remind the owner of the rest once a day."""
    from app.database import control_session_factory

    now = now or _now()
    result = ClaimSweepResult()
    async with control_session_factory() as db:
        ids = list(
            (
                await db.execute(
                    select(OwnerClaim.id)
                    .where(OwnerClaim.resolved_at.is_(None))
                    .order_by(OwnerClaim.started_at)
                )
            )
            .scalars()
            .all()
        )
    from app.services.dns_resolver_adapters import DnsLookupError

    for claim_id in ids:
        try:
            outcome, notify = await _settle(claim_id, now)
        except DnsLookupError:
            # A domain-backed claim whose proof DNS could not read: it neither
            # completes nor lapses this tick, and the owner is still reminded.
            result.failures += 1
            logger.warning("[owner-claims] DNS unavailable: claim_id=%s", claim_id)
            outcome, notify = None, None
        except Exception as exc:  # noqa: BLE001 — retried on the next tick
            result.failures += 1
            logger.warning(
                "[owner-claims] settle failed: claim_id=%s err=%s",
                claim_id,
                exc.__class__.__name__,
            )
            continue
        if outcome == OUTCOME_CLAIMED:
            result.claimed += 1
            await _notify_completed(*notify)
        elif outcome == OUTCOME_LAPSED:
            result.lapsed += 1
        elif await notify_owner(claim_id, now=now):
            result.reminded += 1
    return result


async def run_claim_loop() -> None:
    """Long-lived loop started in ``main.lifespan`` (``owner-claims``)."""
    await run_sweep_loop(
        SWEEP_OWNER_CLAIMS,
        lambda: sweep_once(),
        interval_seconds=settings.owner_claim_sweep_interval_seconds,
        log=logger,
        log_prefix="[owner-claims]",
    )

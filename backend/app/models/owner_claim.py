"""An admin's claim on a workspace's ownership (control plane) — #614 Phase 3.

Why
---
``docs/decisions.md`` §703, Ownership claim. Nothing removes a workspace's
owner, so an owner who has left (or an account nobody answers any more) would
otherwise leave the workspace needing the operator. Instead any INDEPENDENT
admin (``services/admin_independence``) who is not the owner can claim
ownership: the owner is emailed at once and every day while the claim is
open, can cancel it with one click, and if nobody cancels it within the
waiting period ownership moves to the claimant (``services/owner_claims``,
the ``owner-claims`` sweep).

One open claim per workspace: the partial unique index
``uq_owner_claims_open`` (``organization_id WHERE resolved_at IS NULL``) is
what makes two claims started at once end with one winner.

Columns
-------
* ``claimant_membership_id`` / ``claimant_user_id`` — who claimed.
* ``owner_membership_id`` — the owner when the claim started (NULL when the
  workspace had none). Completion requires it to be unchanged.
* ``expedited`` — the owner was not independent when the claim started (a
  partner-held owner, or one a partner's staff made admin), so the shorter
  wait applied.
* ``completes_at`` — when the sweep moves ownership, if nobody cancels.
* ``last_notified_at`` — the owner's last reminder (daily).
* ``resolved_at`` / ``outcome`` (``claimed`` | ``cancelled`` | ``lapsed``) /
  ``resolved_by_id`` / ``resolution_reason`` — how it ended.
* ``domain_token`` — the claim-specific value the claimant publishes as a DNS
  TXT record to back the claim with the owner's email domain (§709).
* ``backing`` (``domain`` | ``admins``) / ``backed_at`` / ``backing_domain``
  — the claim is BACKED (§709): by proof of the owner's company domain, or
  by a majority of the workspace's independent admins. A backed claim cannot
  be cancelled; it completes 14 days after it was backed.
* ``owner_roles_held`` — the domain backing held the owner's money roles
  (``memberships.roles_held_at``); a claim that ends without moving
  ownership releases exactly that hold.

``OwnerClaimCosignature`` is one independent admin's co-signature (§709):
an admin backing is a majority of the independent admins other than the
owner, and at least two people, the claimant counting as one.

No foreign keys (the ``audit_outbox`` rule): a workspace's rows are swept by
``tenant_deletion``. Mirrored by migrations 0174 and 0177
(``tests/test_schema_build_parity.py``).
"""

import uuid
from datetime import datetime

from sqlalchemy import Boolean, DateTime, Index, String, UniqueConstraint, false, func, text
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base

OUTCOME_CLAIMED = "claimed"
OUTCOME_CANCELLED = "cancelled"
OUTCOME_LAPSED = "lapsed"

BACKING_DOMAIN = "domain"
BACKING_ADMINS = "admins"


class OwnerClaim(Base):
    __tablename__ = "owner_claims"
    __table_args__ = (
        # One open claim per workspace.
        Index(
            "uq_owner_claims_open",
            "organization_id",
            unique=True,
            postgresql_where=text("resolved_at IS NULL"),
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    organization_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    claimant_membership_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    claimant_user_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    owner_membership_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    expedited: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default=false()
    )
    started_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    completes_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    last_notified_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    outcome: Mapped[str | None] = mapped_column(String(20))
    resolved_by_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    resolution_reason: Mapped[str | None] = mapped_column(String(50))
    domain_token: Mapped[str | None] = mapped_column(String(64))
    backing: Mapped[str | None] = mapped_column(String(20))
    backed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    backing_domain: Mapped[str | None] = mapped_column(String(255))
    owner_roles_held: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default=false()
    )


class OwnerClaimCosignature(Base):
    """One independent admin's co-signature on an ownership claim (§709)."""

    __tablename__ = "owner_claim_cosignatures"
    __table_args__ = (
        UniqueConstraint("claim_id", "user_id", name="uq_owner_claim_cosignatures_claim_user"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    claim_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    organization_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    user_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    membership_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    signed_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )

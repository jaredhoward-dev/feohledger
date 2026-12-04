"""Platform billing & metering — control-plane.

A ``Plan`` is a sellable tier (Free / Growth / Scale …) and a ``Subscription``
binds one ``Organization`` to one ``Plan`` with a lifecycle status. Both live in
the **control-plane** DB keyed by org (like ``Organization`` / ``User`` /
``ExtractionUsage`` / ``ApiKey``), NOT in any tenant DB: billing is a property of
the customer account, and usage is metered off control-plane tables
(``extraction_usage`` etc.). They must NOT fan out to per-tenant DBs.

Money invariant: monthly price + every per-seat / usage component is
``Numeric`` (exact ``Decimal``), never float. Feature entitlements + usage
component pricing live in JSONB so adding a tier feature or a metered component
needs no migration. See ``backend/docs/billing.md``.

``Subscription.external_subscription_id`` is the live provider's subscription
id: set when a plan change creates or adopts it, cleared when a move to a free
plan cancels it (decisions §480). Always NULL with the ``mock`` provider.

``Subscription.pending_plan_id`` / ``pending_plan_effective_at`` hold a move to
a free plan scheduled for the end of the paid period (decisions §483).
"""

import uuid
from datetime import datetime
from decimal import Decimal

from sqlalchemy import DateTime, ForeignKey, Index, Numeric, String, UniqueConstraint, func, text
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, TimestampMixin

# Subscription lifecycle. Mirrors the common provider shape (Stripe) so the
# live adapter can map 1:1 without an enum translation table.
SUBSCRIPTION_STATUSES = ("trialing", "active", "past_due", "canceled")


class Plan(Base, TimestampMixin):
    """A sellable subscription tier.

    ``code`` is the stable machine identifier (``free`` / ``growth`` / ``scale``)
    used by the seed + the entitlement lookups; ``name`` is the human label.
    """

    __tablename__ = "plans"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    # Stable machine code (unique). Entitlement + provisioning code keys off this.
    code: Mapped[str] = mapped_column(String(50), unique=True, nullable=False, index=True)
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    # Flat monthly recurring price. Exact money — Numeric, never Float.
    monthly_price: Mapped[Decimal] = mapped_column(
        Numeric(12, 2), nullable=False, default=Decimal("0.00")
    )
    currency: Mapped[str] = mapped_column(String(3), nullable=False, default="USD")
    # Per-seat pricing component, e.g. {"price": "12.00", "included": 5} — price
    # per seat beyond the included count. JSONB so the shape can grow without a
    # migration. Money values are stored as decimal-STRINGS, parsed back to
    # Decimal by the rollup (never float).
    seat_component: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict)
    # Usage-metered components keyed by meter name, e.g.
    #   {"extractions": {"price": "0.25", "included": 100}}
    # Same decimal-string convention as seat_component.
    usage_components: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict)
    # Feature entitlements, e.g. {"public_api": true, "max_seats": 25}.
    # The entitlement helper in deps.py reads truthiness here.
    entitlements: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict)
    trial_days: Mapped[int] = mapped_column(nullable=False, default=0)
    is_active: Mapped[bool] = mapped_column(default=True)


class Subscription(Base, TimestampMixin):
    """Binds an organization to a plan with a lifecycle status.

    One live subscription per org is the invariant (a partial unique index on
    ``organization_id WHERE status <> 'canceled'`` — mirrors the PEPPOL
    one-live-per-invoice pattern). A canceled row is kept for history; a new
    subscription can be created once the old one is canceled.
    """

    __tablename__ = "subscriptions"
    __table_args__ = (
        # One subscription row per (org, plan) keeps re-subscribe idempotent at
        # the seed/test layer. It does NOT bound the live count: two rows for
        # two DIFFERENT plans satisfy it, which is exactly the double-billing
        # shape the partial unique index below refuses.
        UniqueConstraint("organization_id", "plan_id", name="uq_subscription_org_plan"),
        # "At most one *live* subscription per org" — the invariant itself.
        # Migration 0056 created it and nothing declared it, so on every
        # `create_all`-provisioned control plane the rule was enforced by
        # application code alone.
        Index(
            "uq_subscription_one_live_per_org",
            "organization_id",
            unique=True,
            postgresql_where=text("status <> 'canceled'"),
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    organization_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("organizations.id"), nullable=False, index=True
    )
    plan_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("plans.id"), nullable=False, index=True
    )
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="trialing")
    current_period_start: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    current_period_end: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    trial_end: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # The live provider's (Stripe) subscription id, set by `change_plan` when
    # it creates/adopts one and cleared when it cancels one. Nullable: the mock
    # provider + local dev never populate it.
    external_subscription_id: Mapped[str | None] = mapped_column(String(255), nullable=True)
    # A move the subscription makes at the end of its paid period (decisions
    # §483): paid → free keeps the paid plan, and its entitlements, until
    # ``pending_plan_effective_at``, then repoints the row onto
    # ``pending_plan_id``. Both NULL when nothing is scheduled; set and cleared
    # together, only by `services/billing/scheduled_downgrade.py`.
    pending_plan_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("plans.id"), nullable=True
    )
    pending_plan_effective_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )


class SubscriptionAudit(Base):
    """One audited lifecycle change the dunning sweep made to a subscription,
    and whether its tenant audit row has landed (``audited_at``).

    The sweep's change lives in the control plane and its evidence in the org's
    tenant ``audit_log``: two databases, so no single commit covers both. This
    row is written in the SAME control transaction as the change, so it exists
    exactly when the change committed. ``audited_at`` is stamped only after the
    tenant audit row commits; a row left NULL (the tenant COMMIT failed after
    the control commit) is retried on the sweep's next tick, which writes the
    missing tenant row and stamps it. ``id`` is the tenant row's
    ``correlation_id``, and the retry writes only when no row with it exists, so
    a stamp that failed after the tenant commit never appends a second one —
    the ``subprocessor_notices`` pattern (decisions §321, §636).

    A row per change, not an ``audited_at`` column on ``subscriptions``: a
    subscription can change more than once before a retry runs (a scheduled
    move to Free, then a cancellation, while a tenant database is down), and
    one column would hold only the last change's state — the earlier change's
    details would be unrecoverable. ``details`` is the audit row's payload as
    it stood when the change committed, so the retry writes what happened then,
    not what the subscription looks like now.

    Control plane, no foreign keys (like ``assistant_user_usage``): swept by
    org in ``tenant_deletion``, whose tenant trail goes with the database.
    PII-free — the same ids, states and reasons the audit row carries.
    """

    __tablename__ = "subscription_audits"
    __table_args__ = (
        # The retry scan: only unaudited rows, oldest first.
        Index(
            "ix_subscription_audits_unaudited",
            "created_at",
            postgresql_where=text("audited_at IS NULL"),
        ),
    )

    #: Also the tenant audit row's ``correlation_id`` — the retry's dedupe key.
    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    subscription_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), nullable=False, index=True
    )
    organization_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), nullable=False, index=True
    )
    action: Mapped[str] = mapped_column(String(100), nullable=False)
    details: Mapped[dict] = mapped_column(JSONB, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    audited_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

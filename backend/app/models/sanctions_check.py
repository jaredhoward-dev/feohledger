"""Sanctions-screening audit log — append-only.

Every call to a sanctions provider (OFAC, EU consolidated list, ...)
writes a row here. The orchestrator reads the most recent row per
vendor to gate payments; auditors read the full history to trace
every decision back to the screening that justified it.

Append-only by convention, with two UPDATEs. A data-subject erasure
strips the provider's payload out of ``raw_response`` and keeps the
verdict columns (``services/privacy_erasure._redact_sanctions_payloads``,
``backend/docs/privacy.md`` § Screening data). A vendor merge rewrites
``vendor_id``, never ``screened_vendor_id``. Three read patterns are
indexed below: (vendor_id, checked_at DESC) for a vendor's trail,
(screened_vendor_id, checked_at DESC) for its newest own screen, and
(result) partial for the "review queue" UI that surfaces matches and
review-required rows. They are declared on the model AND restated in
migration 0018, because a tenant is provisioned either way.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from decimal import Decimal

from sqlalchemy import DateTime, ForeignKey, Index, Numeric, String, func, text
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base


def _screened_vendor_id(context) -> uuid.UUID:
    """The vendor a check is inserted for (the ``screened_vendor_id`` default)."""
    return context.get_current_parameters()["vendor_id"]


class SanctionsCheck(Base):
    __tablename__ = "sanctions_checks"

    __table_args__ = (
        Index("ix_sanctions_checks_vendor_id", "vendor_id", text("checked_at DESC")),
        Index(
            "ix_sanctions_checks_screened_vendor_id",
            "screened_vendor_id",
            text("checked_at DESC"),
        ),
        Index(
            "ix_sanctions_checks_result",
            "result",
            postgresql_where=text("result IN ('match', 'review_required')"),
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    vendor_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("vendors.id"), nullable=False
    )
    # The vendor this check SCREENED (migration 0202, decisions §946). A merge
    # rewrites `vendor_id`; nothing rewrites this one. Filled by the insert
    # itself, so no writer can forget it. NULL: stored before 0202, so possibly
    # moved already. Read through `services/screened_vendor`, never compared to
    # one vendor directly. No FK: it must outlive a deleted vendor.
    screened_vendor_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), nullable=True, default=_screened_vendor_id
    )
    organization_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    provider: Mapped[str] = mapped_column(String(50), nullable=False)
    # 'initial' on vendor onboarding, 'periodic' on the scheduled
    # re-screen, 'pre_payment' when called from the orchestrator
    # before a high-risk-corridor payment.
    check_type: Mapped[str] = mapped_column(String(30), nullable=False)
    # 'clear' | 'match' | 'review_required'. A 'match' refuses the
    # payment; 'review_required' opens an exception for AP to triage.
    result: Mapped[str] = mapped_column(String(30), nullable=False)
    risk_score: Mapped[Decimal | None] = mapped_column(Numeric(5, 2))
    matched_list: Mapped[str | None] = mapped_column(String(80))
    raw_response: Mapped[dict | None] = mapped_column(JSONB)
    checked_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    correlation_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))

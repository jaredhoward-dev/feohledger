"""The deletion owed after an ERP company is disconnected.

Control plane, one row per organisation and company (``realm``,
``services/erp_link_realm``) while a deletion is owed. It sits beside
``Organization.settings`` on purpose: the disconnect that clears the connection
and the row that starts its clock commit in one transaction, and so does a
reconnect with the cancellation. ``services/erp_data_deletion`` is its only
writer (docs/decisions.md §1040).

Ids, dates, counts and an error CLASS only. ``realm`` names the company, so it
is cleared once the deletion finished.
"""

import uuid
from datetime import datetime

from sqlalchemy import Boolean, DateTime, Index, Integer, String, Text, func, text
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base

DELETION_SCHEDULED = "scheduled"
DELETION_CANCELLED = "cancelled"
DELETION_COMPLETED = "completed"


class ErpDataDeletion(Base):
    __tablename__ = "erp_data_deletions"
    __table_args__ = (
        Index(
            "uq_erp_data_deletions_scheduled",
            "organization_id",
            "realm",
            unique=True,
            postgresql_where=text("status = 'scheduled'"),
        ),
        Index(
            "ix_erp_data_deletions_due",
            "due_at",
            postgresql_where=text("status = 'scheduled'"),
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    # No FK, like the other control-plane records a tenant deletion sweeps.
    organization_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), nullable=False, index=True
    )
    provider: Mapped[str] = mapped_column(String(50), nullable=False)
    realm: Mapped[str | None] = mapped_column(Text)
    #: ``disconnect`` | ``provider_revoked`` | ``company_replaced`` | ``request``.
    source: Mapped[str] = mapped_column(String(30), nullable=False)
    status: Mapped[str] = mapped_column(
        String(20), nullable=False, default=DELETION_SCHEDULED, server_default=DELETION_SCHEDULED
    )
    disconnected_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    #: When the sweep deletes. Never moved by a failed run.
    due_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    #: The administrator who asked for it now (a user id), else NULL.
    requested_by_user_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    #: They also asked for records whose origin was never recorded.
    include_unknown_origin: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default=text("false")
    )
    attempts: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    last_attempt_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    #: The exception class of the last failed run, never its message.
    last_error: Mapped[str | None] = mapped_column(String(100))
    #: Records the last run left because something in flight still needs them.
    held_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    #: Records linked before origins were recorded, left for a person to decide.
    unknown_count: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default="0"
    )
    counts: Mapped[dict | None] = mapped_column(JSONB)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )

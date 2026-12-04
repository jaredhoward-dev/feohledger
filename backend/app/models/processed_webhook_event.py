"""Durable record of an inbound delivery already taken — tenant-scoped
(migration 0165, decisions §666).

The generic ERP status route and email intake verify an HMAC over the body with
no timestamp, so a signed body stays valid forever. Redis dedupes them for 72
hours; this row is the record that outlives it. It is written with ``INSERT ...
ON CONFLICT DO NOTHING`` in the same transaction as the effect it guards
(``services/processed_events.claim``): a conflict means the delivery was
already processed, and a rollback of the effect takes the row with it.

``source`` names the channel (``erp_generic:<erp_type>``, ``email_intake``) and
``event_key`` the delivery inside it (the ERP's event id; the message id plus the
SHA-256 of one attachment). The tenant database is the org scope, so no org
column is needed. ``invoice_id`` is the invoice the delivery named or created,
for diagnosis only: deliberately not a foreign key, because the record must
outlive a deleted invoice or a re-sent body would be taken again. Rows are kept
for the tenant's invoice retention window, then deleted by the retention sweep.
"""

from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import DateTime, String, Text, UniqueConstraint, func
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base


class ProcessedWebhookEvent(Base):
    __tablename__ = "processed_webhook_events"
    __table_args__ = (
        UniqueConstraint("source", "event_key", name="uq_processed_webhook_events_source_key"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    source: Mapped[str] = mapped_column(String(80), nullable=False)
    event_key: Mapped[str] = mapped_column(Text, nullable=False)
    invoice_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now(), index=True
    )

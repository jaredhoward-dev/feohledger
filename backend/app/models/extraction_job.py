"""One invoice waiting for, or in, its AI read: tenant-scoped (migration 0207,
decisions §953).

The local extraction queue. The row is written in the transaction that makes the
invoice ``pending``, so a read is never owed without a record of it, and it is
deleted when the read ends. It lives in the tenant database for that reason: a
control-plane row could not commit together with the invoice. It also goes with
the tenant when a workspace is deleted, and with the invoice (``ON DELETE
CASCADE``). Lambda mode writes none.

It names the read and holds nothing of the document: ids, three flags, times, a
counter and, for a draft, a digest. ``services/extraction_jobs`` is its only reader and writer.
"""

from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import DateTime, ForeignKey, Integer, String, func, text
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base


class ExtractionJob(Base):
    __tablename__ = "extraction_jobs"

    #: The key: an invoice has at most one read to do, and asking for another
    #: replaces the row.
    invoice_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("invoices.id", ondelete="CASCADE"), primary_key=True
    )
    organization_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    #: Who asked for the read; NULL for a supplier's submission.
    actor_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    #: ``ExtractionOptions.as_payload()``: booleans only.
    options: Mapped[dict] = mapped_column(JSONB, nullable=False)
    #: ``invoices.pending_since`` when the job was written: which read this is.
    #: NULL for an invoice read while still ``new`` (inbound PEPPOL).
    pending_since: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    #: Which read this is for a ``new`` invoice: the digest of the draft it was
    #: asked for (``services/draft_version``). NULL for a ``pending`` one.
    content_version: Mapped[str | None] = mapped_column(String(64), nullable=True)
    queued_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    #: Times a worker has claimed it (``extraction_jobs.MAX_ATTEMPTS``).
    attempts: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"))
    #: When the latest claim was made: the start of the reaper's clock.
    claimed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    #: The claim's own id: only its holder may renew or finish the job.
    lease_token: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    #: NULL or past: free to claim.
    lease_expires_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )

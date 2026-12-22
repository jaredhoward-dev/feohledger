"""Audit rows owed to a workspace's trail that could not be written when the
change was made (control plane) — #614 Phase 3, ``docs/decisions.md`` §703.

Why
---
A partner removing one of its staff ends their memberships in every client
workspace and writes ``partner.members_ended`` into each client's own trail.
Each trail is a separate tenant database, so one client's database being down
used to refuse the whole offboarding, and the leaver kept access to every
client. Now a client whose row cannot be written gets a row HERE instead, in
the same control-plane transaction as the offboarding: the change and the
record that it still owes an audit row commit together, and neither exists
without the other. ``services/audit_outbox`` writes the rest and drains this
table on a sweep.

A person deleting their account queues ``auth.account.erased`` here for every
other workspace holding an ended membership of theirs, always and in the
deletion's own transaction, and it is delivered after the commit
(decisions §875).

Columns
-------
* ``id`` — also the tenant row's ``correlation_id``: the drain writes only when
  the trail holds no row of this action with it, so a write whose tenant commit
  landed but whose answer was lost is never written twice.
* ``organization_id`` — the workspace whose trail owes the row. No foreign
  key (like ``subscription_audits``); ``tenant_deletion`` sweeps it by org,
  whose trail goes with the tenant database.
* ``action`` / ``entity_type`` / ``entity_id`` / ``actor_id`` / ``details`` —
  the audit row as it stood when the change committed. The drain adds
  ``recorded_at`` (this row's ``created_at``) so the trail says when it
  happened, not when it was delivered.
* ``attempts`` / ``last_error_kind`` / ``next_attempt_at`` — the retry state.
  ``last_error_kind`` is an exception CLASS name, never its text, which can
  echo the parameters (addresses) a driver choked on.
* ``delivered_at`` — set once the tenant row exists. Delivered rows are pruned
  after a week by the drain.

Mirrored exactly by migration 0172 (``tests/test_schema_build_parity.py``).
"""

import uuid
from datetime import datetime

from sqlalchemy import DateTime, Index, Integer, String, func, text
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base


class AuditOutbox(Base):
    __tablename__ = "audit_outbox"
    __table_args__ = (
        # The drain's scan: undelivered rows, due first.
        Index(
            "ix_audit_outbox_pending",
            "next_attempt_at",
            postgresql_where=text("delivered_at IS NULL"),
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    organization_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), nullable=False, index=True
    )
    action: Mapped[str] = mapped_column(String(100), nullable=False)
    entity_type: Mapped[str] = mapped_column(String(50), nullable=False)
    entity_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    actor_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    details: Mapped[dict] = mapped_column(JSONB, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    attempts: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default=text("0")
    )
    last_error_kind: Mapped[str | None] = mapped_column(String(100))
    next_attempt_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    delivered_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

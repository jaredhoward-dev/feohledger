"""An ownership dispute put to platform support (control plane), §709.

Why
---
``docs/decisions.md`` §709. An ownership claim settles a disagreement
between a workspace's owner and its admins by evidence from outside the two
people: proof of the owner's company domain, or a majority of the
workspace's independent admins (``services/owner_claims``). When neither is
possible (the owner signs in with a public mail address, and there are not
two independent admins), an admin who could claim asks platform support to
decide instead, in the app, with documents (``services/ownership_disputes``).
Support decides on its own admin screen, never by a script.

One open dispute per workspace: the partial unique index
``uq_ownership_disputes_open`` (``organization_id WHERE status = 'open'``).

Columns
-------
* ``requester_*`` — the admin who asked; ``owner_membership_id`` — the owner
  when they asked (a grant requires it unchanged).
* ``statement`` — the requester's account of why they speak for the business.
* ``status`` (``open`` | ``granted`` | ``denied`` | ``withdrawn`` |
  ``closed``) — ``closed``: ownership changed some other way first.
* ``respond_by`` — the response time stated to the requester.
* ``decided_*`` / ``decision_note`` — support's decision and its reason,
  told to the requester and the owner.

``OwnershipDisputeDocument`` is one file the requester attached, stored
under ``<organization_id>/ownership-disputes/<dispute_id>/`` in object
storage, so a workspace's deletion removes it with every other file.

No foreign keys (the ``audit_outbox`` rule): a workspace's rows are swept by
``tenant_deletion``. Mirrored by migration 0177
(``tests/test_schema_build_parity.py``).
"""

import uuid
from datetime import datetime

from sqlalchemy import DateTime, Index, Integer, String, Text, func, text
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base

STATUS_OPEN = "open"
STATUS_GRANTED = "granted"
STATUS_DENIED = "denied"
STATUS_WITHDRAWN = "withdrawn"
STATUS_CLOSED = "closed"


class OwnershipDispute(Base):
    __tablename__ = "ownership_disputes"
    __table_args__ = (
        Index(
            "uq_ownership_disputes_open",
            "organization_id",
            unique=True,
            postgresql_where=text("status = 'open'"),
        ),
        Index("ix_ownership_disputes_status_filed", "status", "filed_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    organization_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    requester_user_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    requester_membership_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    owner_membership_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    statement: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(String(20), nullable=False, default=STATUS_OPEN)
    filed_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    respond_by: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    decided_by_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    decision_note: Mapped[str | None] = mapped_column(Text)


class OwnershipDisputeDocument(Base):
    __tablename__ = "ownership_dispute_documents"
    __table_args__ = (Index("ix_ownership_dispute_documents_dispute", "dispute_id"),)

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    dispute_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    organization_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    filename: Mapped[str] = mapped_column(String(255), nullable=False)
    content_type: Mapped[str] = mapped_column(String(100), nullable=False)
    size_bytes: Mapped[int] = mapped_column(Integer, nullable=False)
    file_key: Mapped[str] = mapped_column(String(500), nullable=False)
    uploaded_by_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    uploaded_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )

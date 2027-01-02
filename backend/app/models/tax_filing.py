"""1099 e-filing batch record — the idempotency + audit anchor for filing.

One row per attempt to file a (organization, tax_year, form_type) batch under
an idempotency key. The partial unique index on ``(organization_id,
idempotency_key) WHERE status <> 'rejected'`` is what makes
``POST /api/tax/1099/file`` idempotent at the data layer: a retried submit
with the same key hits the filing in force and returns the stored confirmation
instead of re-filing with the partner. Filing a 1099 is effectively a
money-/compliance-moving write (a duplicate IRS filing is a real problem), so
it needs the same idempotency discipline as the payment path.

The row is inserted (status=``pending``) and flushed to CLAIM the idempotency
slot *before* the partner call — a concurrent duplicate submit hits the
unique index immediately instead of both requests reaching the partner.
The endpoint overwrites the placeholder with the outcome once the partner
responds (``accepted``/``rejected``/``partial``), or deletes the row if the
partner call itself fails (so a legitimate retry isn't permanently blocked).
A committed ``pending`` is a batch the partner took whose outcome is not final
or could not be told from its reply: in force, until a person asks the partner
(``POST /api/tax/1099/filings/{id}/check-status``) and it gives a final answer,
which overwrites the status, counts and per-form list on the same row
(``docs/decisions.md`` §914).

A batch the partner rejected whole filed nothing. Its row is kept as the
record of what was sent and refused, and leaves the index, so the same key
files again as a new row; a pending, accepted or partial filing holds the key
(``docs/decisions.md`` §911, migration 0195).

Tenant-scoped table. Carries NO recipient TIN — only counts, the confirmation
number, and the redacted per-form result list (vendor_id + accepted +
reason_code) in ``result``. A TIN never enters this table.

``Tax1099FiledForm`` is what was sent: one row per form in the batch, with its
form type, total and box amounts, written with the claim and never changed
(migration 0210, ``docs/decisions.md`` §984). What the partner answered stays
in ``result``. A filing made before the table has no rows and gets none.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from decimal import Decimal

from sqlalchemy import DateTime, ForeignKey, Index, Integer, String, func, text
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models.base import Base, TimestampMixin
from app.models.money_grid import Money


class Tax1099Filing(Base, TimestampMixin):
    __tablename__ = "tax_1099_filings"
    __table_args__ = (
        Index(
            "uq_tax_1099_filing_key_in_force",
            "organization_id",
            "idempotency_key",
            unique=True,
            postgresql_where=text("status <> 'rejected'"),
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    organization_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), nullable=False, index=True
    )
    tax_year: Mapped[int] = mapped_column(Integer, nullable=False)
    provider: Mapped[str] = mapped_column(String(50), nullable=False)
    # Caller-supplied (or derived) key; the partial unique index above keys
    # the idempotent submit on it.
    idempotency_key: Mapped[str] = mapped_column(String(120), nullable=False)
    status: Mapped[str] = mapped_column(
        String(20), nullable=False
    )  # pending|accepted|rejected|partial
    confirmation_number: Mapped[str | None] = mapped_column(String(120))
    submitted_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    accepted_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    rejected_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    submitted_by: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    submitted_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    # Redacted per-form result (vendor_id, form_type, accepted, reason_code)
    # as FilingBatchResult.to_dict()["forms"], with box_breakdown,
    # reason_code, partner_reference and the batch's form_type. No TIN.
    result: Mapped[dict | None] = mapped_column(JSONB)
    # Every reader loads it on purpose (`selectinload`): an unloaded list must
    # not be taken for "this filing recorded no forms".
    sent_forms: Mapped[list[Tax1099FiledForm]] = relationship(
        cascade="all, delete-orphan",
        passive_deletes=True,
        lazy="raise",
        order_by="Tax1099FiledForm.vendor_id",
    )


class Tax1099FiledForm(Base):
    """One form as it was sent to the filing partner. Never updated. US dollars,
    the only currency a 1099 is filed in. No name and no TIN."""

    __tablename__ = "tax_1099_filed_forms"
    __table_args__ = (
        Index(
            "uq_tax_1099_filed_form",
            "filing_id",
            "vendor_id",
            "form_type",
            unique=True,
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    filing_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("tax_1099_filings.id", ondelete="CASCADE"),
        nullable=False,
    )
    # The vendor the form was sent for. Deliberately no foreign key: a vendor
    # merge or deletion does not change what was filed.
    vendor_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    form_type: Mapped[str] = mapped_column(String(20), nullable=False)
    # The form's total, as transmitted.
    amount: Mapped[Decimal] = mapped_column(Money(), nullable=False)
    # {box code: decimal string}, the boxes as transmitted. Empty when the form
    # was sent with no split.
    box_amounts: Mapped[dict] = mapped_column(JSONB, nullable=False)

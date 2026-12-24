"""Supplier-portal change-request staging table — tenant-scoped.

A vendor-portal user can edit non-sensitive contact fields (phone, address)
live, but a change to `bank_details`, `tax_id` or the contact `email` (where
the one-time virtual-card reveal link goes) stages a pending row here instead
of mutating the `Vendor`. AP approves/rejects each row; only on
approval does the staged value get applied to the vendor. This is the
fraud-prevention core of supplier self-service — a redirected bank account
can't take effect without an AP admin's explicit sign-off.

`proposed_value` carries banking PII; it is never written to logs (audit
breadcrumbs log only `{change_type, request_id, last4}`, plus the old and
new domain for an `email` change — never the address).
"""

import uuid
from datetime import datetime

from sqlalchemy import DateTime, ForeignKey, Index, String, Text, text
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, TimestampMixin


def _staged_vendor_id(context) -> uuid.UUID:
    """The vendor a request is inserted for (the ``raised_for_vendor_id`` default)."""
    return context.get_current_parameters()["vendor_id"]


class VendorChangeRequest(Base, TimestampMixin):
    __tablename__ = "vendor_change_requests"

    # The AP approval queue reads only `pending` rows; an approved/rejected one
    # is history. Partial, so the index stays the size of the queue rather than
    # of the table. Migration 0022's; declared here so `create_all` builds it
    # too.
    #
    # At most one pending request per vendor and type: every staging path
    # dedupes on that under the vendor's row lock (decisions §648), and this is
    # the database's backstop for it. Migration 0160's.
    __table_args__ = (
        Index(
            "ix_vendor_change_requests_pending",
            "status",
            postgresql_where=text("status = 'pending'"),
        ),
        Index(
            "uq_vendor_change_requests_one_pending",
            "vendor_id",
            "change_type",
            unique=True,
            postgresql_where=text("status = 'pending'"),
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    vendor_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("vendors.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    # The vendor this request was RAISED FOR (migration 0191, decisions §889).
    # `vendor_id` is the vendor approval would change, and a merge rewrites it;
    # nothing rewrites this one, so a reviewer can see that a request now on the
    # canonical vendor was made against a duplicate. Filled by the insert itself,
    # so no staging path can forget it. NULL: staged before 0191, and so possibly
    # moved already — unknown, never read as "this vendor". No FK: it must
    # outlive a deleted duplicate.
    raised_for_vendor_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), nullable=True, default=_staged_vendor_id
    )
    # The vendor approval CHANGED (migration 0197, decisions §917), written by
    # the approval and never rewritten: a merge moves a decided request too, and
    # it then sits on a vendor it never touched. NULL on an approved row:
    # approved before 0197, so unknown unless no merge can have moved it. Read
    # through `services/applied_bank_changes`, never compared to one vendor
    # directly. No FK: it must outlive a deleted vendor.
    applied_to_vendor_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), nullable=True
    )
    organization_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), nullable=False, index=True
    )
    # The portal user (VendorUser.id) who requested the change. NULL for an
    # AP-initiated request (then `requested_by_user_id` is set instead).
    requested_by_vendor_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), nullable=True
    )
    # The control-plane User who staged the change from the AP app (NULL for a
    # portal-submitted request). Exactly one of the two requester columns is set;
    # the approve path uses this to enforce requester != approver (SoD).
    requested_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), nullable=True
    )
    # Frozen at staging time: `VendorUser.provisioned_by_user_id` of the portal
    # identity in `requested_by_vendor_user_id` — i.e. the AP actor who handed
    # out that identity's password, if any.
    #
    # Copied here rather than resolved by a join at approval time for one
    # reason: no FK ties a `vendor_users` row to this table, so evidence read
    # through a join would depend on what happens to the portal identity
    # between staging and approving. AP can only deactivate a login now
    # (decisions §715), but a vendor delete still cascades to it. A frozen
    # column cannot be un-stamped by anything done to the login later.
    #
    # NULL is the normal case: a supplier who manages their own credential.
    # `approve_change_request` refuses only when this equals the approver.
    requester_provisioned_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), nullable=True
    )
    # 'bank_details' | 'tax_id' | 'email'
    change_type: Mapped[str] = mapped_column(String(30), nullable=False)
    # pending | approved | rejected
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="pending")
    # {"bank_details": {...}}, {"tax_id": "..."} or {"email": "..." | None} —
    # PII, never logged.
    proposed_value: Mapped[dict] = mapped_column(JSONB, nullable=False)
    # The AP user (control-plane User.id) who reviewed it.
    reviewed_by_user_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    reviewed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # The reviewer's INTERNAL control note ("verified by phone callback"). Never
    # emailed and never in a portal response: a note on why a bank change looked
    # wrong must not reach whoever staged it (decisions §671).
    review_note: Mapped[str | None] = mapped_column(Text)
    # What the reviewer chose to tell the supplier, apart from the note. The only
    # reviewer text the outcome email and the portal Company page carry.
    supplier_message: Mapped[str | None] = mapped_column(Text)

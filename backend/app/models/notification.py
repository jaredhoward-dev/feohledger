"""Notification model — in-app notification center rows (tenant-scoped).

One row per (recipient, event). Lives in the tenant DB alongside invoices so
the notification center query is tenant-isolated through `get_tenant_db()`.
`recipient_user_id` references a control-plane `users.id` but carries no FK —
the User lives in a different database, so the link is by value only.

Notification *preferences* are per membership and live on the control-plane
`Membership.notification_prefs` JSONB column, not here.
"""

import uuid
from datetime import datetime

from sqlalchemy import DateTime, Index, String, Text
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, TenantMixin, TimestampMixin

# Event types — the closed set of notifiable invoice lifecycle events.
EVENT_INVOICE_ASSIGNED = "invoice_assigned"
EVENT_INVOICE_APPROVED = "invoice_approved"
EVENT_INVOICE_REJECTED = "invoice_rejected"
EVENT_INVOICE_PAID = "invoice_paid"
# Contract lifecycle — emitted by services.contract_renewal's background sweep
# when a contract nears its end_date. entity_type on the row is "contract".
EVENT_CONTRACT_RENEWAL_DUE = "contract_renewal_due"
# A new message was posted on a per-invoice supplier chat thread. Fans out to
# AP managers (supplier replies) or the mentioned users (AP posts). entity_type
# on the row is "invoice". See services.supplier_chat + docs/supplier-chat.md.
EVENT_CHAT_MESSAGE = "chat_message"
# The AP cash forecast projects a period closing below the org's configured
# minimum balance — emitted by services.cash_flow_alerts' background sweep.
# entity_type on the row is "cash_position" and entity_id is NULL: the alert is
# about the org's whole projected position, not any one record.
EVENT_CASH_SHORTFALL_PROJECTED = "cash_shortfall_projected"
# The org crossed 80% / 100% of its plan's monthly AI-read-invoice allowance, or
# its AI spending cap (decisions §253) — emitted by
# services.billing.ai_usage_notices to org admins, once per threshold and
# limit (a plan change or a new cap moves it) per month.
# entity_type on the row is "billing" and entity_id is NULL: it is about the
# org's plan usage, not any one record.
EVENT_AI_INVOICE_USAGE = "ai_invoice_usage"
# The org's OAuth ERP connection (QuickBooks Online and the other consent-based
# ERPs) expires soon or already needs reconnecting (decisions §295) — emitted by
# services.erp_connection_health to org admins, once per expiry lead time and
# once per lost connection. entity_type on the row is "organization" and
# entity_id is NULL.
EVENT_ERP_CONNECTION_EXPIRING = "erp_connection_expiring"
# The org is near or past its daily share of an ERP API quota several tenants
# share (Blackbaud's SKY subscription key), or the provider said the quota is
# used (decisions §322) — emitted by services.erp_call_budget to org admins,
# once per notice per UTC day. entity_type "organization", entity_id NULL.
EVENT_ERP_CALL_QUOTA = "erp_call_quota"
# A duplicate or fraud flag opened on an invoice whose bill is already in the
# ERP, where it is payable past FeohLedger's gate (decisions §539) — emitted by
# services.erp_bill_void when the flag is raised, to admins, AP managers and
# CFOs. entity_type "exception", entity_id the flag, which offers the void.
EVENT_ERP_BILL_FLAGGED = "erp_bill_flagged"
# A payment run was created above the org's CFO sign-off threshold, so it waits
# on a CFO before it can execute — emitted by
# services.payment_runs.create_payment_run_for_invoices to every active CFO.
# entity_type "payment_run", entity_id the run.
EVENT_PAYMENT_RUN_AWAITING_CFO = "payment_run_awaiting_cfo"
# A CFO signed off a run that was waiting on them — emitted by
# `POST /api/payments/runs/{id}/approve` to the run's creator, who can now have
# it executed. entity_type "payment_run", entity_id the run.
EVENT_PAYMENT_RUN_CFO_APPROVED = "payment_run_cfo_approved"
# A partner linked this workspace as one of its client workspaces (attached
# with this workspace's link code, or provisioned under it) — emitted by
# services.partner_link_notices to this workspace's admins, so a link nobody
# expected is noticed (decisions §679). entity_type "organization", entity_id
# NULL.
EVENT_PARTNER_LINKED = "partner_linked"
# A person's own erasure request is deferred by this workspace's open records
# — emitted by services.erasure_deferral_notices to this workspace's admins,
# with the date an answer is due (decisions §866). entity_type
# "privacy_request", entity_id the deferred request.
EVENT_ERASURE_DEFERRED = "erasure_deferred"
# The email telling a person that the time to answer their own erasure request
# was extended bounced or was reported as spam, so an admin has to tell them —
# emitted by services.erasure_deferral_notices to this workspace's admins, in
# the transaction that takes the "emailed" stamp back (decisions §887).
# entity_type "privacy_request", entity_id the request.
EVENT_ERASURE_EXTENSION_UNDELIVERED = "erasure_extension_undelivered"
# A departing or erased member's place in active workflows was handed to the
# workspace's owner (decisions §868) — emitted by services.approval_handover to
# this workspace's admins, naming the workflows and each level that now names
# the owner alone (decisions §957). entity_type "workflow_definition",
# entity_id the first workflow moved.
EVENT_APPROVALS_HANDED_OVER = "approvals_handed_over"

NOTIFICATION_EVENT_TYPES = (
    EVENT_INVOICE_ASSIGNED,
    EVENT_INVOICE_APPROVED,
    EVENT_INVOICE_REJECTED,
    EVENT_INVOICE_PAID,
    EVENT_CONTRACT_RENEWAL_DUE,
    EVENT_CHAT_MESSAGE,
    EVENT_CASH_SHORTFALL_PROJECTED,
    EVENT_AI_INVOICE_USAGE,
    EVENT_ERP_CONNECTION_EXPIRING,
    EVENT_ERP_CALL_QUOTA,
    EVENT_ERP_BILL_FLAGGED,
    EVENT_PAYMENT_RUN_AWAITING_CFO,
    EVENT_PAYMENT_RUN_CFO_APPROVED,
    EVENT_PARTNER_LINKED,
    EVENT_ERASURE_DEFERRED,
    EVENT_ERASURE_EXTENSION_UNDELIVERED,
    EVENT_APPROVALS_HANDED_OVER,
)


class Notification(Base, TenantMixin, TimestampMixin):
    __tablename__ = "notifications"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    # Carry the originating invoice's correlation_id so a shipped audit row and
    # the notification it spawned share one thread of causation.
    correlation_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), default=uuid.uuid4)
    # Control-plane users.id — no FK (cross-DB). Indexed for the per-user list.
    recipient_user_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    event_type: Mapped[str] = mapped_column(String(50), nullable=False)
    entity_type: Mapped[str] = mapped_column(String(30), nullable=False, default="invoice")
    entity_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    title: Mapped[str] = mapped_column(String(255), nullable=False)
    body: Mapped[str | None] = mapped_column(Text)
    # NULL = unread. Set to now() when the recipient marks it read.
    read_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    __table_args__ = (
        Index("ix_notifications_recipient", "recipient_user_id"),
        # Powers the unread-count query: WHERE recipient_user_id = ? AND read_at IS NULL.
        Index("ix_notifications_recipient_unread", "recipient_user_id", "read_at"),
    )

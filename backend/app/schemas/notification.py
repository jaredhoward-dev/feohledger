"""Pydantic schemas for the notification center + per-user preferences."""

import uuid
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field, StrictBool

from app.api.pagination import PageMeta
from app.models.notification import NOTIFICATION_EVENT_TYPES


class NotificationResponse(BaseModel):
    id: uuid.UUID
    event_type: str
    entity_type: str
    entity_id: uuid.UUID | None = None
    title: str
    body: str | None = None
    read_at: datetime | None = None
    created_at: datetime


class NotificationListResponse(PageMeta):
    """Paginated list of the current user's notifications.

    `unread` is the total unread count for the user (independent of the page
    window), so the sidebar badge can use the same response.
    """

    items: list[NotificationResponse]
    total: int
    unread: int


class ChannelPrefs(BaseModel):
    """Per-event delivery channels.

    Strict: a channel is on or off, so only JSON `true` / `false` is read as
    one. Lax `bool` also took `0`, `"yes"` and `"off"` (decisions §676).
    """

    email: StrictBool = True
    in_app: StrictBool = True


class NotificationPrefs(BaseModel):
    """The full preference map: one ChannelPrefs per notifiable event type.

    **Must cover every entry in `NOTIFICATION_EVENT_TYPES`.** A key missing here
    isn't inert: `notification_dispatch.resolve_prefs` defaults an unknown event
    to **on**, so an event the schema doesn't enumerate is one the user cannot
    turn off. That is how `chat_message` came to email the AP team on every
    supplier-portal message with no opt-out, while `contract_renewal_due` and
    `cash_shortfall_projected` were equally unmutable.

    Drift guard: `tests/test_notification_prefs_roster.py`.
    """

    invoice_assigned: ChannelPrefs = Field(default_factory=ChannelPrefs)
    invoice_approved: ChannelPrefs = Field(default_factory=ChannelPrefs)
    invoice_rejected: ChannelPrefs = Field(default_factory=ChannelPrefs)
    invoice_paid: ChannelPrefs = Field(default_factory=ChannelPrefs)
    contract_renewal_due: ChannelPrefs = Field(default_factory=ChannelPrefs)
    chat_message: ChannelPrefs = Field(default_factory=ChannelPrefs)
    cash_shortfall_projected: ChannelPrefs = Field(default_factory=ChannelPrefs)
    ai_invoice_usage: ChannelPrefs = Field(default_factory=ChannelPrefs)
    erp_connection_expiring: ChannelPrefs = Field(default_factory=ChannelPrefs)
    erp_call_quota: ChannelPrefs = Field(default_factory=ChannelPrefs)
    erp_bill_flagged: ChannelPrefs = Field(default_factory=ChannelPrefs)
    payment_run_awaiting_cfo: ChannelPrefs = Field(default_factory=ChannelPrefs)
    payment_run_cfo_approved: ChannelPrefs = Field(default_factory=ChannelPrefs)
    partner_linked: ChannelPrefs = Field(default_factory=ChannelPrefs)
    erasure_deferred: ChannelPrefs = Field(default_factory=ChannelPrefs)
    erasure_extension_undelivered: ChannelPrefs = Field(default_factory=ChannelPrefs)
    approvals_handed_over: ChannelPrefs = Field(default_factory=ChannelPrefs)


class NotificationPrefsUpdate(BaseModel):
    """Partial update — only the supplied event types are changed.

    Same roster obligation as `NotificationPrefs`: an event type absent here is
    one a user can read but never change.
    """

    invoice_assigned: ChannelPrefs | None = None
    invoice_approved: ChannelPrefs | None = None
    invoice_rejected: ChannelPrefs | None = None
    invoice_paid: ChannelPrefs | None = None
    contract_renewal_due: ChannelPrefs | None = None
    chat_message: ChannelPrefs | None = None
    cash_shortfall_projected: ChannelPrefs | None = None
    ai_invoice_usage: ChannelPrefs | None = None
    erp_connection_expiring: ChannelPrefs | None = None
    erp_call_quota: ChannelPrefs | None = None
    erp_bill_flagged: ChannelPrefs | None = None
    payment_run_awaiting_cfo: ChannelPrefs | None = None
    payment_run_cfo_approved: ChannelPrefs | None = None
    partner_linked: ChannelPrefs | None = None
    erasure_deferred: ChannelPrefs | None = None
    erasure_extension_undelivered: ChannelPrefs | None = None
    approvals_handed_over: ChannelPrefs | None = None


#: The platforms a push device registers under (the `device_tokens` keys).
DevicePlatform = Literal["ios", "android"]


class DeviceTokenRegister(BaseModel):
    """`POST /api/notifications/device-token` body — registers (or
    re-registers) the caller's current push token for one platform, for the
    membership the session is signed in to.

    The notification dispatcher's push leg sends that workspace's notices to
    it (docs/notifications.md § Mobile push). At most one token per platform
    per membership: a fresh registration replaces whatever was stored, since
    FCM tokens rotate and a stale one should be overwritten, not accumulated.
    """

    token: str = Field(min_length=1, max_length=4096)
    platform: DevicePlatform


class DeviceTokenResponse(BaseModel):
    platform: DevicePlatform
    updated_at: datetime


class MarkReadResponse(BaseModel):
    id: uuid.UUID
    read_at: datetime | None = None


class ReadAllResponse(BaseModel):
    updated: int


class UnreadCountResponse(BaseModel):
    unread: int


# Re-export for callers that want the canonical event list.
__all__ = [
    "NotificationResponse",
    "NotificationListResponse",
    "ChannelPrefs",
    "NotificationPrefs",
    "NotificationPrefsUpdate",
    "DevicePlatform",
    "DeviceTokenRegister",
    "DeviceTokenResponse",
    "MarkReadResponse",
    "ReadAllResponse",
    "UnreadCountResponse",
    "NOTIFICATION_EVENT_TYPES",
]

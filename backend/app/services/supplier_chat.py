"""Supplier-chat service — lazy thread creation, templates, serialization, and
the notification / supplier-email helpers shared by both the AP and portal
surfaces.

The two routers (``api/invoices.py`` AP side, ``api/portal.py`` portal side)
own the HTTP shape; everything reusable across them lives here. See
``backend/docs/supplier-chat.md``.

PII rule: nothing in this module logs (or audits) a message body, vendor email,
mention names, or filenames — ids, roles, and booleans only.
"""

from __future__ import annotations

import logging
import uuid
from datetime import datetime

from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.models.invoice import Invoice
from app.models.notification import EVENT_CHAT_MESSAGE
from app.models.organization import Organization
from app.models.supplier_chat import (
    ChatAuthorRole,
    ChatThreadStatus,
    SupplierChatMessage,
    SupplierChatThread,
)
from app.models.vendor import Vendor
from app.models.vendor_user import VendorUser
from app.models.workflow import AuditLog
from app.services.notification_dispatch import notify_event, resolve_role_user_ids
from app.services.notification_templates import InvoiceContext
from app.services.vendor_row_locks import with_merge_survivors
from app.utils.tenant_urls import tenant_base_url

logger = logging.getLogger(__name__)

# Static, in-code canned templates surfaced via GET /api/invoices/chat/templates
# (not config, not secrets). The endpoint is the source of truth.
CHAT_TEMPLATES: list[dict] = [
    {
        "key": "missing_po",
        "label": "Missing PO number",
        "body": (
            "We're unable to match this invoice to a purchase order. "
            "Could you provide the PO number?"
        ),
    },
    {
        "key": "amount_mismatch",
        "label": "Amount mismatch",
        "body": (
            "The invoice total doesn't match our records. "
            "Could you confirm the amount and send a corrected copy if needed?"
        ),
    },
    {
        "key": "payment_status",
        "label": "Payment status",
        "body": (
            "Your invoice is approved and scheduled for payment. We'll notify you once it's paid."
        ),
    },
]

_TEMPLATE_KEYS = {t["key"] for t in CHAT_TEMPLATES}


def chat_enabled(org: Organization | None) -> bool:
    """Org feature-flag read (off-safe default True, local-first).

    Follows the ``invoice_warnings`` / ``po_matching.require_inspection``
    precedent: ``(org.settings or {}).get("supplier_chat", {}).get("enabled", True)``.
    Default True so the feature works out of the box on a fresh local tenant; an
    org can opt out.
    """
    settings_dict = (getattr(org, "settings", None) or {}) if org is not None else {}
    return bool((settings_dict.get("supplier_chat") or {}).get("enabled", True))


def attachment_url(attachment: dict, *, invoice_id: uuid.UUID, surface: str) -> str:
    """The download URL for a stored attachment, built for the surface READING it.

    A message is read on both surfaces — the AP invoice modal and the supplier
    portal — but each authenticates a different principal against a different
    route, so a URL stamped by whichever surface POSTED the attachment is the
    wrong one half the time: an employee can't use the portal route (it wants a
    vendor JWT) and a vendor can't use the AP one. So the persisted
    ``file_url`` is not echoed; the URL is rebuilt from ``file_key`` on read.
    The stored value is the fallback only for a legacy row with no key.
    """
    key = attachment.get("file_key")
    if not key:
        return attachment.get("file_url", "")
    if surface == "portal":
        return f"/api/portal/invoices/{invoice_id}/chat/file/{key}"
    return f"/api/invoices/{invoice_id}/chat/file/{key}"


def is_valid_template_key(key: str | None) -> bool:
    return key is None or key in _TEMPLATE_KEYS


async def get_or_create_thread(db: AsyncSession, invoice: Invoice) -> SupplierChatThread:
    """Return the invoice's chat thread, creating it (flushed) on first post.

    The ``uq_supplier_chat_thread_invoice`` unique index guarantees at most one
    thread per invoice. Runs inside the caller's tenant txn.
    """
    thread = (
        await db.execute(
            select(SupplierChatThread).where(SupplierChatThread.invoice_id == invoice.id)
        )
    ).scalar_one_or_none()
    if thread is not None:
        return thread

    thread = SupplierChatThread(
        invoice_id=invoice.id,
        status=ChatThreadStatus.open,
        organization_id=invoice.organization_id,
        entity_id=invoice.entity_id,
    )
    db.add(thread)
    await db.flush()
    return thread


async def get_thread(db: AsyncSession, invoice_id: uuid.UUID) -> SupplierChatThread | None:
    return (
        await db.execute(
            select(SupplierChatThread).where(SupplierChatThread.invoice_id == invoice_id)
        )
    ).scalar_one_or_none()


async def list_messages(db: AsyncSession, thread_id: uuid.UUID) -> list[SupplierChatMessage]:
    return list(
        (
            await db.execute(
                select(SupplierChatMessage)
                .where(SupplierChatMessage.thread_id == thread_id)
                .order_by(SupplierChatMessage.created_at)
            )
        )
        .scalars()
        .all()
    )


# ---------------------------------------------------------------------------
# Which messages a supplier may read
# ---------------------------------------------------------------------------

#: Audit actions whose ``details.vendor_id`` is the vendor the invoice was
#: linked to from then on: the supplier portal's own doors, and the AI read,
#: which matches the vendor again. An edit records a link change as
#: ``details.changes.vendor_id`` instead, whatever its action.
_VENDOR_STATING_ACTIONS = (
    "invoice.submitted_by_vendor",
    "invoice.resubmitted_by_vendor",
    "invoice.created_from_po",
    "invoice.extraction_completed",
    "invoice.auto_approved",
)


def _uuid_or_none(value: object) -> uuid.UUID | None:
    try:
        return uuid.UUID(str(value))
    except ValueError:
        return None


async def _vendor_history(
    db: AsyncSession, invoice: Invoice
) -> list[tuple[datetime, uuid.UUID | None, uuid.UUID | None]]:
    """``(when, vendor before, vendor from then on)`` for each time the
    invoice's trail names its vendor. "Before" is ``None`` where the row does
    not say."""
    change = AuditLog.details["changes"]["vendor_id"]
    rows = await db.execute(
        select(AuditLog.created_at, AuditLog.action, AuditLog.details).where(
            AuditLog.correlation_id == invoice.correlation_id,  # indexed
            AuditLog.entity_type == "invoice",
            AuditLog.entity_id == invoice.id,
            or_(change.is_not(None), AuditLog.action.in_(_VENDOR_STATING_ACTIONS)),
        )
    )
    history = []
    for at, action, details in rows.all():
        changed = (details.get("changes") or {}).get("vendor_id")
        if changed:
            history.append((at, _uuid_or_none(changed["old"]), _uuid_or_none(changed["new"])))
        elif action in _VENDOR_STATING_ACTIONS and details.get("vendor_id"):
            history.append((at, None, _uuid_or_none(details["vendor_id"])))
    return history


def _vendor_at(
    history: list[tuple[datetime, uuid.UUID | None, uuid.UUID | None]], when: datetime
) -> uuid.UUID | None:
    """The vendor ``history`` (oldest first) has the invoice linked to at
    ``when``; ``None`` when it was linked to none, or nothing says."""
    vendor_id = None
    for n, (at, before, after) in enumerate(history):
        if at > when:
            return before if n == 0 else vendor_id
        vendor_id = after
    return vendor_id


async def list_supplier_messages(
    db: AsyncSession, invoice: Invoice, thread: SupplierChatThread, vendor_id: uuid.UUID
) -> list[SupplierChatMessage]:
    """The thread's messages the supplier ``vendor_id`` may read (decisions
    §1024).

    A thread belongs to its invoice, and AP can correct the invoice's vendor
    after chatting with the wrong one. A message belongs to the supplier it was
    exchanged with, so what an earlier supplier wrote, and what AP wrote while
    the invoice was linked to them, is not the next one's to read.

    A supplier's own message is placed by its author's login (a merge moves
    logins to the survivor), an AP message by the vendor the invoice was linked
    to when it was posted: read from the trail, and from the supplier messages
    around it. One posted while no vendor was linked was meant for whoever
    turned out to be the supplier, and is shown.
    """
    messages = await list_messages(db, thread.id)
    authors = {m.author_user_id for m in messages if m.author_role == ChatAuthorRole.supplier}
    if not messages:
        return []
    login_vendor: dict[uuid.UUID, uuid.UUID] = {}
    if authors:
        login_vendor = dict(
            (
                await db.execute(
                    select(VendorUser.id, VendorUser.vendor_id).where(VendorUser.id.in_(authors))
                )
            ).all()
        )

    def written_by(message: SupplierChatMessage) -> uuid.UUID | None:
        if message.author_role != ChatAuthorRole.supplier:
            return None
        return login_vendor.get(message.author_user_id)

    history = await _vendor_history(db, invoice)
    history += [(m.created_at, v, v) for m in messages if (v := written_by(m)) is not None]
    history.sort(key=lambda entry: entry[0])

    owners = [written_by(m) or _vendor_at(history, m.created_at) for m in messages]
    mine: set[uuid.UUID | None] = {None, vendor_id}
    for other in set(owners) - mine:
        # A record since merged into this supplier's is the same supplier.
        if vendor_id in await with_merge_survivors(db, invoice.organization_id, [other]):
            mine.add(other)
    return [m for m, owner in zip(messages, owners, strict=True) if owner in mine]


# ---------------------------------------------------------------------------
# Notifications + supplier email
# ---------------------------------------------------------------------------


def _invoice_ctx(invoice: Invoice, *, note: str | None = None) -> InvoiceContext:
    """Build the PII-free notification context for a chat message."""
    return InvoiceContext(
        invoice_number=invoice.invoice_number or str(invoice.id),
        vendor_name=invoice.vendor_name or "",
        note=note,
    )


async def notify_supplier_post(
    db: AsyncSession,
    *,
    invoice: Invoice,
) -> None:
    """A supplier posted (portal) — notify the org's AP managers.

    ``notify_event`` is gated internally by ``settings.notifications_enabled``
    and only ever reaches control-plane Users (never a VendorUser). Called
    before the caller's commit so the in-app rows ride the same tenant txn.
    """
    recipients = await resolve_role_user_ids(invoice.organization_id, "ap_manager")
    await notify_event(
        db,
        correlation_id=invoice.correlation_id,
        organization_id=invoice.organization_id,
        event_type=EVENT_CHAT_MESSAGE,
        entity_id=invoice.id,
        recipient_user_ids=recipients,
        invoice_ctx=_invoice_ctx(invoice, note="from supplier"),
        actor_id=None,
    )


async def notify_ap_mentions(
    db: AsyncSession,
    *,
    invoice: Invoice,
    mention_user_ids: list[uuid.UUID],
    actor_id: uuid.UUID | None,
) -> None:
    """An AP user posted — notify the mentioned teammates (poster excluded)."""
    recipients = [uid for uid in mention_user_ids if uid != actor_id]
    if not recipients:
        return
    await notify_event(
        db,
        correlation_id=invoice.correlation_id,
        organization_id=invoice.organization_id,
        event_type=EVENT_CHAT_MESSAGE,
        entity_id=invoice.id,
        recipient_user_ids=recipients,
        invoice_ctx=_invoice_ctx(invoice, note="you were mentioned"),
        actor_id=actor_id,
    )


#: The query parameter the supplier portal's invoice list reads to open one
#: invoice's conversation (``frontend/src/routes/portal/invoices/+page.svelte``,
#: ``CHAT_LINK_PARAM``). ``tests/test_supplier_chat.py`` pins the two together.
PORTAL_CHAT_PARAM = "chat"


def portal_chat_path(invoice_id: uuid.UUID) -> str:
    """The portal page that opens ``invoice_id``'s conversation.

    A query on the real invoice list, not a path of its own: the conversation
    is an inline panel on ``/portal/invoices``, and the portal is a static app
    with no page at ``/portal/invoices/<id>/chat`` (the link that used to be
    sent here 404ed). Signed out, the portal's auth wall carries it through
    sign-in as ``?next=``."""
    return f"/portal/invoices?{PORTAL_CHAT_PARAM}={invoice_id}"


async def notify_supplier_of_ap_message(
    db: AsyncSession,
    *,
    org: Organization,
    invoice: Invoice,
    vendor: Vendor | None,
) -> None:
    """Send the supplier a direct, best-effort email with a portal chat link
    when an AP user posts.

    Modeled on ``card_issuance._send_vendor_card_email``. Skips silently when
    there's no vendor email or no tenant URL template. PII-free subject/body
    (invoice number + vendor name only — never the message text). This direct
    path is NOT auto-gated, so we check ``notifications_enabled`` ourselves.
    """
    if not settings.notifications_enabled:
        return
    if vendor is None or not vendor.email:
        return

    base = tenant_base_url(org.slug, org.settings)
    if not base:
        return
    link = f"{base}{portal_chat_path(invoice.id)}"

    # Filtered, with the workspace's address beside it: the supplier is
    # outside that workspace (decisions §809). The invoice number is typed text
    # too (§882).
    from app.services.email_text import (
        org_name_for_email,
        reference_for_email,
        vendor_name_for_email,
        workspace_label_for_email,
    )

    org_name = workspace_label_for_email(org_name_for_email(org), base)
    vendor_name = vendor_name_for_email(vendor.name, fallback="there")
    inv_ref = reference_for_email(invoice.invoice_number or invoice.id)

    # The direct portal-link email targets the Vendor's generic contact address
    # (not an identified VendorUser), so there's no per-user locale to read here
    # — copy renders in English (the catalogue default). Routing it through the
    # catalogue keeps the wording consistent with the localized notification
    # path and makes a future per-vendor locale a one-line change. The deep link
    # (`link`) and org name stay locale-independent (placeholder-interpolated).
    from app.services.branding import get_brand_context
    from app.services.email_adapters import EmailMessage, get_email_adapter, translate

    subject = translate("chat.portal_link.subject", None, org=org_name, ref=inv_ref)
    greeting = translate("chat.portal_link.greeting", None, name=vendor_name)
    line = translate("chat.portal_link.body", None, org=org_name, ref=inv_ref)
    cta = translate("chat.portal_link.cta", None)
    body_text = f"{greeting}\n\n{line}\n\n{cta}\n  {link}\n"
    from app.services.email_adapters.layout import email_button, email_paragraph

    brand = get_brand_context(org.settings)
    # Escaped by the layout blocks: the org and vendor names are free text.
    body_html = (
        email_paragraph(greeting)
        + email_paragraph(line)
        + email_button(link, cta.rstrip(":").strip(), brand)
    )

    try:
        adapter = get_email_adapter()
        await adapter.send(
            EmailMessage(
                to=vendor.email,
                subject=subject,
                body_text=body_text,
                body_html=body_html,
                brand=brand,
            )
        )
    except Exception as exc:  # noqa: BLE001
        # PII rule: log invoice id + error only — never the vendor email.
        logger.warning(
            "[supplier_chat] supplier email send failed for invoice %s: %s",
            invoice.id,
            exc,
        )

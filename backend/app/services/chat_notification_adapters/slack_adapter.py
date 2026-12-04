"""Slack chat-notification adapter — posts to an incoming-webhook URL.

Slack incoming webhooks accept a JSON body of the shape
``{"text": "...", "blocks": [...]}``. We send a short ``text`` fallback plus a
single ``section`` block with the (PII-free) details and an optional link.

The webhook URL is a per-org value carried on
``Organization.settings.chat_notifications.webhook_url``. It is the credential,
so the adapter **fails closed** when it's absent: no-op + a PII-free warning,
never an exception (a chat misconfiguration must not break an invoice
transition). No platform-level hardcoded fallback exists.
"""

from __future__ import annotations

import logging

import httpx

from app.services.chat_notification_adapters.base import ChatMessage, ChatNotificationAdapter
from app.services.chat_notification_adapters.dispatcher import register_chat_notification_adapter

logger = logging.getLogger(__name__)

TIMEOUT = httpx.Timeout(10.0)


@register_chat_notification_adapter("slack")
class SlackChatNotificationAdapter(ChatNotificationAdapter):
    provider_name = "slack"

    def __init__(self, config: dict):
        super().__init__(config)
        self.webhook_url: str = (config or {}).get("webhook_url") or ""

    def build_body(self, message: ChatMessage) -> dict:
        """Shape a ChatMessage into Slack's incoming-webhook JSON body.

        Pure (no network) so tests can assert the exact shape. Read-only: an
        "View invoice" link and no Approve / Reject buttons (decisions §668).
        """
        lines = [f"*Vendor:* {message.vendor_name}", f"*Status:* {message.status}"]
        amount = message.amount_str()
        if amount:
            lines.append(f"*Amount:* {amount}")
        section_text = f"*{message.title}*\n" + "\n".join(lines)
        if message.link:
            section_text += f"\n<{message.link}|View invoice>"

        blocks: list[dict] = [
            {
                "type": "section",
                "text": {"type": "mrkdwn", "text": section_text},
            }
        ]

        return {
            "text": message.title,  # plain fallback (notifications / no-block clients)
            "blocks": blocks,
        }

    async def send(self, message: ChatMessage) -> None:
        if not self.webhook_url:
            # Fail closed — PII-free: event type only, never the webhook URL.
            logger.warning(
                "slack chat-notification: no webhook_url configured — skipping event=%s",
                message.event_type,
            )
            return
        # SSRF guard: the webhook_url is admin-set and posted on every approval
        # event — a per-org host, so `org_host_client` checks it up front and
        # pins the connect (decisions §339). No dev loopback allowance: there is
        # no local Slack to reach.
        from app.utils.url_safety import UnsafeUrlError, org_host_client

        # Built before the client, so nothing can raise between creating it
        # and entering its `async with`.
        body = self.build_body(message)
        try:
            client = await org_host_client(
                self.webhook_url, allow_private=False, timeout=TIMEOUT, follow_redirects=False
            )
        except UnsafeUrlError:
            logger.warning(
                "slack chat-notification: webhook_url is not a public URL — skipping event=%s",
                message.event_type,
            )
            return
        try:
            async with client:
                response = await client.post(self.webhook_url, json=body)
        except UnsafeUrlError:
            logger.warning(
                "slack chat-notification: webhook_url resolved to a non-public address at "
                "connect — skipping event=%s",
                message.event_type,
            )
            return
        response.raise_for_status()

    async def test_connection(self) -> bool:
        return bool(self.webhook_url)

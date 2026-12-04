"""Slack interactive approval — approve / reject from the Slack message buttons.

``POST /api/approvals/slack/interactivity`` — PUBLIC, no JWT.

When an invoice is assigned for review and the org's chat provider is Slack, the
approval message carries Block Kit Approve / Reject buttons (rendered by
``chat_notification_adapters/slack_adapter``). Each button's ``value`` is a
signed, single-use **action token** — the same primitive the email-approval link
uses (:mod:`app.services.email_action_token`), bound to the ``slack`` channel and
to the intended approver. The token IS the credential; there is no JWT, no
session, so this endpoint is public-by-design and lives in ``ALTERNATE_AUTH``.

Two gates, layered, both fail closed:

1. **Slack request signature** — Slack signs every interactivity POST as
   ``X-Slack-Signature: v0=<hmac-sha256 over "v0:{X-Slack-Request-Timestamp}:{raw_body}">``
   with the app's *signing secret* (``FEOH_SLACK_SIGNING_SECRET``). We verify it
   with the shared constant-time HMAC helper and reject stale timestamps
   (> ``slack_request_max_age_seconds``) to stop replay of a captured POST. No
   secret configured → the feature is OFF and every request is rejected.
2. **Action token** — verified exactly like the email-confirm path (HMAC +
   expiry + ``slack`` channel + single-use consume of the button pair in Redis),
   then an Approve runs through the *normal* :mod:`app.services.review` path as
   the named reviewer, so segregation of duties, the approval thresholds, the
   CFO gate, the immutable audit row, and the approval digital signature all
   apply exactly as if they had logged in. A Reject answers with the reason page
   instead: a rejection needs the reviewer's reason (decisions §668).

A request we cannot attribute to a real button (bad signature, unparseable
payload, unverifiable token, unknown tenant) gets one opaque ``200`` ack —
never a 4xx — so a probe can't enumerate tenants, invoices, or which
secret/token shapes are accepted. A genuinely signed token gets an honest
ephemeral reply with a link to the invoice, including when nothing was
recorded and why (:mod:`app.api.chat_approval_actions`). Best-effort: it never
crashes.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import logging
import time

from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.chat_approval_actions import ChatReply, expired_reply, run_chat_action
from app.config import settings
from app.database import get_control_db
from app.services.email_action_token import CHANNEL_SLACK, verify_action_token
from app.services.webhook_security import constant_time_str_equal
from app.utils.body_limits import read_body_capped

logger = logging.getLogger(__name__)

public_router = APIRouter(prefix="/approvals/slack", tags=["slack-approval"])

# Hard cap on the interactivity body before buffering (memory-exhaustion guard on
# a public route). Slack interactive payloads are a few KB at most.
_MAX_BODY_BYTES = 256 * 1024


#: The one answer to a request we cannot attribute to a real button: a bad or
#: missing Slack signature, an unparseable payload, a token that does not
#: verify, an unknown tenant. Identical on every such path so it enumerates
#: nothing, and true on every one of them.
OPAQUE_ACK_TEXT = "Nothing was recorded. Sign in to the app to review the invoice."


def _ack(message: str = OPAQUE_ACK_TEXT) -> JSONResponse:
    """A Slack ephemeral reply: only the person who clicked sees it."""
    return JSONResponse({"response_type": "ephemeral", "text": message})


def _slack_escape(text: str) -> str:
    """Slack mrkdwn treats ``&``, ``<`` and ``>`` as control characters."""
    return text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def _reply(reply: ChatReply) -> JSONResponse:
    """An honest answer to a signed click, with its link as Slack mrkdwn."""
    text = _slack_escape(reply.text)
    if reply.link:
        text = f"{text} <{reply.link}|{_slack_escape(reply.link_label)}>"
    return _ack(text)


def _verify_slack_signature(headers: dict, raw_body: bytes) -> bool:
    """Verify Slack's `v0=` request signature and reject stale timestamps.

    Slack signs ``v0:{timestamp}:{raw_body}`` with the app signing secret. We
    rebuild that base string and compare via the shared constant-time HMAC
    helper. Fail closed: no secret, no/garbled headers, or a timestamp outside
    the replay window all return False. Never raises.
    """
    secret = settings.slack_signing_secret
    if not secret:
        return False
    lower = {k.lower(): v for k, v in headers.items()}
    timestamp = lower.get("x-slack-request-timestamp")
    signature = lower.get("x-slack-signature")
    if not timestamp or not signature:
        return False
    # Replay guard — reject a captured POST replayed outside the window.
    try:
        ts = int(timestamp)
    except (TypeError, ValueError):
        return False
    if abs(time.time() - ts) > settings.slack_request_max_age_seconds:
        return False
    # Slack signatures are `v0=<hex>`; isolate the hex digest.
    if not signature.startswith("v0="):
        return False
    provided_hex = signature[len("v0=") :]
    basestring = b"v0:" + timestamp.encode("utf-8") + b":" + raw_body
    try:
        expected = hmac.new(secret.encode("utf-8"), basestring, hashlib.sha256).hexdigest()
    except Exception:  # noqa: BLE001 — malformed input must fail closed
        return False
    return constant_time_str_equal(expected, provided_hex)


def _extract_token(payload: dict) -> str | None:
    """Pull the action token from the first actions[].value in the payload.

    Slack's interactive `block_actions` payload carries the clicked button under
    ``actions``; the button ``value`` is our signed action token. Returns None on
    any shape mismatch (the verify step then rejects)."""
    actions = payload.get("actions")
    if not isinstance(actions, list) or not actions:
        return None
    first = actions[0]
    if not isinstance(first, dict):
        return None
    value = first.get("value")
    return value if isinstance(value, str) and value else None


@public_router.post("/interactivity")
async def slack_interactivity(
    request: Request,
    ctrl_db: AsyncSession = Depends(get_control_db),
) -> JSONResponse:
    """Handle a Slack Approve/Reject button click.

    PUBLIC-BY-DESIGN, no JWT — the Slack signature + the action token are the
    gates. Anything not attributable to a real button gets the opaque 200 ack;
    a genuinely signed token gets an honest reply with a link to the invoice
    (:mod:`app.api.chat_approval_actions`). ``get_control_db`` is a plain DB session, not an
    auth dependency (keeps the route in ``ALTERNATE_AUTH``); the tenant comes
    from the action token, never a header.
    """
    # Bound the body before buffering (public route).
    raw_body = await read_body_capped(request, _MAX_BODY_BYTES, label="slack interactivity")
    if raw_body is None:
        return _ack()

    # 1. Slack request signature (constant-time HMAC + replay window). Fail
    #    closed when no secret is set (feature off).
    if not _verify_slack_signature(dict(request.headers), raw_body):
        logger.warning("slack interactivity signature rejected")
        return _ack()

    # 2. Parse the form-encoded `payload=<json>` interactive envelope.
    try:
        form = await request.form()
        payload_raw = form.get("payload")
        if not isinstance(payload_raw, str):
            return _ack()
        payload = json.loads(payload_raw)
    except Exception:  # noqa: BLE001 — unparseable payload → opaque ack
        logger.warning("slack interactivity rejected: unparseable payload")
        return _ack()

    token = _extract_token(payload)

    # 3. Verify the action token (HMAC + expiry + slack-channel binding). The
    #    email link's signing key is reused; the channel keeps the surfaces'
    #    tokens non-interchangeable. Only a token refused here is looked at
    #    again, and only to say it has expired.
    decoded = verify_action_token(
        token, settings.email_action_signing_key, expected_channel=CHANNEL_SLACK
    )
    if decoded is None:
        reply = await expired_reply(ctrl_db, token, channel=CHANNEL_SLACK)
    else:
        reply = await run_chat_action(ctrl_db, decoded, channel=CHANNEL_SLACK)
    return _ack() if reply is None else _reply(reply)

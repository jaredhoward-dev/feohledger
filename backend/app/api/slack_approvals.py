"""Slack interactivity: the answer to a button on an approval message.

``POST /api/approvals/slack/interactivity`` — PUBLIC, no JWT.

Approval messages posted to Slack once carried Approve / Reject buttons whose
``value`` was a signed action token (:mod:`app.services.email_action_token`,
``slack`` channel) naming the reviewer. A chat click acts only for the person
who clicked, and a Slack click cannot be tied to a signed-in reviewer, so no
click decides any more (decisions §668): new posts carry an "Open invoice"
link only, and this endpoint answers the buttons on messages already posted.

Two gates, layered, both fail closed:

1. **Slack request signature** — Slack signs every interactivity POST as
   ``X-Slack-Signature: v0=<hmac-sha256 over "v0:{X-Slack-Request-Timestamp}:{raw_body}">``
   with the app's *signing secret* (``FEOH_SLACK_SIGNING_SECRET``). We verify it
   with the shared constant-time HMAC helper and reject stale timestamps
   (> ``slack_request_max_age_seconds``). No secret configured → every request
   gets the opaque ack.
2. **Action token** — HMAC + ``slack`` channel (expiry aside). Only a genuinely
   signed token gets the honest reply: nothing was recorded, open the invoice
   in the app (:mod:`app.api.chat_approval_actions`).

A request we cannot attribute to a real button (bad signature, unparseable
payload, unverifiable token, unknown tenant) gets one opaque ``200`` ack —
never a 4xx — so a probe can't enumerate tenants, invoices, or which
secret/token shapes are accepted. Every reply is ephemeral (the clicker only)
and carries no token. Best-effort: it never crashes.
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

from app.api.chat_approval_actions import ChatReply, chat_click_reply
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
    """Answer a click on a Slack approval-message button. Nothing is decided.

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

    # 3. Verify the action token (HMAC + slack-channel binding). Expiry is
    #    ignored only because nothing is decided here: a genuinely signed token,
    #    expired or not, gets the honest in-app answer (decisions §668).
    decoded = verify_action_token(
        _extract_token(payload),
        settings.email_action_signing_key,
        expected_channel=CHANNEL_SLACK,
        ignore_expiry=True,
    )
    reply = await chat_click_reply(ctrl_db, decoded, channel=CHANNEL_SLACK)
    return _ack() if reply is None else _reply(reply)

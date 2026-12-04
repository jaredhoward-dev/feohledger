"""Microsoft Teams interactivity: the answer to an approval card's action.

``POST /api/approvals/teams/interactivity`` — PUBLIC, no JWT.

Approval cards posted to Teams once carried Approve / Reject ``HttpPOST``
actions whose body held a signed action token
(:mod:`app.services.email_action_token`, ``teams`` channel) naming the
reviewer. That body is the one we signed when the card was posted, so it says
nothing about who clicked, and a chat click acts only for the person who
clicked. So no click decides any more (decisions §668): new cards carry an
"Open invoice" link only, and this endpoint answers the actions on cards
already posted.

Two gates, layered, both fail closed (the same posture as the Slack path):

1. **Teams request signature** — ``base64(hmac-sha256(base64decode(security
   token), raw_body))`` over the *raw* bytes, compared constant-time by the
   shared :mod:`app.services.teams_signature` primitive. It arrives on
   ``Authorization: HMAC <digest>`` from a Teams **Outgoing Webhook**, or on
   ``X-Feoh-Card-Signature`` from an approval card's own ``HttpPOST`` action.
   When Teams includes an ``X-Teams-Request-Timestamp`` header we also reject
   stale timestamps (> ``teams_request_max_age_seconds``). No secret configured
   → every request gets the opaque ack.
2. **Action token** — HMAC + ``teams`` channel (expiry aside). Only a genuinely
   signed token gets the honest reply: nothing was recorded, open the invoice
   in the app (:mod:`app.api.chat_approval_actions`).

A request we cannot attribute to a real card action (bad signature,
unparseable payload, unverifiable token, unknown tenant) gets one opaque
``200`` ack — never a 4xx — so a probe can't enumerate tenants, invoices, or
which secret/token shapes are accepted. A Teams reply is posted into the
conversation, visible to everyone in it, so it carries the in-app invoice link
(sign-in required) and never a token. Best-effort: it never crashes.
"""

from __future__ import annotations

import json
import logging
import time

from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.chat_approval_actions import ChatReply, chat_click_reply
from app.config import settings
from app.database import get_control_db
from app.services.email_action_token import CHANNEL_TEAMS, verify_action_token
from app.services.teams_signature import CARD_SIGNATURE_HEADER, verify_body
from app.utils.body_limits import read_body_capped

logger = logging.getLogger(__name__)

public_router = APIRouter(prefix="/approvals/teams", tags=["teams-approval"])

# Hard cap on the interactivity body before buffering (memory-exhaustion guard on
# a public route). Teams Activity payloads are a few KB at most.
_MAX_BODY_BYTES = 256 * 1024


#: The one answer to a request we cannot attribute to a real card action: a
#: bad or missing signature, an unparseable payload, a token that does not
#: verify, an unknown tenant. Identical on every such path so it enumerates
#: nothing, and true on every one of them.
OPAQUE_ACK_TEXT = "Nothing was recorded. Sign in to the app to review the invoice."


def _ack(message: str = OPAQUE_ACK_TEXT) -> JSONResponse:
    """A Teams message Activity carrying ``message``."""
    return JSONResponse({"type": "message", "text": message})


def _md_escape(text: str) -> str:
    """Keep free text (an invoice number) from opening Teams markdown."""
    return "".join(f"\\{c}" if c in "\\[]()*_`" else c for c in text)


def _reply(reply: ChatReply) -> JSONResponse:
    """An honest answer to a signed action, with its link as Teams markdown."""
    text = _md_escape(reply.text)
    if reply.link:
        text = f"{text} [{_md_escape(reply.link_label)}]({reply.link})"
    return _ack(text)


def _signature_candidates(lower_headers: dict) -> list[str]:
    """Every base64 digest the request offers, in preference order.

    Two wirings reach this endpoint and they differ only in where the digest sits:

    * a Teams **Outgoing Webhook** sends ``Authorization: HMAC <base64-digest>``;
    * the **approval card**'s ``HttpPOST`` action carries the same digest on
      ``X-Feoh-Card-Signature``, because Teams may replace an actionable
      message's ``Authorization`` header with its own bearer token (the acting
      user's identity) — which would otherwise strip the only proof we have.

    Collecting *candidates* rather than picking one is deliberate: a proxy may
    fold duplicate ``Authorization`` headers into one comma-joined value, so a
    first-match-wins read could hand the verifier a mangled string and never
    reach the card header behind it. A base64 digest never contains a comma, so
    splitting on it is safe. Offering several candidates weakens nothing — each
    must independently reproduce the HMAC of the exact body, which is impossible
    without the security token.
    """
    candidates: list[str] = []
    for part in (lower_headers.get("authorization") or "").split(","):
        part = part.strip()
        if part.startswith("HMAC "):
            value = part[len("HMAC ") :].strip()
            if value:
                candidates.append(value)
    card_sig = (lower_headers.get(CARD_SIGNATURE_HEADER) or "").strip()
    if card_sig:
        candidates.append(card_sig)
    return candidates


def _verify_teams_signature(headers: dict, raw_body: bytes) -> bool:
    """Verify the Teams HMAC over the raw body and reject stale timestamps.

    The digest itself is derived by the shared :mod:`app.services.teams_signature`
    primitive — the same function that signs the outbound card's action body — so
    the two ends of the round-trip cannot drift apart. Fail closed: no secret, no
    recognised signature header, or a timestamp outside the replay window all
    return False. Never raises.

    A request may offer the digest on more than one header; each candidate is
    checked independently and any one of them verifying is enough. That is not a
    weaker gate — every candidate must reproduce the HMAC of the exact body — but
    it is a more robust one, because stopping at the first candidate lets a
    mangled ``Authorization`` value mask a perfectly good card signature behind it.
    """
    lower = {k.lower(): v for k, v in headers.items()}

    # Optional replay guard — Teams does not always send a timestamp; only enforce
    # the window when the header is present (the jti + state machine still bound
    # replay either way). The card's own actions deliberately do NOT carry one:
    # it is stamped at render time, so a 5-minute window would kill the buttons
    # five minutes after the card is posted.
    timestamp = lower.get("x-teams-request-timestamp")
    if timestamp is not None:
        try:
            ts = int(timestamp)
        except (TypeError, ValueError):
            return False
        if abs(time.time() - ts) > settings.teams_request_max_age_seconds:
            return False

    return any(
        verify_body(settings.teams_security_token, raw_body, candidate)
        for candidate in _signature_candidates(lower)
    )


def _extract_token(payload: dict) -> str | None:
    """Pull the action token from a Teams Outgoing-Webhook Activity payload.

    The approval card's Action.Http button posts the token back on the Activity's
    ``value`` object (``value.token``). Some configurations instead echo it as the
    Activity ``text``; we accept either. Returns None on any shape mismatch (the
    verify step then rejects)."""
    value = payload.get("value")
    if isinstance(value, dict):
        token = value.get("token")
        if isinstance(token, str) and token:
            return token
    text = payload.get("text")
    if isinstance(text, str) and text.strip():
        return text.strip()
    return None


@public_router.post("/interactivity")
async def teams_interactivity(
    request: Request,
    ctrl_db: AsyncSession = Depends(get_control_db),
) -> JSONResponse:
    """Answer an action on a Teams approval card. Nothing is decided.

    PUBLIC-BY-DESIGN, no JWT — the Teams HMAC + the action token are the gates.
    Anything not attributable to a real action gets the opaque 200 ack; a
    genuinely signed token gets an honest reply with a link to the invoice
    (:mod:`app.api.chat_approval_actions`). ``get_control_db`` is a plain DB session, not an auth
    dependency (keeps the route in ``ALTERNATE_AUTH``); the tenant comes from the
    action token, never a header.
    """
    # Bound the body before buffering (public route).
    raw_body = await read_body_capped(request, _MAX_BODY_BYTES, label="teams interactivity")
    if raw_body is None:
        return _ack()

    # 1. Teams request signature (constant-time HMAC + optional replay window).
    #    Fail closed when no secret is set (feature off).
    if not _verify_teams_signature(dict(request.headers), raw_body):
        logger.warning("teams interactivity signature rejected")
        return _ack()

    # 2. Parse the JSON Activity envelope.
    try:
        payload = json.loads(raw_body)
        if not isinstance(payload, dict):
            return _ack()
    except Exception:  # noqa: BLE001 — unparseable payload → opaque ack
        logger.warning("teams interactivity rejected: unparseable payload")
        return _ack()

    # 3. Verify the action token (HMAC + teams-channel binding). Expiry is
    #    ignored only because nothing is decided here: a genuinely signed token,
    #    expired or not, gets the honest in-app answer (decisions §668).
    decoded = verify_action_token(
        _extract_token(payload),
        settings.email_action_signing_key,
        expected_channel=CHANNEL_TEAMS,
        ignore_expiry=True,
    )
    reply = await chat_click_reply(ctrl_db, decoded, channel=CHANNEL_TEAMS)
    return _ack() if reply is None else _reply(reply)

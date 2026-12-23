"""What became of an email we sent: Amazon SES bounce and complaint events.

``POST /api/email-events/ses`` — PUBLIC, no JWT. Called by an Amazon EventBridge
API destination, which sends a header value we chose with every delivery
(decisions §880). It does not sign the body, so dedupe by the event id and the
stored message id (``services/email_delivery_events``) are what bound a replay.

* The key is checked before the body is read. No key configured is off: every
  delivery is refused.
* Every refusal, and every event there is nothing to do about, is a bodyless 204.
* A failure of ours, and a bounce that beat its own message id into the
  database, is a bodyless 503 with the claim released: EventBridge retries 5xx
  for up to 24 hours. Only a caller holding the key can see one.
* No subscription handshake and no URL taken from a request, so nothing here
  makes an outbound call.
"""

from __future__ import annotations

import asyncio
import logging

from fastapi import APIRouter, Request, Response, status

from app.config import settings
from app.services.email_delivery_events import Outcome, apply_undelivered, parse_ses_event
from app.services.webhook_security import (
    is_event_already_processed,
    release_event_claim,
    verify_shared_header_token,
)
from app.utils.body_limits import read_body_capped

logger = logging.getLogger(__name__)

public_router = APIRouter(prefix="/email-events", tags=["email-events"])

KEY_HEADER = "X-Feoh-Email-Events-Key"
#: A transformed event is a few hundred bytes; one sent whole also carries the
#: message's headers and the recipient's mail server's answer.
_MAX_BODY_BYTES = 256 * 1024
_DEDUP_PROVIDER = "ses_events"
#: EventBridge gives up on a delivery after 5 seconds and sends it again. We
#: answer first, so a slow attempt has released its claim before the next.
_APPLY_TIMEOUT_SECONDS = 4
_RETRY_AFTER_SECONDS = "60"


def _silent() -> Response:
    return Response(status_code=status.HTTP_204_NO_CONTENT)


def _redeliver() -> Response:
    return Response(
        status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
        headers={"Retry-After": _RETRY_AFTER_SECONDS},
    )


@public_router.post("/ses", status_code=status.HTTP_204_NO_CONTENT)
async def ses_event_webhook(request: Request) -> Response:
    """Take one SES sending event from EventBridge."""
    if not verify_shared_header_token(settings.ses_events_secret, request.headers.get(KEY_HEADER)):
        logger.warning("SES events rejected: no key configured, or not this one")
        return _silent()
    body = await read_body_capped(request, _MAX_BODY_BYTES, label="SES events")
    if body is None:
        return _silent()
    event = parse_ses_event(body)
    if event is None:
        return _silent()

    try:
        async with asyncio.timeout(_APPLY_TIMEOUT_SECONDS):
            if await is_event_already_processed(_DEDUP_PROVIDER, event.event_id):
                return _silent()
            outcome = await apply_undelivered(event)
    except Exception as exc:  # noqa: BLE001 — ours, not a decision about the event: ask again
        # Class name only: a database error can quote the row.
        logger.error(
            "SES event not applied for request=%s: %s", event.request_id, type(exc).__name__
        )
        await release_event_claim(_DEDUP_PROVIDER, event.event_id)
        return _redeliver()
    if outcome is Outcome.NOT_RECORDED_YET:
        await release_event_claim(_DEDUP_PROVIDER, event.event_id)
        return _redeliver()
    return _silent()

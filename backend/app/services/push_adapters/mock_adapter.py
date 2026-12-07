"""Mock push adapter — the local-first default.

No network, no push credential. Records what it would have sent (a
process-wide list tests assert against) and logs a one-line summary with the
event type only — never the device token.
"""

from __future__ import annotations

import logging
from collections import deque

from app.services.push_adapters.base import PushAdapter, PushMessage, PushResult
from app.services.push_adapters.dispatcher import register_push_adapter

logger = logging.getLogger(__name__)

#: Process-wide capture of what the mock adapter "sent", bounded so a long
#: `pnpm dev` session does not grow it forever. Tests clear it.
SENT: deque[PushMessage] = deque(maxlen=500)


@register_push_adapter("mock")
class MockPushAdapter(PushAdapter):
    provider_name = "mock"

    async def send(self, message: PushMessage) -> PushResult:
        SENT.append(message)
        logger.info(
            "PUSH (mock adapter — not actually sent) event=%s platform=%s",
            message.event_type,
            message.platform,
        )
        return PushResult(delivered=True)

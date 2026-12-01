"""The one SQS batch loop the three Lambda workers share.

``extraction_lambda``, ``erp_lambda`` and ``audit_lambda`` each turn an SQS
event into calls to their own ``_process_message`` coroutine. They used to do it
with ``asyncio.get_event_loop().run_until_complete(...)``, which on Python 3.14
(the worker image is ``python:3.14-slim``) raises ``RuntimeError: There is no
current event loop`` — 3.14 no longer creates a loop implicitly in the main
thread. Every message on every queue failed, and the unit tests missed it
because they patched ``get_event_loop``.

**Why one persistent loop, not ``asyncio.run`` per batch.** The handlers build
and dispose their database engines per message, so ``asyncio.run`` would suit
*them*; but a warm Lambda container keeps module state between invocations, and
anything a service caches at module scope that binds to the loop it was first
used on (an asyncio connection pool, a lock) breaks with "attached to a
different loop" when ``asyncio.run`` hands the next invocation a new one. One
loop per process, created on first use and reused while it is open, has neither
failure: it is what ``get_event_loop`` used to supply implicitly, now supplied
explicitly.

**Partial batch responses.** A batch is several independent messages. Raising on
the first failure makes SQS redeliver the whole batch, so every message before
it that already committed runs again — for the audit queue that writes the same
append-only audit row twice, and the trail cannot take a row back. With the
event source mapping's ``ReportBatchItemFailures`` enabled, the handler instead
returns ``{"batchItemFailures": [{"itemIdentifier": messageId}, ...]}`` and SQS
redelivers only those. Without that setting, Lambda reads the same return value
as "whole batch succeeded" and deletes the failed messages — an audit event
would be lost. The handler cannot see the mapping's configuration, so the
partial response is opt-in by the deployment, which must enable both together:
``SQS_REPORT_BATCH_ITEM_FAILURES=true`` on the function and
``ReportBatchItemFailures`` on its trigger (``docs/production-deployment.md``).
Unset, the loop keeps the fail-safe behaviour: raise on the first failure, so
the batch is redelivered and nothing is dropped.

Like ``app.tenant_url``, this module must not reach ``app.config`` (no dotenv on
a Lambda path): it imports the standard library only.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
from collections.abc import Awaitable, Callable
from typing import Any

logger = logging.getLogger(__name__)

#: The function environment variable that says the trigger reports per-item
#: failures. Named once so the doc and the code cannot disagree.
PARTIAL_BATCH_ENV_VAR = "SQS_REPORT_BATCH_ITEM_FAILURES"

_TRUE_SPELLINGS = frozenset({"1", "true", "yes", "on"})

_loop: asyncio.AbstractEventLoop | None = None


def worker_event_loop() -> asyncio.AbstractEventLoop:
    """This process's event loop, created on first use and reused while open."""
    global _loop
    if _loop is None or _loop.is_closed():
        _loop = asyncio.new_event_loop()
        asyncio.set_event_loop(_loop)
    return _loop


def partial_batch_enabled(env: dict[str, str] | None = None) -> bool:
    source = os.environ if env is None else env
    return source.get(PARTIAL_BATCH_ENV_VAR, "").strip().lower() in _TRUE_SPELLINGS


def run_sqs_batch(
    event: dict[str, Any],
    process: Callable[[dict], Awaitable[None]],
) -> dict[str, Any]:
    """Run ``process`` once per SQS record, in order, on the worker loop.

    Returns the SQS partial-batch response. With partial responses disabled
    (the default), the first failing record raises instead, so SQS redelivers
    the batch and no message is ever acknowledged without being processed.
    """
    loop = worker_event_loop()
    report_items = partial_batch_enabled()
    failures: list[dict[str, str]] = []
    for record in event.get("Records", []):
        try:
            body = json.loads(record["body"])
            loop.run_until_complete(process(body))
        except Exception:
            message_id = record.get("messageId")
            if not report_items or not message_id:
                # No way to name the failed item (or the trigger would not read
                # it): fail the invocation so the whole batch comes back.
                raise
            # The message id only — the body can carry vendor or payment detail.
            logger.exception("SQS message %s failed; reported for redelivery", message_id)
            failures.append({"itemIdentifier": message_id})
    return {"batchItemFailures": failures}

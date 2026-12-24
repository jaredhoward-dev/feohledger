"""Let the in-process jobs a stopping API holds finish before it exits.

In local dispatch mode the API runs work its requests started but did not wait
for: extractions (`extraction_dispatch`, worker threads), ERP pushes
(`erp_dispatch`) and payment-run ERP sync-backs (`payment_erp_sync`), both tasks
on the app's loop. A process that exits drops what it is running. Until issue
#855 that was every deploy, which stopped the old container with Docker's
default 10 s and nothing waiting.

A deploy now starts the new container beside the old one and only then stops
the old one (deploy/lib.sh `feoh_roll_api`, docs/decisions.md §710), so the
old container can take its time: the lifespan shutdown calls `drain_background_work`
after the sweeps are cancelled (no new work is started) and before the engines
are disposed (the ERP tasks commit through them). One deadline covers all
three. What is still running at it dies with the process, as before, and is
recovered by the existing backstops: an extraction's job is in the tenant
database, so the next container runs it again once its lease runs out, and runs
the ones this container never started at once (`extraction_jobs`, decisions
§953); a push stranded at `sending_to_erp` is re-driven or failed by the ERP
auto-send sweep's second pass where that sweep is enabled (decisions §428); a
payment run's sync-back is retried from the run (`/sync-erp`).
"""

from __future__ import annotations

import asyncio
import logging

logger = logging.getLogger(__name__)

#: How long a graceful shutdown waits for in-process jobs. With uvicorn's
#: 30 s `--timeout-graceful-shutdown` (backend/Dockerfile) and the 10 s of
#: detached / auth-audit flushes after it, it leaves 10 s of the 90 s
#: `stop_grace_period` deploy/compose.prod.yml gives the api for the sweep
#: cancellation and the engine disposal.
BACKGROUND_DRAIN_TIMEOUT_SECONDS = 40.0


async def _wait_tasks(tasks: set[asyncio.Task], timeout: float) -> int:
    """Wait for this loop's unfinished tasks in ``tasks``, including any added
    while waiting; return how many were still running at ``timeout`` (left for
    the process exit to end)."""
    loop = asyncio.get_running_loop()
    deadline = loop.time() + timeout
    while pending := [t for t in list(tasks) if t.get_loop() is loop and not t.done()]:
        remaining = deadline - loop.time()
        if remaining <= 0:
            return len(pending)
        await asyncio.wait(pending, timeout=remaining)
    return 0


async def drain_background_work(*, timeout: float = BACKGROUND_DRAIN_TIMEOUT_SECONDS) -> int:
    """Wait up to ``timeout`` seconds for the in-process jobs; return how many
    were left unfinished. Never raises: a shutdown step that failed would skip
    the flushes after it."""
    from app.services import erp_dispatch, payment_erp_sync
    from app.services.extraction_dispatch import drain_local_jobs

    try:
        extraction, erp, payment_sync = await asyncio.gather(
            drain_local_jobs(timeout=timeout),
            _wait_tasks(erp_dispatch._dispatch_tasks, timeout),
            _wait_tasks(payment_erp_sync._dispatch_tasks, timeout),
        )
    except Exception as exc:
        logger.error("Shutdown: the background-work drain failed: %s", type(exc).__name__)
        return 0
    left = extraction + erp + payment_sync
    if left:
        logger.warning(
            "Shutdown: %d in-process job(s) still running after %.0f s "
            "(extraction %d, ERP push %d, payment sync-back %d); they end with the "
            "process and are recovered by their backstops",
            left,
            timeout,
            extraction,
            erp,
            payment_sync,
        )
    return left

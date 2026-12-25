"""Hand waiting extraction jobs to this process's workers (decisions §953).

A dispatch tells its own process about its job at once. This sweep finds the
jobs nobody holds: written by a container that stopped before it reached them,
or claimed by one that died. It only puts them on the local worker queue; the
claim decides who runs each, so two containers sweeping at once is safe.

On by default. In lambda mode a tick does nothing.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker

from app.config import settings
from app.database import _make_tenant_url, control_session_factory
from app.db_engine import create_async_engine
from app.models.organization import Organization
from app.services import extraction_jobs
from app.services.extraction_dispatch import offer_job
from app.services.sweep_health import SWEEP_EXTRACTION_QUEUE, run_sweep_loop

logger = logging.getLogger(__name__)

#: Jobs taken from one tenant per tick; the rest are found by the next.
TENANT_PAGE = 200


@dataclass
class QueueSweepResult:
    tenants_scanned: int = 0
    jobs_offered: int = 0
    failures: int = 0  # tenant DBs we couldn't read


async def offer_waiting_jobs_once() -> QueueSweepResult:
    """One pass over every tenant."""
    result = QueueSweepResult()
    if settings.extraction_mode == "lambda":
        return result
    async with control_session_factory() as ctrl:
        tenants = list((await ctrl.execute(select(Organization.id, Organization.db_name))).all())
    for org_id, db_name in tenants:
        result.tenants_scanned += 1
        try:
            result.jobs_offered += await _offer_tenant(org_id, db_name)
        except Exception as exc:  # noqa: BLE001 — one tenant must not stop the rest; class only
            logger.warning(
                "[extraction-queue] failed to read %s: %s", db_name, exc.__class__.__name__
            )
            result.failures += 1
    if result.jobs_offered:
        logger.info("[extraction-queue] picked up %d waiting job(s)", result.jobs_offered)
    return result


async def _offer_tenant(org_id, db_name: str) -> int:
    engine = create_async_engine(_make_tenant_url(db_name), pool_size=1, max_overflow=0)
    try:
        async with async_sessionmaker(engine, expire_on_commit=False)() as db:
            waiting = await extraction_jobs.waiting_invoice_ids(db, limit=TENANT_PAGE)
    finally:
        await engine.dispose()
    return sum(offer_job(invoice_id, org_id) for invoice_id in waiting)


async def run_extraction_queue_loop() -> None:
    """Long-lived loop, started in `main.lifespan`; see `sweep_health`."""
    await run_sweep_loop(
        SWEEP_EXTRACTION_QUEUE,
        lambda: offer_waiting_jobs_once(),
        interval_seconds=settings.extraction_queue_interval_seconds,
        log=logger,
        log_prefix="[extraction-queue]",
    )

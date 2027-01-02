"""Expire the punch-out sessions buyers walked away from (sweep
``punchout-session-expiry``, ``docs/decisions.md`` §970).

Every Start writes a ``pending`` session. A buyer who closes the supplier's
tab without checking out never sends a cart back, and before this sweep the
row stayed ``pending`` for good: it stayed on the buyer's list of sessions
left open (§939), and its BuyerCookie stayed a live key the public return
route would still accept a cart under.

**The work is derived from state, not queued**: a workspace's ``pending``
sessions started more than ``FEOH_PUNCHOUT_SESSION_EXPIRY_HOURS`` ago, by the
database's own clock. Each becomes ``expired`` with a
``punchout.session_expired`` audit row in the same transaction. A second run
finds nothing.

**Only ``pending``.** A ``returned`` session holds a cart the supplier has
handed over and the buyer has not decided on. It is never expired: the buyer
converts it or discards it (``POST
/api/catalogs/punchout/sessions/{id}/discard``).

Once a session is ``expired`` the return route drops any cart sent for it
(``session_not_pending``), as it does for every session that is not pending.

Reads and writes our own databases only and calls nothing outside, so it is
on by default like the extraction reaper and the audit outbox drain. Ids and
counts only in logs.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import timedelta

from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker

from app.config import settings
from app.database import _make_tenant_url, control_session_factory
from app.db_engine import create_async_engine
from app.models.organization import Organization
from app.services.catalog_service import expire_abandoned_sessions
from app.services.sweep_health import SWEEP_PUNCHOUT_SESSION_EXPIRY, run_sweep_loop

logger = logging.getLogger(__name__)

#: Sessions closed per transaction, so one workspace's backlog (every session
#: started before this sweep existed) is not one long transaction.
BATCH_SIZE = 200


@dataclass
class SessionExpiryResult:
    tenants_scanned: int = 0
    expired: int = 0
    failures: int = 0


async def expire_in_tenant(db_name: str, *, older_than: timedelta) -> int:
    """Expire one workspace's abandoned sessions. Returns how many."""
    # One connection, released with the tenant: this visits every workspace,
    # and a pooled engine each would hold a connection to all of them.
    engine = create_async_engine(_make_tenant_url(db_name), pool_size=1, max_overflow=0)
    try:
        factory = async_sessionmaker(engine, expire_on_commit=False)
        async with factory() as db:
            return await expire_abandoned_sessions(db, older_than=older_than, batch_size=BATCH_SIZE)
    finally:
        await engine.dispose()


async def expire_abandoned_sessions_once() -> SessionExpiryResult:
    """One pass over every workspace. One that fails is counted and retried on
    the next tick; it never stops the others."""
    result = SessionExpiryResult()
    older_than = timedelta(hours=settings.punchout_session_expiry_hours)
    async with control_session_factory() as control_db:
        tenants = (
            await control_db.execute(
                select(Organization.id, Organization.db_name).order_by(Organization.id)
            )
        ).all()
    for organization_id, db_name in tenants:
        result.tenants_scanned += 1
        try:
            result.expired += await expire_in_tenant(db_name, older_than=older_than)
        except Exception as exc:  # noqa: BLE001 — one workspace must not halt the sweep
            result.failures += 1
            logger.warning(
                "[punchout-session-expiry] org %s failed: %s",
                organization_id,
                exc.__class__.__name__,
            )
    if result.expired:
        logger.info("[punchout-session-expiry] expired %d session(s)", result.expired)
    return result


async def run_punchout_session_expiry_loop() -> None:
    """Long-lived loop started in ``main.lifespan``; cancelled on shutdown."""
    await run_sweep_loop(
        SWEEP_PUNCHOUT_SESSION_EXPIRY,
        lambda: expire_abandoned_sessions_once(),
        interval_seconds=settings.punchout_session_expiry_interval_seconds,
        log=logger,
        log_prefix="[punchout-session-expiry]",
    )

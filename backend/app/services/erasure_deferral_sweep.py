"""Close the deferred erasure a finished account deletion left behind
(sweep ``erasure-deferral-close``, ``docs/decisions.md`` §869).

A person's own account deletion that open records hold is recorded as a
``deferred`` request in each workspace whose records hold it (§754). When the
deletion later goes through, ``api/account_privacy.erase_my_account`` closes
that row in every OTHER workspace after its commits, best effort: the account
is already erased, so a tenant database that is down must not fail the answer.
Before this sweep the row then stayed ``deferred`` for good.

**The work is derived from state, not queued**: a workspace's ``deferred``
erasure rows that the person asked for themselves, whose account carries
``users.erased_at``. So a write that failed, a process that died between the
commit and the loop, and a row stranded before the sweep existed are all the
same case, and a second run finds nothing.

**Only an erased account.** ``users.erased_at`` is written by the account
erasure and by nothing else (§829). A workspace that erases one membership
leaves it NULL, and so does a deactivation, a removal and a person leaving:
their deferrals are not touched. An account row an admin deleted outright has
no ``erased_at`` to read either, and that is right: a delete takes the account
and leaves this workspace's notifications, chat names, documents and meter rows
of the person, so their request has not been carried out. The history says so
(``subject_removed``) and the admin's retry erases what is left and closes it
(decisions §876).

**Only the person's own request.** What a workspace itself asked for is the
erasure of ITS records of the person, which no other workspace's erasure
carries out (§733), so it stays open until that workspace runs it
(``privacy_erasure.settle_own_deferred_erasures``).

``completed_at`` is the account's ``erased_at``, the moment the erasure
happened and what the first attempt would have written, never the sweep's
clock. Each row closed here gets a ``privacy.erasure.deferral_closed`` audit
row in the same transaction. Two processes may tick together: the close is a
conditional UPDATE, so one of them closes the row and only it audits.

Reads and writes our own databases only, so it is on by default like the
extraction reaper and the audit outbox drain. Ids and counts only in logs.
"""

from __future__ import annotations

import logging
import uuid
from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker

from app.config import settings
from app.database import _make_tenant_url, control_session_factory
from app.db_engine import create_async_engine
from app.models.data_subject_request import (
    REQUEST_ERASURE,
    STATUS_DEFERRED,
    STATUS_SUPERSEDED,
    SUBJECT_USER,
    DataSubjectRequest,
)
from app.models.organization import Organization
from app.models.user import User
from app.services.audit_dispatch import dispatch_audit
from app.services.privacy_erasure import settle_own_deferred_erasures
from app.services.sweep_health import SWEEP_ERASURE_DEFERRAL, run_sweep_loop

logger = logging.getLogger(__name__)

CLOSED_ACTION = "privacy.erasure.deferral_closed"


@dataclass
class DeferralCloseResult:
    tenants_scanned: int = 0
    closed: int = 0
    failures: int = 0


async def _erased_at(subject_ids: list[uuid.UUID]) -> dict[uuid.UUID, datetime]:
    """When each of these accounts was erased; one that was not is absent."""
    async with control_session_factory() as control_db:
        rows = await control_db.execute(
            select(User.id, User.erased_at).where(
                User.id.in_(subject_ids), User.erased_at.is_not(None)
            )
        )
        return {user_id: erased_at for user_id, erased_at in rows.all()}


async def close_in_tenant(db_name: str, organization_id: uuid.UUID) -> int:
    """Close one workspace's answered deferrals. Returns how many."""
    # One connection, released with the tenant: this visits every workspace,
    # and a pooled engine each would hold a connection to all of them.
    engine = create_async_engine(_make_tenant_url(db_name), pool_size=1, max_overflow=0)
    closed = 0
    try:
        factory = async_sessionmaker(engine, expire_on_commit=False)
        async with factory() as db:
            waiting = (
                (
                    await db.execute(
                        select(DataSubjectRequest.subject_id)
                        .where(
                            DataSubjectRequest.organization_id == organization_id,
                            DataSubjectRequest.request_type == REQUEST_ERASURE,
                            DataSubjectRequest.subject_type == SUBJECT_USER,
                            DataSubjectRequest.status == STATUS_DEFERRED,
                            DataSubjectRequest.requested_by == DataSubjectRequest.subject_id,
                        )
                        .distinct()
                    )
                )
                .scalars()
                .all()
            )
            # Nothing is held open across the control-plane read.
            await db.rollback()
            if not waiting:
                return 0
            for subject_id, erased_at in (await _erased_at(list(waiting))).items():
                request_ids = await settle_own_deferred_erasures(
                    db, organization_id=organization_id, subject_id=subject_id, now=erased_at
                )
                for request_id in request_ids:
                    await dispatch_audit(
                        db,
                        correlation_id=uuid.uuid4(),
                        organization_id=organization_id,
                        actor_id=None,  # the system, finishing the person's own request
                        action=CLOSED_ACTION,
                        entity_type="data_subject_request",
                        entity_id=request_id,
                        details={
                            "subject_type": SUBJECT_USER,
                            "subject_id": str(subject_id),
                            "status": STATUS_SUPERSEDED,
                            "completed_at": erased_at.isoformat(),
                            "requested_by_subject": True,
                        },
                    )
                await db.commit()
                closed += len(request_ids)
    finally:
        await engine.dispose()
    return closed


async def close_answered_deferrals_once() -> DeferralCloseResult:
    """One pass over every workspace. One that fails is counted and retried on
    the next tick; it never stops the others."""
    result = DeferralCloseResult()
    async with control_session_factory() as control_db:
        tenants = (
            await control_db.execute(
                select(Organization.id, Organization.db_name).order_by(Organization.id)
            )
        ).all()
    for organization_id, db_name in tenants:
        result.tenants_scanned += 1
        try:
            result.closed += await close_in_tenant(db_name, organization_id)
        except Exception as exc:  # noqa: BLE001 — one workspace must not halt the sweep
            result.failures += 1
            logger.warning(
                "[erasure-deferral] org %s failed: %s", organization_id, exc.__class__.__name__
            )
    if result.closed:
        logger.info("[erasure-deferral] closed %d answered deferral(s)", result.closed)
    return result


async def run_erasure_deferral_loop() -> None:
    """Long-lived loop started in ``main.lifespan``; cancelled on shutdown."""
    await run_sweep_loop(
        SWEEP_ERASURE_DEFERRAL,
        lambda: close_answered_deferrals_once(),
        interval_seconds=settings.erasure_deferral_sweep_interval_seconds,
        log=logger,
        log_prefix="[erasure-deferral]",
    )

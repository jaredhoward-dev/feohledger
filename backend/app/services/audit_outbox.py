"""Audit rows a committed change still owes a workspace's trail (decisions §703).

A control-plane change that must be recorded in SEVERAL workspaces' trails
(each its own tenant database) cannot make every write part of one commit. A
partner removing a staffer is the case: their memberships in every client end,
and each client's trail gets ``partner.members_ended``. Refusing the whole
offboarding because one client's database is down kept the leaver in every
client, which is worse than a late row. So:

* :func:`write_or_enqueue` writes the row into the workspace's trail now; if
  that fails it adds an :class:`~app.models.audit_outbox.AuditOutbox` row to
  the CALLER's control-plane session, so the change and the record that it
  still owes this row commit together (or neither does), and logs the
  alertable ``audit_outbox_enqueued`` ERROR (ids and the error class only).
* :func:`drain_once` (the ``audit-outbox`` sweep, ``run_drain_loop``) writes
  each pending row, oldest first per workspace, marks it delivered, and backs a
  failed one off (:func:`backoff_seconds`). The row carries ``recorded_at``
  (when the change was made) into its details.

**Exactly once.** The outbox row's id is the tenant row's ``correlation_id``,
the first write uses the same id, and every write takes a transaction-scoped
advisory lock on it and inserts only when the trail holds no row of that action
with it. A write whose tenant commit landed but whose answer was lost (so it
was enqueued), or a delivery whose stamp failed, is therefore never written
twice — the ``subscription_audits`` pattern (``services/billing/dunning_sweep``).

**Synchronous in every audit mode**, like ``record_auth_audit_or_raise``: in
``lambda`` mode an SQS hand-off is not "the row exists", and the
already-written check could not see a row still on its way.

**PII.** ``details`` holds what the audit row holds (addresses of the people
it is about, as ``user.deleted`` does). Nothing here logs it; errors are
recorded and logged by exception class only, never their text.
"""

from __future__ import annotations

import logging
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from sqlalchemy import delete, func, select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.config import settings
from app.models.audit_outbox import AuditOutbox
from app.models.organization import Organization
from app.models.workflow import AuditLog
from app.services.sweep_health import SWEEP_AUDIT_OUTBOX, run_sweep_loop

logger = logging.getLogger(__name__)

#: The stable marker an operator alerts on: a row was owed and queued.
ALERT_ENQUEUED = "audit_outbox_enqueued"

#: First retry after this long, doubling per attempt, capped at the hour.
BACKOFF_BASE_SECONDS = 60
BACKOFF_CAP_SECONDS = 3600
#: A row still pending this long counts as ``overdue_rows`` (the health alert).
OVERDUE_AFTER = timedelta(hours=1)
#: Delivered rows are kept this long (the record that it was late), then pruned.
KEEP_DELIVERED = timedelta(days=7)


def backoff_seconds(attempts: int) -> int:
    """Seconds before the next try of a row that has failed ``attempts`` times."""
    return min(BACKOFF_BASE_SECONDS * 2 ** max(attempts - 1, 0), BACKOFF_CAP_SECONDS)


def _now() -> datetime:
    return datetime.now(UTC)


async def _write_tenant_row(
    *,
    row_id: uuid.UUID,
    db_name: str | None,
    organization_id: uuid.UUID,
    actor_id: uuid.UUID | None,
    action: str,
    entity_type: str,
    entity_id: uuid.UUID | None,
    details: dict,
) -> bool:
    """Write the row into the workspace's trail unless it is already there.
    True when it wrote one. Raises on any failure (the caller queues or
    retries). ``db_name`` None resolves it from the control plane."""
    from app.database import get_tenant_engine
    from app.services.audit import log_action
    from app.services.audit_dispatch import _resolve_tenant_db_name

    if db_name is None:
        db_name = await _resolve_tenant_db_name(organization_id)
    factory = async_sessionmaker(get_tenant_engine(db_name), expire_on_commit=False)
    async with factory() as tenant_db:
        try:
            await tenant_db.execute(
                select(func.pg_advisory_xact_lock(func.hashtextextended(str(row_id), 0)))
            )
            already = (
                await tenant_db.execute(
                    select(AuditLog.id)
                    .where(AuditLog.action == action, AuditLog.correlation_id == row_id)
                    .limit(1)
                )
            ).scalar_one_or_none()
            if already is None:
                await log_action(
                    tenant_db,
                    correlation_id=row_id,
                    organization_id=organization_id,
                    actor_id=actor_id,
                    action=action,
                    entity_type=entity_type,
                    entity_id=entity_id or row_id,
                    details=details,
                )
            await tenant_db.commit()
        except BaseException:
            await tenant_db.rollback()
            raise
    return already is None


async def write_or_enqueue(
    db: AsyncSession,
    *,
    organization_id: uuid.UUID,
    actor_id: uuid.UUID | None,
    action: str,
    entity_type: str,
    entity_id: uuid.UUID | None,
    details: dict,
) -> bool:
    """Write one audit row into ``organization_id``'s trail, or queue it in
    ``db`` (the caller's control-plane session, committed with its change).
    True when written now, False when queued. Raises only when the control
    plane itself fails, which fails the caller's change too."""
    row_id = uuid.uuid4()
    try:
        await _write_tenant_row(
            row_id=row_id,
            db_name=None,
            organization_id=organization_id,
            actor_id=actor_id,
            action=action,
            entity_type=entity_type,
            entity_id=entity_id,
            details=details,
        )
        return True
    except Exception as exc:  # noqa: BLE001 — queued below, never lost
        kind = exc.__class__.__name__
    db.add(
        AuditOutbox(
            id=row_id,
            organization_id=organization_id,
            action=action,
            entity_type=entity_type,
            entity_id=entity_id,
            actor_id=actor_id,
            details=details,
            attempts=1,
            last_error_kind=kind,
            # Due at once: the next tick tries again, then backs off.
            next_attempt_at=_now(),
        )
    )
    await db.flush()
    # ERROR with a stable marker: an operator alerts on it. Ids and the error
    # class only; `details` carries addresses.
    logger.error(
        "%s: action=%s org=%s outbox_id=%s err=%s",
        ALERT_ENQUEUED,
        action,
        organization_id,
        row_id,
        kind,
    )
    return False


@dataclass
class DrainResult:
    delivered: int = 0
    delivery_failures: int = 0
    #: Rows still pending after this tick that were queued over an hour ago.
    overdue_rows: int = 0
    pruned: int = 0


async def _deliver(control_db: AsyncSession, row_id: uuid.UUID, *, now: datetime) -> None:
    """Write one pending row and stamp it delivered. Raises on failure, with
    the row untouched (the caller records the attempt)."""
    found = (
        await control_db.execute(
            select(AuditOutbox, Organization.db_name)
            .join(Organization, Organization.id == AuditOutbox.organization_id)
            .where(AuditOutbox.id == row_id, AuditOutbox.delivered_at.is_(None))
        )
    ).first()
    if found is None:
        await control_db.rollback()
        return
    row, db_name = found
    payload = dict(
        row_id=row.id,
        db_name=db_name,
        organization_id=row.organization_id,
        actor_id=row.actor_id,
        action=row.action,
        entity_type=row.entity_type,
        entity_id=row.entity_id,
        # When it happened; the tenant row's own timestamp is the delivery.
        details={**row.details, "recorded_at": row.created_at.isoformat()},
    )
    await control_db.rollback()  # no control lock held across the tenant round trip
    await _write_tenant_row(**payload)
    await control_db.execute(
        update(AuditOutbox)
        .where(AuditOutbox.id == row_id, AuditOutbox.delivered_at.is_(None))
        .values(delivered_at=now)
    )
    await control_db.commit()


async def _record_failure(
    control_db: AsyncSession, row_id: uuid.UUID, kind: str, *, now: datetime
) -> None:
    row = await control_db.get(AuditOutbox, row_id)
    if row is None or row.delivered_at is not None:
        await control_db.rollback()
        return
    row.attempts += 1
    row.last_error_kind = kind
    row.next_attempt_at = now + timedelta(seconds=backoff_seconds(row.attempts))
    await control_db.commit()


async def drain_once(*, now: datetime | None = None) -> DrainResult:
    """One pass: deliver every due pending row (at most the batch size),
    oldest first; a workspace whose row fails has its later rows held back
    this tick so its trail stays in order. Then count overdue rows and prune
    delivered ones past :data:`KEEP_DELIVERED`."""
    from app.database import control_session_factory

    now = now or _now()
    result = DrainResult()
    async with control_session_factory() as control_db:
        due = (
            await control_db.execute(
                select(AuditOutbox.id, AuditOutbox.organization_id)
                .join(Organization, Organization.id == AuditOutbox.organization_id)
                .where(AuditOutbox.delivered_at.is_(None), AuditOutbox.next_attempt_at <= now)
                .order_by(AuditOutbox.created_at, AuditOutbox.id)
                .limit(settings.audit_outbox_drain_batch_size)
            )
        ).all()
        await control_db.rollback()
        held: set[uuid.UUID] = set()
        for row_id, organization_id in due:
            if organization_id in held:
                continue
            try:
                await _deliver(control_db, row_id, now=now)
                result.delivered += 1
            except Exception as exc:  # noqa: BLE001 — retried after its backoff
                await control_db.rollback()
                held.add(organization_id)
                result.delivery_failures += 1
                kind = exc.__class__.__name__
                logger.warning(
                    "[audit-outbox] delivery failed: outbox_id=%s org=%s err=%s",
                    row_id,
                    organization_id,
                    kind,
                )
                await _record_failure(control_db, row_id, kind, now=now)
        result.overdue_rows = (
            await control_db.execute(
                select(func.count())
                .select_from(AuditOutbox)
                .where(
                    AuditOutbox.delivered_at.is_(None),
                    AuditOutbox.created_at <= now - OVERDUE_AFTER,
                )
            )
        ).scalar_one()
        pruned = await control_db.execute(
            delete(AuditOutbox).where(AuditOutbox.delivered_at <= now - KEEP_DELIVERED)
        )
        result.pruned = pruned.rowcount or 0
        await control_db.commit()
    return result


async def run_drain_loop() -> None:
    """Long-lived loop started in ``main.lifespan`` (``audit-outbox``)."""
    await run_sweep_loop(
        SWEEP_AUDIT_OUTBOX,
        lambda: drain_once(),
        interval_seconds=settings.audit_outbox_drain_interval_seconds,
        log=logger,
        log_prefix="[audit-outbox]",
    )

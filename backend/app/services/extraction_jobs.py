"""The durable half of the local extraction queue (decisions §953).

`services/extraction_dispatch` runs the workers; this module owns every read and
write of ``extraction_jobs``: writing a job, claiming it under a lease, renewing
the lease while the read runs, and ending it.

- **A job names one read.** ``pending_since`` is the invoice's entry into
  ``pending`` it was written for. An invoice read while still ``new`` has none,
  so its job names the draft's content instead (``services/draft_version``), and
  any edit ends it. A job whose invoice has moved on (reaped, reset,
  keyed by hand, read again, or already read by a worker that died before it
  could delete the job) is deleted, never run.
- **One holder.** A claim takes the row ``FOR UPDATE SKIP LOCKED``, stamps a
  token and a deadline, and commits: no lock outlives the claim. Deadlines use
  the database's clock, so two containers need not agree on the time.
- **Lock order: invoice, then job.** Whoever holds both takes them in that order.
  A claim holds only the job and reads the invoice without locking it.
"""

from __future__ import annotations

import asyncio
import logging
import time
import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import and_, delete, exists, func, or_, select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.config import settings
from app.models.extraction_job import ExtractionJob
from app.models.invoice import Invoice, InvoiceStatus
from app.services.draft_version import read_draft_version

logger = logging.getLogger(__name__)

#: How long a claim holds without being renewed. A dead process's job is free
#: after this.
LEASE_SECONDS = 180
#: How often a living worker renews, and the longest one renewal may take.
RENEW_SECONDS = 30
#: A worker that could not renew for this long stops its read, so it has stopped
#: before the lease runs out and another worker may start.
GIVE_WAY_SECONDS = LEASE_SECONDS - 2 * RENEW_SECONDS
#: Claims before an invoice whose reads keep dying is failed for a person.
MAX_ATTEMPTS = 3
#: The reaper leaves a waiting job alone for this long, and a draft's job (which
#: no reaper watches) is given up after it. Only a queue nothing is working
#: through gets here.
MAX_WAIT = timedelta(hours=24)


@dataclass(frozen=True)
class ClaimedJob:
    """A job this worker holds, as plain values (no session behind them)."""

    invoice_id: uuid.UUID
    actor_id: uuid.UUID | None
    options: dict
    pending_since: datetime | None
    lease_token: uuid.UUID
    attempt: int
    content_version: str | None = None


async def read_is_owed(
    db: AsyncSession,
    invoice_id: uuid.UUID,
    *,
    pending_since: datetime | None,
    content_version: str | None,
) -> bool:
    """Whether the invoice still awaits the read a job was written for: the same
    entry into ``pending``, or a draft nobody has changed. Without the invoice's
    lock the answer is only a hint; `run_extraction` asks again under it."""
    row = (
        await db.execute(
            select(Invoice.status, Invoice.pending_since).where(Invoice.id == invoice_id)
        )
    ).one_or_none()
    if row is None:
        return False
    if pending_since is not None:
        return row.status == InvoiceStatus.pending and row.pending_since == pending_since
    return (
        row.status == InvoiceStatus.new
        and content_version is not None
        and await read_draft_version(db, invoice_id) == content_version
    )


def _free():
    """The job is held by nobody, as SQL."""
    return or_(
        ExtractionJob.lease_expires_at.is_(None), ExtractionJob.lease_expires_at <= func.now()
    )


async def record_job(
    db: AsyncSession, invoice: Invoice, *, actor_id: uuid.UUID | None, options: dict
) -> None:
    """Write the invoice's job in the caller's transaction, replacing an earlier
    one. The caller has already set the status the read starts from."""
    await db.flush()
    started_pending = invoice.status == InvoiceStatus.pending
    values: dict[str, Any] = {
        "organization_id": invoice.organization_id,
        "actor_id": actor_id,
        "options": options,
        "pending_since": invoice.pending_since if started_pending else None,
        "content_version": None if started_pending else await read_draft_version(db, invoice.id),
        "queued_at": func.now(),
        "attempts": 0,
        "claimed_at": None,
        "lease_token": None,
        "lease_expires_at": None,
    }
    await db.execute(
        pg_insert(ExtractionJob)
        .values(invoice_id=invoice.id, **values)
        .on_conflict_do_update(index_elements=[ExtractionJob.invoice_id], set_=values)
    )


def _free_job(invoice_id: uuid.UUID):
    """The invoice's unheld job, and whether it has waited past ``MAX_WAIT``."""
    return select(ExtractionJob, ExtractionJob.queued_at <= func.now() - MAX_WAIT).where(
        ExtractionJob.invoice_id == invoice_id, _free()
    )


def _why_spent(job: ExtractionJob, overdue: bool) -> str | None:
    """Why a free job is not to be run again (the exception's class), or None.

    Age ends only a draft's job. A ``pending`` invoice left that long is the
    reaper's.
    """
    if job.attempts >= MAX_ATTEMPTS:
        return "WorkerStopped"
    if overdue and job.pending_since is None:
        return "ReadOverdue"
    return None


async def claim(sessions: async_sessionmaker, invoice_id: uuid.UUID) -> ClaimedJob | None:
    """Take the invoice's job, or None when there is nothing to run: no job,
    somebody holds it, the read is no longer owed, or it is spent (which raises
    an exception for a person)."""
    async with sessions() as db:
        found = (
            await db.execute(_free_job(invoice_id).with_for_update(skip_locked=True))
        ).one_or_none()
        if found is None:
            return None
        job, overdue = found
        if not await read_is_owed(
            db,
            invoice_id,
            pending_since=job.pending_since,
            content_version=job.content_version,
        ):
            await db.delete(job)
            await db.commit()
            return None
        if _why_spent(job, overdue):
            await db.rollback()
            await _give_up(db, invoice_id)
            return None
        claimed = ClaimedJob(
            invoice_id=invoice_id,
            actor_id=job.actor_id,
            options=dict(job.options or {}),
            pending_since=job.pending_since,
            content_version=job.content_version,
            lease_token=uuid.uuid4(),
            attempt=job.attempts + 1,
        )
        await db.execute(
            update(ExtractionJob)
            .where(ExtractionJob.invoice_id == invoice_id)
            .values(
                attempts=claimed.attempt,
                claimed_at=func.now(),
                lease_token=claimed.lease_token,
                lease_expires_at=func.now() + timedelta(seconds=LEASE_SECONDS),
            )
            .execution_options(synchronize_session=False)
        )
        await db.commit()
        return claimed


async def _give_up(db: AsyncSession, invoice_id: uuid.UUID) -> None:
    """Put an invoice whose job is spent in front of a person, and drop the job:
    a ``pending`` one is failed, a draft stays a draft with the same exception.
    Everything is asked again under the locks."""
    from app.services.extraction import fail_read
    from app.services.extraction_adapters.base import INVOICE_REASON_UNKNOWN

    invoice = await db.get(Invoice, invoice_id, with_for_update=True)
    found = (await db.execute(_free_job(invoice_id).with_for_update())).one_or_none()
    why = _why_spent(*found) if found else None
    if invoice is None or why is None:
        await db.rollback()
        return
    job = found[0]
    attempts = job.attempts
    if await read_is_owed(
        db, invoice_id, pending_since=job.pending_since, content_version=job.content_version
    ):
        await fail_read(
            db,
            invoice,
            actor_id=None,
            error_class=why,
            error=f"The read never finished: {attempts} attempts since {job.queued_at}",
            reason_code=INVOICE_REASON_UNKNOWN,
        )
    await db.delete(job)
    await db.commit()
    logger.error(
        "[extraction] Gave up on invoice %s after %d attempts: %s",
        invoice_id,
        attempts,
        why,
    )


async def renew(sessions: async_sessionmaker, job: ClaimedJob) -> bool:
    """Push the lease out; False when the job is no longer this claim's."""
    async with sessions() as db:
        result = await db.execute(
            update(ExtractionJob)
            .where(
                ExtractionJob.invoice_id == job.invoice_id,
                ExtractionJob.lease_token == job.lease_token,
            )
            .values(lease_expires_at=func.now() + timedelta(seconds=LEASE_SECONDS))
            .execution_options(synchronize_session=False)
        )
        await db.commit()
        return result.rowcount == 1


async def _another_worker_has_it(sessions: async_sessionmaker, job: ClaimedJob) -> bool:
    """After a refused renewal: is the same read still owed (so somebody else
    runs it), or has the invoice moved on?"""
    async with sessions() as db:
        return await read_is_owed(
            db,
            job.invoice_id,
            pending_since=job.pending_since,
            content_version=job.content_version,
        )


async def keep_lease(
    sessions: async_sessionmaker,
    job: ClaimedJob,
    *,
    reading: Callable[[], bool],
    give_way: Callable[[], None],
    wait: Callable[[float], Awaitable[None]] = asyncio.sleep,
    clock: Callable[[], float] = time.monotonic,
) -> None:
    """Renew ``job``'s lease until cancelled; call ``give_way`` once when the read
    must stop because another worker has it, or may soon.

    ``reading`` says whether the read has yet to decide the invoice's status.
    Past that point it is never stopped: the invoice row's lock settles who
    writes, and what follows the commit (a push to the ERP) must not be cut off.
    A job that is gone because the invoice moved on does not stop the read
    either: `run_extraction` finds that out itself and records what it spent.
    """
    renewed_at = clock()
    while True:
        await wait(RENEW_SECONDS)
        asked_at = clock()
        try:
            async with asyncio.timeout(RENEW_SECONDS):
                held = await renew(sessions, job)
                taken = not held and await _another_worker_has_it(sessions, job)
        except Exception as exc:  # noqa: BLE001 — retried; class name only
            logger.warning(
                "[extraction] Lease on invoice %s not renewed: %s",
                job.invoice_id,
                type(exc).__name__,
            )
            if clock() - renewed_at < GIVE_WAY_SECONDS:
                continue
            taken = True
        else:
            if held:
                renewed_at = asked_at
                continue
        if taken and reading():
            give_way()
        return


async def finish(sessions: async_sessionmaker, job: ClaimedJob) -> None:
    """Drop the job after its read returned.

    Kept only when the invoice is still ``pending`` on this same read: the read
    broke and its failure could not be recorded either. The lease then runs out
    and the job is tried again.
    """
    still_pending = exists().where(
        Invoice.id == job.invoice_id,
        Invoice.status == InvoiceStatus.pending,
        Invoice.pending_since == job.pending_since,
    )
    async with sessions() as db:
        await db.execute(
            delete(ExtractionJob)
            .where(
                ExtractionJob.invoice_id == job.invoice_id,
                ExtractionJob.lease_token == job.lease_token,
                ~still_pending,
            )
            .execution_options(synchronize_session=False)
        )
        await db.commit()


async def drop_job(db: AsyncSession, invoice_id: uuid.UUID) -> None:
    """Delete the invoice's job in the caller's transaction, whoever holds it."""
    await db.execute(
        delete(ExtractionJob)
        .where(ExtractionJob.invoice_id == invoice_id)
        .execution_options(synchronize_session=False)
    )


async def waiting_invoice_ids(db: AsyncSession, *, limit: int) -> list[uuid.UUID]:
    """Invoices whose job nobody holds, oldest first."""
    return list(
        (
            await db.execute(
                select(ExtractionJob.invoice_id)
                .where(_free())
                .order_by(ExtractionJob.queued_at, ExtractionJob.invoice_id)
                .limit(limit)
            )
        ).scalars()
    )


def queue_is_worked() -> bool:
    """Whether a waiting job will be picked up again if its process is gone."""
    return settings.extraction_mode != "lambda" and settings.extraction_queue_enabled


def queue_holds_invoice(cutoff: datetime):
    """SQL, correlated to ``Invoice``: its read is the queue's business, not the
    reaper's.

    Running: under a live lease, claimed at or after ``cutoff``, so the time
    limit counts the read and not the wait before it. Waiting: for less than
    ``MAX_WAIT``, and only while something works the queue.
    """
    running = and_(ExtractionJob.lease_expires_at > func.now(), ExtractionJob.claimed_at >= cutoff)
    held = [running]
    if queue_is_worked():
        held.append(and_(_free(), ExtractionJob.queued_at > func.now() - MAX_WAIT))
    return exists().where(
        ExtractionJob.invoice_id == Invoice.id,
        ExtractionJob.pending_since == Invoice.pending_since,
        or_(*held),
    )


def read_in_progress():
    """SQL, correlated to ``Invoice``: a read is running, or will still be run,
    whose result would replace what the invoice says (decisions §996).

    Not the reaper's question (:func:`queue_holds_invoice`): a worker past the
    time limit still renews its lease, and its read can land until the reaper
    fails the invoice. A read nothing will run any more is not in progress, so
    the invoice stays open to a person: one with no job, one the queue has left
    for ``MAX_WAIT`` and, where no sweep would pick it up, one older than the
    reaper's limit. Lambda mode has no job to ask, so only that limit applies.
    """
    recent = func.coalesce(Invoice.pending_since, Invoice.created_at) > func.now() - timedelta(
        seconds=settings.extraction_timeout_seconds
    )
    waiting = ExtractionJob.queued_at > func.now() - MAX_WAIT if queue_is_worked() else recent
    reading = exists().where(
        ExtractionJob.invoice_id == Invoice.id,
        ExtractionJob.pending_since == Invoice.pending_since,
        or_(ExtractionJob.lease_expires_at > func.now(), and_(_free(), waiting)),
    )
    if settings.extraction_mode == "lambda":
        reading = or_(reading, recent)
    return and_(Invoice.status == InvoiceStatus.pending, reading)


async def being_read(db: AsyncSession, invoice: Invoice) -> bool:
    """:func:`read_in_progress` for one invoice. Under the invoice's row lock the
    answer holds until the caller commits: a job is written under that lock."""
    if invoice.status != InvoiceStatus.pending:
        return False
    return bool(
        (
            await db.execute(select(read_in_progress()).where(Invoice.id == invoice.id))
        ).scalar_one_or_none()
    )


async def queue_holds(db: AsyncSession, invoice_id: uuid.UUID, cutoff: datetime) -> bool:
    """:func:`queue_holds_invoice` for one invoice the caller has locked."""
    return bool(
        (
            await db.execute(select(queue_holds_invoice(cutoff)).where(Invoice.id == invoice_id))
        ).scalar_one_or_none()
    )

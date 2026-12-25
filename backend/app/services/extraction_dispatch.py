"""Extraction dispatch — routes extraction to local background task or SQS/Lambda.

Local mode keeps its queue in the tenant database (`services/extraction_jobs`,
decisions §953) and runs it on a small pool of worker threads, which bounds the
parallel AI calls a bulk upload makes. What is in memory here is only a list of
which jobs to try next: losing it with the process loses nothing, because
`services/extraction_queue_sweep` in whichever container is running finds the
rows again.

A door that starts a read makes two calls: `queue_extraction` before it commits
the invoice, `dispatch_extraction` after.
"""

from __future__ import annotations

import asyncio
import json
import logging
import queue
import threading
import uuid
from dataclasses import asdict, dataclass
from datetime import datetime
from typing import TYPE_CHECKING

import boto3

from app.config import settings
from app.services import extraction_jobs

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncSession

    from app.models.invoice import Invoice

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class ExtractionOptions:
    """Per-job extraction modifiers, carried across BOTH dispatch modes.

    Every field defaults to ``False`` — the unchanged ingest behaviour — so an
    older in-flight job (an ``extraction_jobs`` row or an SQS message written by
    an older deploy) decodes to exactly what it used to do.

    ``skip_vendor_match`` / ``suppress_auto_approve`` / ``land_in_draft`` are
    documented on ``services.extraction.run_extraction``. The first two exist
    for RE-extraction of an invoice that was already triaged once (the
    supplier-portal resubmit); ``land_in_draft`` is an entry-only uploader's
    read, which ends at ``new`` for them to correct and submit.
    """

    skip_vendor_match: bool = False
    suppress_auto_approve: bool = False
    land_in_draft: bool = False

    @classmethod
    def from_payload(cls, payload: dict | None) -> ExtractionOptions:
        """Decode a job row's options or an SQS body. An absent key is ``False``."""
        data = payload or {}
        return cls(
            skip_vendor_match=bool(data.get("skip_vendor_match", False)),
            suppress_auto_approve=bool(data.get("suppress_auto_approve", False)),
            land_in_draft=bool(data.get("land_in_draft", False)),
        )

    def as_payload(self) -> dict:
        return asdict(self)


# ---------------------------------------------------------------------------
# Local workers — a small pool of threads (default 3).  Keeps throughput high
# for bulk uploads while staying under typical AI-provider rate limits.
# ---------------------------------------------------------------------------

_WORKER_COUNT = 3
# `(invoice_id, org_id)`: a job to try. Its claim, options and actor are read
# from its row; one that is gone or held elsewhere is simply skipped.
_job_queue: queue.Queue[tuple] = queue.Queue()
_worker_threads: list[threading.Thread] = []
_worker_lock = threading.Lock()
# Invoices on `_job_queue` or in a worker's hands, so the queue sweep does not
# add the whole backlog again on every tick. Guarded by `_worker_lock`.
_offered: set[uuid.UUID] = set()
# Set while the process is stopping: nothing more is claimed.
_draining = threading.Event()


def _ensure_workers() -> None:
    """Start worker threads, replacing any that have exited."""
    with _worker_lock:
        # Remove dead threads
        _worker_threads[:] = [t for t in _worker_threads if t.is_alive()]
        # Top up to _WORKER_COUNT
        while len(_worker_threads) < _WORKER_COUNT:
            t = threading.Thread(target=_extraction_worker, daemon=True)
            t.start()
            _worker_threads.append(t)


def _extraction_worker() -> None:
    """Work through the local queue, one extraction at a time.

    Exits after 120 s of idle time so we don't keep a thread alive when
    there's no upload activity.  The next ``dispatch_extraction`` call
    will restart it.
    """
    logger.info("[extraction] Worker thread started")
    while True:
        try:
            job = _job_queue.get(timeout=120)
        except queue.Empty:
            logger.info("[extraction] Worker idle — exiting")
            break  # idle timeout — exit

        try:
            if not _draining.is_set():
                _process_job(job)
        finally:
            with _worker_lock:
                _offered.discard(job[0])
            # Counted done only once the job has finished, crashed or not:
            # `drain_local_jobs` waits on this count at shutdown.
            _job_queue.task_done()


def _process_job(job: tuple) -> None:
    """Try one job on a fresh event loop; never raises.

    An error that gets this far (a database that cannot be reached, say) leaves
    the job's row alone. Unclaimed, the sweep offers it again; claimed, it is
    free once its lease runs out, and its attempts are bounded.
    """
    invoice_id, org_id = job
    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    try:
        loop.run_until_complete(_run_local(invoice_id, org_id))
    except Exception as exc:
        # Class name only — a pipeline exception can carry extracted PII.
        logger.error(
            "[extraction] Unexpected error for invoice %s: %s",
            invoice_id,
            exc.__class__.__name__,
        )
    finally:
        loop.close()


def offer_job(invoice_id: uuid.UUID, org_id: uuid.UUID) -> bool:
    """Put a waiting job on this process's queue unless it is already there or
    running here; True when added. The queue sweep's entry point."""
    if _draining.is_set():
        return False
    with _worker_lock:
        if invoice_id in _offered:
            return False
        _offered.add(invoice_id)
    _job_queue.put((invoice_id, org_id))
    _ensure_workers()
    return True


def resume_local_jobs() -> None:
    """Let the workers claim again. The lifespan calls it at startup, for a
    process that ran an earlier lifespan to its shutdown (tests do)."""
    _draining.clear()


def _discard_untried_jobs() -> None:
    """Empty the in-memory list. The rows stay for the next container."""
    while True:
        try:
            job = _job_queue.get_nowait()
        except queue.Empty:
            return
        with _worker_lock:
            _offered.discard(job[0])
        _job_queue.task_done()


def _wait_for_jobs(timeout: float) -> int:
    with _job_queue.all_tasks_done:
        _job_queue.all_tasks_done.wait_for(lambda: _job_queue.unfinished_tasks == 0, timeout)
        return _job_queue.unfinished_tasks


async def drain_local_jobs(*, timeout: float) -> int:
    """Stop claiming, and wait up to ``timeout`` seconds for the extractions
    already running here; return how many were still unfinished.

    The lifespan shutdown's step (`services/background_drain`). A job not yet
    started stays in the database for the container that replaces this one
    (deploy/lib.sh feoh_roll_api starts it first). A read still running at the
    deadline dies with the process, and is run again once its lease runs out.
    Lambda mode runs nothing here, so it returns 0 at once.
    """
    _draining.set()
    _discard_untried_jobs()
    if _job_queue.unfinished_tasks == 0:
        return 0
    return await asyncio.to_thread(_wait_for_jobs, timeout)


# ---------------------------------------------------------------------------
# Public entry points
# ---------------------------------------------------------------------------


async def queue_extraction(
    db: AsyncSession,
    invoice: Invoice,
    actor_id: uuid.UUID | None,
    *,
    skip_vendor_match: bool = False,
    suppress_auto_approve: bool = False,
    land_in_draft: bool = False,
) -> None:
    """Record the read this invoice is owed, in the caller's transaction.

    Call it after the status is set and before the commit, so an invoice is
    never ``pending`` without its job, then `dispatch_extraction` with the same
    flags after the commit. Lambda mode's queue is SQS, so it records nothing.
    """
    if settings.extraction_mode == "lambda":
        return
    options = ExtractionOptions(
        skip_vendor_match=skip_vendor_match,
        suppress_auto_approve=suppress_auto_approve,
        land_in_draft=land_in_draft,
    )
    await extraction_jobs.record_job(db, invoice, actor_id=actor_id, options=options.as_payload())


async def dispatch_extraction(
    invoice_id: uuid.UUID,
    org_id: uuid.UUID,
    actor_id: uuid.UUID | None,
    *,
    skip_vendor_match: bool = False,
    suppress_auto_approve: bool = False,
    land_in_draft: bool = False,
) -> None:
    """Start the read, once the invoice is committed.

    Lambda mode sends the SQS message, flags included. Local mode tells this
    process's workers about the job `queue_extraction` recorded; the actor and
    the flags come from that row, so without one nothing runs.
    """
    options = ExtractionOptions(
        skip_vendor_match=skip_vendor_match,
        suppress_auto_approve=suppress_auto_approve,
        land_in_draft=land_in_draft,
    )
    if settings.extraction_mode == "lambda":
        # boto3 is synchronous: building the client resolves the credential
        # chain (which can reach IMDS) and `send_message` is a full HTTPS round
        # trip to SQS. This coroutine is awaited straight from the invoice
        # upload route and from the public email-intake webhook, so running it
        # inline occupies the event loop for that whole window and every other
        # in-flight request on the worker waits behind it. Same offload
        # `services/storage` and the audit-shipping adapters already use.
        await asyncio.to_thread(_send_to_sqs, invoice_id, org_id, actor_id, options)
    else:
        if _draining.is_set():
            return  # the row is there for the container taking over
        with _worker_lock:
            _offered.add(invoice_id)
        _job_queue.put((invoice_id, org_id))
        _ensure_workers()


# ---------------------------------------------------------------------------
# SQS path (Lambda mode)
# ---------------------------------------------------------------------------


def _send_to_sqs(
    invoice_id: uuid.UUID,
    org_id: uuid.UUID,
    actor_id: uuid.UUID,
    options: ExtractionOptions | None = None,
) -> None:
    """Put extraction job on SQS for Lambda to pick up.

    **Blocking — never call this from a coroutine directly.** boto3 is
    synchronous: constructing the client resolves the credential chain (which
    can reach the instance-metadata endpoint) and ``send_message`` is a full
    HTTPS round trip. The caller above hands it to ``asyncio.to_thread`` so it
    never occupies the event loop, matching ``services/storage``'s
    ``_put_object``. Guarded by ``tests/test_sqs_dispatch_nonblocking.py``.
    """
    client = boto3.client(
        "sqs",
        endpoint_url=settings.aws_endpoint_url or settings.s3_endpoint_url,  # LocalStack when set
        aws_access_key_id=settings.s3_access_key,
        aws_secret_access_key=settings.s3_secret_key,
        region_name="us-east-1",
    )
    client.send_message(
        QueueUrl=settings.sqs_extraction_queue_url,
        MessageBody=json.dumps(
            {
                "invoice_id": str(invoice_id),
                "org_id": str(org_id),
                "actor_id": str(actor_id),
                # Additive + flat, never nested: an older Lambda consumer
                # ignores the keys it doesn't know, and a newer one reads them
                # with `.get(..., False)` so a message from an older producer
                # decodes to the unchanged behaviour.
                **(options or ExtractionOptions()).as_payload(),
            }
        ),
        MessageGroupId=str(invoice_id),
    )


# ---------------------------------------------------------------------------
# Local execution
# ---------------------------------------------------------------------------


async def _run_local(invoice_id: uuid.UUID, org_id: uuid.UUID) -> None:
    """Claim the invoice's job and run its read, on this thread's own engines.

    This runs in a worker thread with its own event loop, so it must create
    fresh engines — the module-level ones in `app.database` belong to the app's
    loop, and an asyncpg connection cannot cross loops.

    Creating them here was never enough on its own, though. The extraction
    reaches `transition_invoice`, whose notification / audit / webhook hooks
    each open their OWN control-plane session (and `dispatch_audit` its own
    tenant engine) by reaching for those module-level globals — code this
    function never calls directly and cannot pass a session to. Those calls ran
    on the app's engines from this foreign loop, which raises and can poison
    the connection pool the request path shares.

    `dispatch_engine_scope` is what closes that: it binds these loop-local
    engines for everything running underneath, so the hooks resolve to them
    without knowing they exist. See `database.dispatch_engine_scope`.
    """
    from sqlalchemy import select
    from sqlalchemy.ext.asyncio import async_sessionmaker

    from app.database import _make_tenant_url, dispatch_engine_scope
    from app.db_engine import create_async_engine
    from app.models.organization import Organization

    # Create a fresh control-plane engine for this thread.
    # Minimal pool (1 conn) — each worker only runs one job at a time and
    # we don't want 3 workers × 2 engines × default pool (15) to exhaust
    # PostgreSQL's max_connections (100).
    ctrl_engine = create_async_engine(settings.database_url, pool_size=1, max_overflow=0)
    ctrl_factory = async_sessionmaker(ctrl_engine, expire_on_commit=False)

    try:
        # ctrl_db resolves the Organization (a control-plane row) so the
        # tenant slug and org settings are known before the tenant engine is
        # built. The ExtractionUsage meter is NOT written here — it is a tenant
        # table and run_extraction writes it through the tenant session.
        async with ctrl_factory() as ctrl_db:
            result = await ctrl_db.execute(select(Organization).where(Organization.id == org_id))
            org = result.scalar_one_or_none()
            if not org:
                logger.warning("[extraction] Organization %s not found", org_id)
                return
            # Hand the connection back NOW. `ctrl_engine` is a ONE-connection
            # pool and this session would otherwise hold it (its autobegun
            # read transaction) for the whole extraction — so every control-plane
            # session opened underneath (`control_session_factory()` in the
            # notification / audit hooks, and the AI-read allowance gate that
            # must run before the model call) waited out the 30 s pool timeout
            # and failed. `org`'s loaded attributes stay readable once detached.
            await ctrl_db.close()

            # Create a fresh tenant engine for this thread
            tenant_url = _make_tenant_url(org.db_name)
            tenant_engine = create_async_engine(tenant_url, pool_size=1, max_overflow=0)
            tenant_factory = async_sessionmaker(tenant_engine, expire_on_commit=False)

            try:
                # Bind these loop-local engines for the whole extraction, so the
                # transition hooks (notifications / audit / webhooks) resolve to
                # them instead of the app-loop globals. `tenant_engines` seeds
                # the scope with the engine we already opened, so `dispatch_audit`
                # writing this tenant's audit row reuses it rather than standing
                # up a second pool for the same database.
                async with dispatch_engine_scope(
                    control_sessionmaker=ctrl_factory,
                    tenant_engines={org.db_name: tenant_engine},
                ):
                    job = await extraction_jobs.claim(tenant_factory, invoice_id)
                    if job is not None:
                        await _run_claimed(tenant_factory, job, org.settings)
            finally:
                await tenant_engine.dispose()
    finally:
        await ctrl_engine.dispose()


class _Progress:
    """How far a read has got, for the task keeping its lease."""

    def __init__(self) -> None:
        self.invoice = None

    def reading(self) -> bool:
        """The read has not decided the invoice's status yet. Read off the
        instance dict: the attribute could lazy-load on a session in use."""
        if self.invoice is None:
            return True
        from sqlalchemy import inspect

        return inspect(self.invoice).dict.get("status") == self.started_as

    def start(self, invoice) -> None:
        self.started_as = invoice.status
        self.invoice = invoice


async def _run_claimed(sessions, job: extraction_jobs.ClaimedJob, org_settings) -> None:
    """Run a claimed job's read with its lease kept alive beside it.

    The two share the tenant engine's one connection. `run_extraction` holds no
    transaction while the provider answers, so a renewal gets it then.
    """
    progress = _Progress()
    read = asyncio.create_task(_read_invoice(sessions, job, org_settings, progress))
    gave_way = False

    def give_way() -> None:
        nonlocal gave_way
        gave_way = True
        read.cancel()

    keeper = asyncio.create_task(
        extraction_jobs.keep_lease(sessions, job, reading=progress.reading, give_way=give_way)
    )
    try:
        await read
    except asyncio.CancelledError:
        if not gave_way:
            raise
        logger.warning(
            "[extraction] Stopped reading invoice %s: its lease was lost", job.invoice_id
        )
        return
    finally:
        keeper.cancel()
        await asyncio.gather(keeper, return_exceptions=True)
    await extraction_jobs.finish(sessions, job)


async def _read_invoice(
    sessions, job: extraction_jobs.ClaimedJob, org_settings, progress: _Progress
) -> None:
    from sqlalchemy import select

    from app.models.invoice import Invoice
    from app.services.extraction import extraction_failure_reason, run_extraction

    async with sessions() as db:
        try:
            result = await db.execute(select(Invoice).where(Invoice.id == job.invoice_id))
            invoice = result.scalar_one_or_none()
            # Asked again since the claim: `run_extraction` would read an
            # invoice the reaper failed in between as a new request.
            if invoice is None or not await extraction_jobs.read_is_owed(
                db,
                job.invoice_id,
                pending_since=job.pending_since,
                content_version=job.content_version,
            ):
                logger.info("[extraction] Invoice %s no longer awaits a read", job.invoice_id)
                return
            progress.start(invoice)
            logger.info(
                "[extraction] Starting extraction for invoice %s, attempt %d",
                job.invoice_id,
                job.attempt,
            )
            opts = ExtractionOptions.from_payload(job.options)
            await run_extraction(
                db,
                invoice,
                actor_id=job.actor_id,
                org_settings=org_settings,
                skip_vendor_match=opts.skip_vendor_match,
                suppress_auto_approve=opts.suppress_auto_approve,
                land_in_draft=opts.land_in_draft,
                draft_version=job.content_version,
            )
            # Not the invoice's status: a read that was superseded rolled back,
            # which expired the row, and reading it here would raise.
            logger.info("[extraction] Finished with invoice %s", job.invoice_id)
        except Exception as exc:
            # Class name only — never the raw message. An extraction exception
            # (vision/OCR SDK, GL validation, dup-detect) can carry invoice PII
            # (vendor tax id / bank / address), and no log-redaction filter is
            # installed here.
            logger.error(
                "[extraction] ERROR for invoice %s: %s", job.invoice_id, exc.__class__.__name__
            )
            await db.rollback()
            if job.pending_since is None:
                # A draft has no status to show it by. Its job stays, to be
                # tried again, and is given up on in front of a person.
                raise
            # run_extraction's own error handler transitions to 'failed', but if
            # *that* handler itself blew up we need a fallback, or the invoice
            # stays 'pending'.
            await _fail_invoice_safely(
                db,
                job.invoice_id,
                job.actor_id,
                str(exc),
                reason_code=extraction_failure_reason(exc),
                pending_since=job.pending_since,
            )


async def _fail_invoice_safely(
    db,
    invoice_id: uuid.UUID,
    actor_id: uuid.UUID | None,
    error: str,
    *,
    reason_code: str = "unknown",
    pending_since: datetime | None = None,
) -> None:
    """Best-effort transition to 'failed' if the invoice is still in 'pending',
    and, given ``pending_since``, still waits for this read and not a later one.

    Called as a fallback when ``run_extraction``'s own error handler raised.
    Swallows all exceptions so it never disrupts the caller's cleanup path.
    """
    try:
        from sqlalchemy import select

        from app.models.invoice import Invoice, InvoiceStatus
        from app.services.workflow_engine import transition_invoice

        result = await db.execute(select(Invoice).where(Invoice.id == invoice_id).with_for_update())
        inv = result.scalar_one_or_none()
        if (
            inv
            and inv.status == InvoiceStatus.pending
            and (pending_since is None or inv.pending_since == pending_since)
        ):
            await transition_invoice(
                db,
                inv,
                InvoiceStatus.failed,
                actor_id=actor_id,
                action_name="invoice.extraction_failed_fallback",
                # `reason_code`: the PII-free why a reader is shown
                # (`extraction.extraction_failure_reason`); `error` is for operators.
                details={"error": error, "reason_code": reason_code},
            )
            await db.commit()
            logger.info("[extraction] Fallback: marked invoice %s as failed", invoice_id)
    except Exception as exc:
        logger.error(
            "[extraction] Fallback fail-invoice path errored for invoice %s: %s",
            invoice_id,
            exc.__class__.__name__,
        )

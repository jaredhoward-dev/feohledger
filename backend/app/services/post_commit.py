"""Run best-effort side effects AFTER the caller's transaction commits.

**The problem.** ``workflow_engine.transition_invoice`` mutates the status,
writes the audit row, and then ``await``\\ s the notification fan-out — one email
per recipient, serially, followed by a Slack/Teams POST with a 10-second
``httpx`` timeout. None of that is committed work; the caller commits
afterwards. So a third party's wall-clock latency is charged to an OPEN
transaction, and the two call sites that matter hold row locks across it:
``payment_erp_sync._sync_one_payment`` takes the invoice ``SELECT … FOR UPDATE``
and only commits after the transition returns, and ``review.approve_invoice``
holds ``FOR UPDATE`` on the ``WorkflowInstance``. A hung Slack webhook therefore
held a row lock on a live invoice for up to ten seconds, and N recipients
multiplied the email leg linearly.

**The fix, and why it is shaped like this.** The outbound legs are queued onto
the caller's *session* and fired from SQLAlchemy's ``after_commit`` event —
which runs after the DB has actually committed, so every lock the transaction
held is already released. Nothing at the ~35 ``transition_invoice`` call sites
changes: they keep committing exactly as they do today, and the ordering
guarantee they depend on ("in-app ``Notification`` rows ride the caller's
commit") is untouched, because only the email/chat legs move. Work queued by a
transaction that ROLLS BACK is dropped, which is the correct new semantics: we
no longer email people about a status change that never happened.

**Two execution modes**, and the second is not a fallback for convenience:

* On the app's event loop, jobs are spawned as tasks (strong-referenced until
  done, mirroring ``services/webhooks/dispatch``) so the request returns
  immediately.
* Under a :func:`app.database.dispatch_engine_scope` — a dispatcher worker's
  own short-lived loop, which closes the moment the job returns — a spawned
  task would be abandoned mid-flight, so the jobs are awaited INLINE via
  SQLAlchemy's ``await_only`` (valid here: ``after_commit`` runs inside the
  greenlet that ``await session.commit()`` spawned). That still fixes the
  hazard: the COMMIT has already happened, so no lock is held while it runs.

Best-effort throughout: a job that raises is logged by CLASS NAME only and
never propagates. The transports here raise exceptions that embed exactly what
must not be logged — httpx's ``HTTPStatusError`` carries the request URL, which
for an incoming webhook IS the credential, and ``SMTPRecipientsRefused`` carries
the addresses — so this module never calls ``logger.exception``.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable

from sqlalchemy import event
from sqlalchemy.orm import Session

logger = logging.getLogger(__name__)

# Key under which the pending jobs live on `Session.info`. A list of
# `(name, factory, savepoint)`; `factory` is a zero-arg callable returning the
# coroutine to run, and `savepoint` is the nested transaction (SAVEPOINT) that
# was open when it was queued, or None. A savepoint that rolls back drops only
# the jobs queued inside it (see `_on_after_rollback`). Deliberately a FACTORY,
# not a coroutine object: a queued coroutine that is dropped (rollback) would
# emit a "coroutine was never awaited" warning.
_JOBS_KEY = "_feoh_post_commit_jobs"

# Strong references to in-flight tasks. Without this the only reference is the
# local in `_spawn`, and the event loop's own registry is weak — the task can be
# garbage-collected mid-send.
_tasks: set[asyncio.Task] = set()


def enqueue_post_commit(
    session,
    factory: Callable[[], Awaitable[None]],
    *,
    name: str,
) -> None:
    """Queue `factory` to run once `session`'s transaction commits.

    `session` may be an `AsyncSession` (its `.info` proxies to the underlying
    `Session.info`) or a plain `Session`. Never raises: a session that cannot
    carry the queue runs the job... nowhere, which is the same best-effort
    contract the notification path already has.

    A session with no transaction begun yet gets one here (see
    :func:`_begin_if_idle`), so the job always belongs to a transaction whose
    end decides it: committed, it runs; rolled back or closed, it is dropped.
    """
    try:
        info = session.info
    except Exception:  # noqa: BLE001 — a caller with no usable session
        logger.warning("post-commit: session has no info mapping; dropping job=%s", name)
        return
    _begin_if_idle(session)
    info.setdefault(_JOBS_KEY, []).append((name, factory, _open_savepoint(session)))


def _begin_if_idle(session) -> None:
    """Begin `session`'s transaction if none has begun yet.

    A job queued on an idle session belonged to no transaction: `rollback()`
    there fires no rollback event, so nothing dropped it, and it ran at the
    session's NEXT commit, for whatever that transaction did (decisions §821).
    Beginning is right for every caller, where refusing would break the
    never-raises contract above: it is what the caller's first statement
    would do anyway (SQLAlchemy autobegins), it takes no connection (one is
    checked out lazily, at the first statement), and no caller calls
    `session.begin()` after queueing, the one thing an already begun
    transaction refuses. A stand-in session (a test's MagicMock) has no
    transaction to begin and is left alone.
    """
    sync = getattr(session, "sync_session", session)
    if isinstance(sync, Session) and not sync.in_transaction():
        sync.begin()


def is_post_commit_queued(session, factory: Callable[[], Awaitable[None]]) -> bool:
    """Is `factory` still queued on `session`, waiting for the commit?

    For a caller that wants ONE job per transaction however many times it is
    asked for (invoice_objects batches a bulk delete's folders this way): keep
    the factory, and enqueue a new one only when this says the old one is gone
    — run by a commit, or dropped by a rollback or a rolled-back savepoint.
    """
    jobs = session.info.get(_JOBS_KEY) or []
    return any(queued is factory for _name, queued, _savepoint in jobs)


def queued_post_commit_factories(session) -> list[Callable[[], Awaitable[None]]]:
    """The factories queued on `session` now, oldest first: diff two of these
    to find the jobs one call queued."""
    return [factory for _name, factory, _savepoint in session.info.get(_JOBS_KEY) or []]


def move_post_commit_jobs(source, target, factories: list[Callable[[], Awaitable[None]]]) -> None:
    """Move the jobs `factories` still queued on `source` to `target`'s
    transaction: they run when `target` commits instead, and are dropped if it
    rolls back. For a request that commits two databases in turn, when what a
    job tells someone is only true once the SECOND commit lands (a leave's
    or an erasure's handover notice, decisions §962, §992). A factory no longer queued on `source`
    (dropped by a rolled-back savepoint) is not moved."""
    wanted = {id(factory) for factory in factories}
    jobs = source.info.get(_JOBS_KEY) or []
    moving = [job for job in jobs if id(job[1]) in wanted]
    if not moving:
        return
    source.info[_JOBS_KEY] = [job for job in jobs if id(job[1]) not in wanted]
    for name, factory, _savepoint in moving:
        enqueue_post_commit(target, factory, name=name)


def _open_savepoint(session):
    """The innermost open SAVEPOINT of `session`, or None."""
    sync = getattr(session, "sync_session", session)
    getter = getattr(sync, "get_nested_transaction", None)
    if getter is None:
        return None
    try:
        return getter()
    except Exception:  # noqa: BLE001 — a stand-in session with no transaction API
        return None


def _within(savepoint, rolled_back) -> bool:
    """Was `savepoint` opened inside (or is it) the one that rolled back?"""
    tx = savepoint
    while tx is not None:
        if tx is rolled_back:
            return True
        tx = tx.parent
    return False


def _drain(session: Session) -> list[tuple[str, Callable[[], Awaitable[None]]]]:
    jobs = session.info.pop(_JOBS_KEY, None)
    return [(name, factory) for name, factory, _savepoint in jobs] if jobs else []


async def _guarded(name: str, factory: Callable[[], Awaitable[None]]) -> None:
    try:
        await factory()
    except Exception as exc:  # noqa: BLE001 — best-effort; class name only, no PII
        logger.warning("post-commit job failed job=%s error=%s", name, exc.__class__.__name__)


def _finish_task(task: asyncio.Task) -> None:
    """Release the strong reference and retrieve any exception."""
    _tasks.discard(task)
    if not task.cancelled():
        task.exception()


def _run_jobs(jobs: list[tuple[str, Callable[[], Awaitable[None]]]]) -> None:
    from app.database import in_dispatch_scope

    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        loop = None

    if loop is not None and not in_dispatch_scope():
        for name, factory in jobs:
            task = loop.create_task(_guarded(name, factory), name=f"post-commit-{name}")
            _tasks.add(task)
            task.add_done_callback(_finish_task)
        return

    # No loop we may safely outlive. Run inline — still after the COMMIT, so no
    # lock is held; the cost is latency on a background worker, not a request.
    from sqlalchemy.util import await_only

    for name, factory in jobs:
        try:
            await_only(_guarded(name, factory))
        except Exception as exc:  # noqa: BLE001 — e.g. MissingGreenlet on a sync session
            logger.warning(
                "post-commit job could not run job=%s error=%s", name, exc.__class__.__name__
            )


@event.listens_for(Session, "after_commit")
def _on_after_commit(session: Session) -> None:
    # SQLAlchemy fires this when a SAVEPOINT is released too. Nothing is
    # committed then: the outer transaction is still open, holding its locks,
    # and can still roll back. Running the queue here sent bulk approve's
    # emails (and anything else queued so far) from inside that transaction,
    # one savepoint at a time. The jobs wait for the real commit.
    if session.in_nested_transaction():
        return
    jobs = _drain(session)
    if jobs:
        _run_jobs(jobs)


@event.listens_for(Session, "after_rollback")
def _on_after_rollback(session: Session) -> None:
    # The transition never happened — do not tell anyone it did.
    #
    # SQLAlchemy fires this for a SAVEPOINT rollback too, not only the outer
    # one. Bulk approve runs each row in a savepoint and skips a refused row by
    # rolling just that savepoint back; draining everything here dropped the
    # emails, chat posts and ERP auto-sends of every row approved before it,
    # although their changes still committed. Only the jobs queued inside the
    # rolled-back savepoint go.
    if session.in_nested_transaction():
        rolled_back = session.get_nested_transaction()
        jobs = session.info.get(_JOBS_KEY)
        if jobs:
            session.info[_JOBS_KEY] = [job for job in jobs if not _within(job[2], rolled_back)]
        return
    _drain(session)


@event.listens_for(Session, "after_soft_rollback")
def _on_after_soft_rollback(session: Session, previous_transaction) -> None:  # noqa: ANN001
    if not session.is_active:
        _drain(session)


async def drain_post_commit() -> None:
    """Await every post-commit job currently in flight.

    For TESTS that assert on an outbound side effect (an email adapter spy, a
    chat webhook) right after a commit: the jobs are real tasks now, so without
    this the assertion races them. Production code never needs it — the whole
    point is that the caller does not wait.
    """
    while _tasks:
        await asyncio.gather(*list(_tasks), return_exceptions=True)


# ---------------------------------------------------------------------------
# What a COMMIT of the session's transaction would do now
# ---------------------------------------------------------------------------
# A reader that ends its caller's transaction with a commit, so a slow call
# out holds no pooled connection (the ERP figure read-back, §816), must only
# ever end a transaction that has done nothing but read. Unflushed changes are
# visible on the session (`new` / `dirty` / `deleted`); a write already flushed
# is not, so the session records one here, from its first ORM flush or ORM
# INSERT / UPDATE / DELETE statement until its outermost transaction ends.
# Conservative: a write inside a savepoint that later rolled back still counts.
_WROTE_KEY = "_feoh_transaction_wrote"


@event.listens_for(Session, "after_flush")
def _on_after_flush(session: Session, _flush_context) -> None:  # noqa: ANN001
    # SQLAlchemy only flushes a session with something to write.
    session.info[_WROTE_KEY] = True


@event.listens_for(Session, "do_orm_execute")
def _on_orm_execute(state) -> None:  # noqa: ANN001
    if state.is_insert or state.is_update or state.is_delete:
        state.session.info[_WROTE_KEY] = True


@event.listens_for(Session, "after_transaction_end")
def _on_transaction_end(session: Session, transaction) -> None:  # noqa: ANN001
    if transaction.parent is None:
        session.info.pop(_WROTE_KEY, None)
        # A committed transaction drained its jobs in `after_commit`, which
        # fires first, and a rolled-back one in `after_rollback`. Anything
        # still queued now ended some other way: `close()` (also the end of an
        # `async with` session block) discards the transaction firing only
        # this event, and the queue on `Session.info` would otherwise outlive
        # it and run at the session's next commit (decisions §821).
        _drain(session)


def uncommitted_work(session) -> str | None:
    """Why committing ``session`` now would do more than end a read, or None.

    For a caller about to COMMIT a transaction it believes has only read: a
    pending (unflushed) change, a write already flushed in this transaction,
    a post-commit job queued on it (the commit would run it), or an open
    SAVEPOINT (a nested scope of the caller's, still in progress). ``session``
    may be an ``AsyncSession`` or a ``Session``.
    """
    sync = getattr(session, "sync_session", session)
    if sync.new or sync.dirty or sync.deleted:
        return "unflushed writes"
    if sync.info.get(_WROTE_KEY):
        return "flushed writes"
    if sync.info.get(_JOBS_KEY):
        return "queued post-commit jobs"
    if sync.in_nested_transaction():
        return "an open savepoint"
    return None

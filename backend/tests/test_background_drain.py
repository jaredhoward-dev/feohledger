"""A stopping API lets the in-process jobs it holds finish, bounded (issue #855,
docs/decisions.md §710).

A deploy now stops the old api container only after the new one serves
(deploy/lib.sh feoh_roll_api), and the lifespan shutdown waits for the local
extraction queue, ERP pushes and payment sync-backs before the engines go.
DB-free: the queue and the task sets are driven directly, with real threads and
real tasks, and every wait is on a real signal.
"""

from __future__ import annotations

import asyncio
import queue
import threading
import uuid
from pathlib import Path

import pytest

import app.services.extraction_dispatch as extraction
from app.services import background_drain, erp_dispatch, payment_erp_sync


@pytest.fixture
def fresh_queue(monkeypatch: pytest.MonkeyPatch) -> queue.Queue:
    """Other tests leave jobs in the module's global queue; use our own. The
    drain also closes the queue for good, so it gets its own flag."""
    q: queue.Queue = queue.Queue()
    monkeypatch.setattr(extraction, "_job_queue", q)
    monkeypatch.setattr(extraction, "_draining", threading.Event())
    return q


def _worker_holding(q: queue.Queue, release: threading.Event) -> threading.Thread:
    """A worker that has taken a job and finishes it once ``release`` is set."""
    q.put(("job",))
    taken = threading.Event()

    def run() -> None:
        q.get()
        taken.set()
        release.wait(timeout=10)
        q.task_done()

    t = threading.Thread(target=run, daemon=True)
    t.start()
    assert taken.wait(timeout=5)
    return t


async def test_an_empty_extraction_queue_drains_at_once(fresh_queue: queue.Queue) -> None:
    assert await extraction.drain_local_jobs(timeout=30) == 0


async def test_the_drain_waits_for_a_running_extraction_to_finish(
    fresh_queue: queue.Queue,
) -> None:
    release = threading.Event()
    worker = _worker_holding(fresh_queue, release)

    drain = asyncio.create_task(extraction.drain_local_jobs(timeout=10))
    done, _ = await asyncio.wait({drain}, timeout=0.3)
    assert not done, "the drain returned while a job was still running"
    release.set()

    assert await drain == 0
    worker.join(timeout=5)


async def test_a_job_still_running_at_the_deadline_is_counted(fresh_queue: queue.Queue) -> None:
    release = threading.Event()
    _worker_holding(fresh_queue, release)
    fresh_queue.put(("queued, not started",))
    try:
        # Only the running one: the other's row waits for the next container
        # (decisions §953).
        assert await extraction.drain_local_jobs(timeout=0.05) == 1
        assert fresh_queue.empty()
    finally:
        release.set()


async def test_a_draining_process_takes_no_new_job(
    fresh_queue: queue.Queue, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(extraction.settings, "extraction_mode", "local")
    await extraction.drain_local_jobs(timeout=0)

    await extraction.dispatch_extraction(uuid.uuid4(), uuid.uuid4(), None)
    assert extraction.offer_job(uuid.uuid4(), uuid.uuid4()) is False
    assert fresh_queue.empty()


async def test_a_waiting_job_is_offered_once(
    fresh_queue: queue.Queue, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The sweep sees the whole backlog on every tick."""
    monkeypatch.setattr(extraction, "_ensure_workers", lambda: None)
    monkeypatch.setattr(extraction, "_offered", set())
    invoice_id, org_id = uuid.uuid4(), uuid.uuid4()

    assert extraction.offer_job(invoice_id, org_id) is True
    assert extraction.offer_job(invoice_id, org_id) is False
    assert fresh_queue.qsize() == 1


def test_the_worker_counts_a_job_done_even_when_it_crashes(
    fresh_queue: queue.Queue, monkeypatch: pytest.MonkeyPatch
) -> None:
    """`_process_job` never raises by design; if it ever did, the drain must
    still not wait on a job that is gone."""

    def boom(job: tuple) -> None:
        raise RuntimeError("unexpected")

    monkeypatch.setattr(extraction, "_process_job", boom)
    fresh_queue.put(("job",))
    # The worker exits after its idle timeout; make that immediate.
    real_get = fresh_queue.get
    monkeypatch.setattr(fresh_queue, "get", lambda timeout=None: real_get(timeout=0.05))

    with pytest.raises(RuntimeError):
        extraction._extraction_worker()
    assert fresh_queue.unfinished_tasks == 0


async def test_erp_pushes_and_payment_sync_backs_are_waited_for(
    fresh_queue: queue.Queue, monkeypatch: pytest.MonkeyPatch
) -> None:
    erp_tasks: set[asyncio.Task] = set()
    sync_tasks: set[asyncio.Task] = set()
    monkeypatch.setattr(erp_dispatch, "_dispatch_tasks", erp_tasks)
    monkeypatch.setattr(payment_erp_sync, "_dispatch_tasks", sync_tasks)
    finished: list[str] = []
    gate = asyncio.Event()

    async def job(name: str) -> None:
        await gate.wait()
        finished.append(name)

    erp_tasks.add(asyncio.create_task(job("erp")))
    sync_tasks.add(asyncio.create_task(job("sync")))
    drain = asyncio.create_task(background_drain.drain_background_work(timeout=10))
    done, _ = await asyncio.wait({drain}, timeout=0.3)
    assert not done, "the drain returned while the tasks were still running"
    gate.set()

    assert await drain == 0
    assert sorted(finished) == ["erp", "sync"]


async def test_a_task_started_during_the_drain_is_waited_for_too(
    fresh_queue: queue.Queue, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A push can schedule another (a payment run's sync-back after it)."""
    erp_tasks: set[asyncio.Task] = set()
    monkeypatch.setattr(erp_dispatch, "_dispatch_tasks", erp_tasks)
    monkeypatch.setattr(payment_erp_sync, "_dispatch_tasks", set())
    finished: list[str] = []
    second_gate = asyncio.Event()

    async def second() -> None:
        await second_gate.wait()
        finished.append("second")

    async def first() -> None:
        erp_tasks.add(asyncio.create_task(second()))
        finished.append("first")

    erp_tasks.add(asyncio.create_task(first()))
    drain = asyncio.create_task(background_drain.drain_background_work(timeout=10))
    done, _ = await asyncio.wait({drain}, timeout=0.3)
    assert not done, "the drain returned before the task started during it finished"
    second_gate.set()

    assert await drain == 0
    assert finished == ["first", "second"]


async def test_work_left_at_the_deadline_is_reported_not_waited_on(
    fresh_queue: queue.Queue, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    erp_tasks: set[asyncio.Task] = set()
    monkeypatch.setattr(erp_dispatch, "_dispatch_tasks", erp_tasks)
    monkeypatch.setattr(payment_erp_sync, "_dispatch_tasks", set())
    stuck = asyncio.Event()
    task = asyncio.create_task(stuck.wait())
    erp_tasks.add(task)
    try:
        assert await background_drain.drain_background_work(timeout=0.05) == 1
        assert "ERP push 1" in caplog.text
    finally:
        task.cancel()


async def test_a_failing_drain_never_raises_into_the_shutdown(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def broken(*, timeout: float) -> int:
        raise OSError("boom")

    monkeypatch.setattr(extraction, "drain_local_jobs", broken)
    assert await background_drain.drain_background_work(timeout=1) == 0


def test_the_lifespan_drains_after_the_sweeps_stop_and_before_the_engines_go() -> None:
    src = (Path(__file__).resolve().parents[1] / "app" / "main.py").read_text()
    shutdown = src[src.index("    try:\n        yield\n    finally:") :]
    assert shutdown.count("task.cancel()") == 1
    cancel = shutdown.index("task.cancel()")
    drain = shutdown.index("await drain_background_work()")
    flush = shutdown.index("await drain_detached(")
    dispose = shutdown.index("await dispose_all_engines()")
    assert cancel < drain < flush < dispose

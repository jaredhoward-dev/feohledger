"""Cross-cutting coverage for the SQS/Lambda worker entrypoints.

Dedicated per-handler files already exist (``test_extraction_lambda.py``,
``test_erp_lambda.py``, ``test_audit_lambda.py``, ``test_extraction_reaper.py``)
and cover the happy path, tenant-DB routing, and the short-circuits. This
file backfills the gaps those leave:

  * the error path actually awaits ``db.rollback()`` before re-raising (the
    handlers wrap the service call in ``try/except`` → ``rollback`` → ``raise``;
    existing tests only assert the engine is disposed, not that the in-flight
    transaction is unwound)
  * the SQS ``handler`` batch loop, run for real (no event-loop patch) — empty
    batch, no ``Records`` key, warm-invocation loop reuse, and the partial-batch
    response (``batchItemFailures``) versus the fail-the-batch default
  * event-parsing failures inside ``_process_message`` — a missing required
    key or an unparseable UUID raises (so SQS redelivers / DLQs) rather than
    silently dropping the message
  * the reaper's per-tenant sweep (``_reap_tenant``) — verified through a fully
    mocked session so the transition routes through ``transition_invoice`` with
    ``actor_id=None`` (system action) and the reviewer-facing warning is
    appended; plus the ``run_reaper_loop`` startup/interval wiring.

All DB-free: engines/sessions and the underlying service calls are mocked.
"""

from __future__ import annotations

import json
import uuid
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from app.services import audit_lambda, erp_lambda, extraction_lambda, lambda_runtime

# Fake orgs carry their provider secrets inline; see the fixture.
pytestmark = pytest.mark.usefixtures("provider_store_from_settings")

BASE_URL = "postgresql+asyncpg://u:p@host:5432/feohledger"


# ---------------------------------------------------------------------------
# Shared harness for the two-engine consumers (extraction + erp)
# ---------------------------------------------------------------------------


def _result(scalar):
    r = MagicMock()
    r.scalar_one_or_none = MagicMock(return_value=scalar)
    return r


class _RecordingSession:
    """Async-context-manager session that records rollback awaits."""

    def __init__(self, exec_result) -> None:
        self._exec_result = exec_result
        self.rollback = AsyncMock()
        self.commit = AsyncMock()

    async def __aenter__(self) -> _RecordingSession:
        return self

    async def __aexit__(self, *_args) -> bool:
        return False

    async def execute(self, *_a, **_k):
        return self._exec_result


@contextmanager
def _two_engine_harness(module, service_path, *, org, invoice, service: AsyncMock):
    """Patch a two-engine lambda module (extraction_lambda / erp_lambda)."""
    control_engine = MagicMock(dispose=AsyncMock())
    tenant_engine = MagicMock(dispose=AsyncMock())
    ctrl_session = _RecordingSession(_result(org))
    tenant_session = _RecordingSession(_result(invoice))
    with (
        patch.dict("os.environ", {"DATABASE_URL": BASE_URL}),
        patch.object(
            module,
            "create_async_engine",
            MagicMock(side_effect=[control_engine, tenant_engine]),
        ) as create_engine,
        patch.object(
            module,
            "async_sessionmaker",
            MagicMock(
                side_effect=[
                    MagicMock(return_value=ctrl_session),
                    MagicMock(return_value=tenant_session),
                ]
            ),
        ),
        patch(service_path, service),
    ):
        yield SimpleNamespace(
            create_engine=create_engine,
            control_engine=control_engine,
            tenant_engine=tenant_engine,
            tenant_session=tenant_session,
            service=service,
        )


def _msg(**overrides) -> dict:
    body = {
        "invoice_id": str(uuid.uuid4()),
        "org_id": str(uuid.uuid4()),
        "actor_id": str(uuid.uuid4()),
    }
    body.update(overrides)
    return body


# ---------------------------------------------------------------------------
# Error path: the in-flight transaction is rolled back before re-raise.
# Existing tests only assert engine disposal on failure; the rollback await
# (the thing that unwinds a half-written invoice/extraction) is unverified.
# ---------------------------------------------------------------------------


async def test_extraction_lambda_rolls_back_session_on_error():
    org = SimpleNamespace(id=uuid.uuid4(), db_name="feoh_acme", settings=None)
    invoice = SimpleNamespace(id=uuid.uuid4())
    boom = AsyncMock(side_effect=RuntimeError("extract failed"))
    with _two_engine_harness(
        extraction_lambda,
        "app.services.extraction.run_extraction",
        org=org,
        invoice=invoice,
        service=boom,
    ) as h:
        with pytest.raises(RuntimeError, match="extract failed"):
            await extraction_lambda._process_message(_msg())
    h.tenant_session.rollback.assert_awaited_once()


async def test_erp_lambda_rolls_back_session_on_error():
    org = SimpleNamespace(id=uuid.uuid4(), db_name="feoh_acme", settings=None)
    invoice = SimpleNamespace(id=uuid.uuid4())
    boom = AsyncMock(side_effect=RuntimeError("erp 500"))
    with _two_engine_harness(
        erp_lambda,
        "app.services.erp.send_to_erp_internal",
        org=org,
        invoice=invoice,
        service=boom,
    ) as h:
        with pytest.raises(RuntimeError, match="erp 500"):
            await erp_lambda._process_message(_msg())
    h.tenant_session.rollback.assert_awaited_once()


# ---------------------------------------------------------------------------
# Event-parsing failures inside _process_message — missing key / bad UUID.
# These must raise so SQS redelivers (and ultimately DLQs) the message,
# never swallow it.  This happens BEFORE any engine is created.
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("module", [extraction_lambda, erp_lambda])
async def test_process_message_missing_required_key_raises(module):
    bad = _msg()
    del bad["invoice_id"]
    create_engine = MagicMock()
    with (
        patch.dict("os.environ", {"DATABASE_URL": BASE_URL}),
        patch.object(module, "create_async_engine", create_engine),
    ):
        with pytest.raises(KeyError):
            await module._process_message(bad)
    # Parsing fails before we ever build a DB engine.
    create_engine.assert_not_called()


@pytest.mark.parametrize("module", [extraction_lambda, erp_lambda])
async def test_process_message_unparseable_uuid_raises(module):
    create_engine = MagicMock()
    with (
        patch.dict("os.environ", {"DATABASE_URL": BASE_URL}),
        patch.object(module, "create_async_engine", create_engine),
    ):
        with pytest.raises(ValueError):
            await module._process_message(_msg(invoice_id="not-a-uuid"))
    create_engine.assert_not_called()


async def test_audit_process_message_missing_organization_id_raises():
    """audit_lambda routes on ``organization_id`` — it re-derives the tenant DB
    from the control plane rather than trusting the body's ``tenant_db_name`` —
    so a message lacking the id must raise before an engine is built.

    (It used to route on ``tenant_db_name`` itself: the one place a tenant DB
    name was taken from an input instead of a resolved row at the point of use.)
    """
    body = {
        "correlation_id": str(uuid.uuid4()),
        "action": "payment.voided",
        "entity_type": "payment",
        "entity_id": str(uuid.uuid4()),
        # Present, and deliberately ignored — it cannot substitute for the id.
        "tenant_db_name": "feoh_acme",
    }
    create_engine = MagicMock()
    with (
        patch.dict("os.environ", {"DATABASE_URL": BASE_URL}),
        patch.object(audit_lambda, "create_async_engine", create_engine),
    ):
        with pytest.raises(KeyError):
            await audit_lambda._process_message(body)
    create_engine.assert_not_called()


# ---------------------------------------------------------------------------
# handler() batch loop (app/services/lambda_runtime.py). These run the REAL
# handler on the REAL worker loop: only ``_process_message`` is stubbed and no
# event-loop API is patched. Patching ``get_event_loop`` is what hid the Python
# 3.14 "There is no current event loop" failure of every worker.
# ---------------------------------------------------------------------------

ALL_WORKERS = [extraction_lambda, erp_lambda, audit_lambda]


def _record(message_id: str, body) -> dict:
    return {"messageId": message_id, "body": body if isinstance(body, str) else json.dumps(body)}


def _without_push_token(module, body: dict) -> dict:
    """The ERP worker hands each message its push owner token (decisions §812),
    added from the SQS messageId when the body carries none; the other workers
    pass the body through unchanged. Compare the rest of the body."""
    if module is erp_lambda and isinstance(body, dict):
        return {k: v for k, v in body.items() if k != "push_token"}
    return body


@pytest.fixture
def no_ambient_loop():
    """Start with no current event loop, as a fresh Lambda container on Python
    3.14 does: ``asyncio.get_event_loop()`` raises here instead of creating one."""
    import asyncio

    asyncio.set_event_loop(None)
    lambda_runtime._loop = None
    yield
    if lambda_runtime._loop is not None and not lambda_runtime._loop.is_closed():
        lambda_runtime._loop.close()
    lambda_runtime._loop = None
    asyncio.set_event_loop(None)


@pytest.mark.parametrize("module", ALL_WORKERS)
def test_handler_runs_each_record_on_a_real_loop(module, no_ambient_loop):
    seen: list[dict] = []
    bodies = [_msg(), _msg()]
    event = {"Records": [_record(f"m{i}", b) for i, b in enumerate(bodies)]}
    with patch.object(module, "_process_message", new=AsyncMock(side_effect=seen.append)):
        result = module.handler(event, None)
    assert result == {"batchItemFailures": []}
    assert [_without_push_token(module, b) for b in seen] == bodies
    if module is erp_lambda:
        # A message queued with no token owns its push by its SQS messageId (§812).
        assert [b["push_token"] for b in seen] == ["sqs:m0", "sqs:m1"]


@pytest.mark.parametrize("module", ALL_WORKERS)
def test_handler_reuses_one_loop_across_warm_invocations(module, no_ambient_loop):
    """A warm container's second invocation runs on the same open loop, so a
    loop-bound resource cached at module scope stays usable."""
    import asyncio

    loops: list[asyncio.AbstractEventLoop] = []

    async def _capture(_body):
        loops.append(asyncio.get_running_loop())

    event = {"Records": [_record("m1", _msg())]}
    with patch.object(module, "_process_message", new=_capture):
        module.handler(event, None)
        module.handler(event, None)
    assert len(loops) == 2 and loops[0] is loops[1]
    assert not loops[0].is_closed()


@pytest.mark.parametrize("module", ALL_WORKERS)
def test_handler_empty_batch_processes_nothing(module, no_ambient_loop):
    process = AsyncMock()
    with patch.object(module, "_process_message", new=process):
        assert module.handler({"Records": []}, None) == {"batchItemFailures": []}
        # A malformed event with no ``Records`` key is an empty batch, not a crash.
        assert module.handler({}, None) == {"batchItemFailures": []}
    process.assert_not_awaited()


@pytest.mark.parametrize("module", ALL_WORKERS)
def test_partial_batch_reports_only_the_failed_messages(module, no_ambient_loop):
    """With the trigger's ReportBatchItemFailures on, a failing message is
    reported by id and the rest of the batch still runs — the messages around
    it are acknowledged, not redelivered (a redelivered audit batch would write
    its committed rows a second time)."""
    good1, bad, good2 = _msg(), _msg(), _msg()
    seen: list[dict] = []

    async def _process(body):
        body = _without_push_token(module, body)
        if body == bad:
            raise RuntimeError("boom")
        seen.append(body)

    event = {
        "Records": [
            _record("ok-1", good1),
            _record("bad-1", bad),
            _record("unparseable", "{not json"),
            _record("ok-2", good2),
        ]
    }
    with (
        patch.dict("os.environ", {lambda_runtime.PARTIAL_BATCH_ENV_VAR: "true"}),
        patch.object(module, "_process_message", new=_process),
    ):
        result = module.handler(event, None)
    assert result == {
        "batchItemFailures": [{"itemIdentifier": "bad-1"}, {"itemIdentifier": "unparseable"}]
    }
    assert seen == [good1, good2]


@pytest.mark.parametrize("module", ALL_WORKERS)
def test_without_partial_batch_a_failure_fails_the_invocation(module, no_ambient_loop):
    """Unless the deployment says the trigger reads item failures, returning
    them would make Lambda delete the failed messages (an audit event lost).
    So the default raises, and SQS redelivers the whole batch."""
    event = {"Records": [_record("bad-1", "{not json")]}
    with (
        patch.dict("os.environ", {lambda_runtime.PARTIAL_BATCH_ENV_VAR: ""}),
        patch.object(module, "_process_message", new=AsyncMock()),
    ):
        with pytest.raises(json.JSONDecodeError):
            module.handler(event, None)


def test_partial_batch_without_a_message_id_fails_the_invocation(no_ambient_loop):
    """A record SQS gave no id cannot be reported, so it fails the batch."""
    event = {"Records": [{"body": "{not json"}]}
    with patch.dict("os.environ", {lambda_runtime.PARTIAL_BATCH_ENV_VAR: "true"}):
        with pytest.raises(json.JSONDecodeError):
            audit_lambda.handler(event, None)


# ---------------------------------------------------------------------------
# Reaper: per-tenant sweep (_reap_tenant) — the DB-touching transition logic
# the dedicated reaper file deliberately skips. Fully mocked session.
# ---------------------------------------------------------------------------


class _ReaperSession:
    """Stands in for the tenant session `_reap_tenant` opens.

    Models the two-phase shape the reaper actually uses: the query selects
    `Invoice.id` only, and each row is then re-read under `FOR UPDATE` via
    `.get(...)` and re-checked before it is transitioned. A stub that returned
    ORM objects straight from `execute` would let a regression of that
    claim-and-recheck pass unnoticed.
    """

    def __init__(self, stuck) -> None:
        self._stuck = stuck
        self.commit = AsyncMock()
        self.rollback = AsyncMock()

    async def __aenter__(self) -> _ReaperSession:
        return self

    async def __aexit__(self, *_args) -> bool:
        return False

    async def execute(self, *_a, **_k):
        # `select(Invoice.id)` — ids, not entities.
        scalars = MagicMock()
        scalars.all = MagicMock(return_value=[inv.id for inv in self._stuck])
        return MagicMock(scalars=MagicMock(return_value=scalars))

    async def get(self, _entity, ident, **_kw):
        return next((inv for inv in self._stuck if inv.id == ident), None)


@contextmanager
def _reaper_harness(stuck, transition: AsyncMock):
    from app.services import extraction_reaper

    engine = MagicMock(dispose=AsyncMock())
    session = _ReaperSession(stuck)
    factory = MagicMock(return_value=MagicMock(return_value=session))
    with (
        patch.object(extraction_reaper, "create_async_engine", MagicMock(return_value=engine)),
        patch.object(extraction_reaper, "async_sessionmaker", factory),
        patch.object(extraction_reaper, "_make_tenant_url", MagicMock(return_value="url")),
        patch("app.services.workflow_engine.transition_invoice", transition),
    ):
        yield SimpleNamespace(engine=engine, session=session, transition=transition)


async def test_reap_tenant_transitions_stuck_invoice_as_system_action():
    from app.models.invoice import InvoiceStatus
    from app.services import extraction_reaper

    created = datetime.now(UTC) - timedelta(seconds=900)
    inv = SimpleNamespace(
        id=uuid.uuid4(),
        created_at=created,
        # The reaper measures from the latest entry into `pending` (decisions
        # §634); this invoice entered it when it was created.
        pending_since=created,
        warnings=None,
        status=InvoiceStatus.pending,
    )
    transition = AsyncMock()
    cutoff = datetime.now(UTC) - timedelta(seconds=600)

    with (
        _reaper_harness([inv], transition) as h,
        # A mocked session cannot answer it; `test_extraction_jobs.py` does.
        patch.object(
            extraction_reaper.extraction_jobs, "queue_holds", AsyncMock(return_value=False)
        ),
    ):
        reaped, row_failures = await extraction_reaper._reap_tenant(
            "feoh_acme", cutoff, threshold_seconds=600
        )

    # `_reap_tenant` returns (reaped, row_failures) — the second element is what
    # `sweep_health.failure_count` sums, so a tick that keeps completing while
    # individual rows fail still reports `partial` instead of green.
    assert reaped == 1
    assert row_failures == 0
    transition.assert_awaited_once()
    # Positional: (db, invoice, target_status); target is `failed`.
    assert transition.await_args.args[1] is inv
    assert transition.await_args.args[2] == InvoiceStatus.failed
    kwargs = transition.await_args.kwargs
    # System action — no human actor.
    assert kwargs["actor_id"] is None
    assert kwargs["action_name"] == "invoice.extraction_reaped"
    assert "age_seconds" in kwargs["details"]
    # The configured threshold is recorded on the audit row (commit d6af418 —
    # real threshold_seconds, not a cutoff epoch).
    assert kwargs["details"]["threshold_seconds"] == 600
    # Reviewer-facing warning appended on top of the audit row.
    assert any(w["type"] == "extraction_timeout" for w in inv.warnings)
    assert inv.warnings[-1]["severity"] == "error"
    h.session.commit.assert_awaited_once()
    h.engine.dispose.assert_awaited_once()


async def test_reap_tenant_no_stuck_invoices_does_not_commit():
    from app.services import extraction_reaper

    transition = AsyncMock()
    cutoff = datetime.now(UTC) - timedelta(seconds=600)
    with _reaper_harness([], transition) as h:
        reaped, row_failures = await extraction_reaper._reap_tenant(
            "feoh_acme", cutoff, threshold_seconds=600
        )

    assert reaped == 0
    assert row_failures == 0
    transition.assert_not_awaited()
    h.session.commit.assert_not_awaited()
    # Engine is always disposed (finally), even with nothing to reap.
    h.engine.dispose.assert_awaited_once()


async def test_reap_tenant_disposes_engine_even_on_query_failure():
    """A DB error mid-sweep still disposes the engine (finally) and
    propagates so reap_once counts it as a failed tenant sweep."""
    from app.services import extraction_reaper

    engine = MagicMock(dispose=AsyncMock())

    class _BoomSession:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *_a):
            return False

        async def execute(self, *_a, **_k):
            raise RuntimeError("connection refused")

    with (
        patch.object(extraction_reaper, "create_async_engine", MagicMock(return_value=engine)),
        patch.object(
            extraction_reaper,
            "async_sessionmaker",
            MagicMock(return_value=MagicMock(return_value=_BoomSession())),
        ),
        patch.object(extraction_reaper, "_make_tenant_url", MagicMock(return_value="url")),
    ):
        with pytest.raises(RuntimeError, match="connection refused"):
            await extraction_reaper._reap_tenant(
                "feoh_acme", datetime.now(UTC), threshold_seconds=600
            )
    engine.dispose.assert_awaited_once()


# ---------------------------------------------------------------------------
# Reaper loop wiring: reap_once is driven on the configured interval.
# ---------------------------------------------------------------------------


async def test_run_reaper_loop_sleeps_configured_interval_between_sweeps():
    import asyncio

    from app.services import extraction_reaper, sweep_health

    sleeps: list[float] = []

    async def fake_sleep(secs):
        sleeps.append(secs)
        # Let a couple of iterations run, then break the loop.
        if len(sleeps) >= 2:
            raise asyncio.CancelledError

    # The sleep lives in `sweep_health.run_sweep_loop` now — `run_reaper_loop`
    # delegates its whole body there so each tick's outcome reaches the health
    # registry (decisions §24). Patching the shared runner still pins exactly
    # what this test always asserted: that the reaper is driven on the
    # *configured* interval, which `run_reaper_loop` passes through.
    sweep_health.reset()
    try:
        with (
            patch.object(extraction_reaper, "reap_once", AsyncMock(return_value=SimpleNamespace())),
            patch.object(extraction_reaper.settings, "extraction_reaper_interval_seconds", 42),
            patch.object(sweep_health.asyncio, "sleep", fake_sleep),
        ):
            with pytest.raises(asyncio.CancelledError):
                await extraction_reaper.run_reaper_loop()
    finally:
        # The registry is module-global; this file has no autouse reset fixture
        # (test_sweep_health.py does), so leave it clean for the rest of the shard.
        sweep_health.reset()

    assert sleeps and all(s == 42 for s in sleeps)

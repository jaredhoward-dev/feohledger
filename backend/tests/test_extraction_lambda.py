"""Tests for the SQS-triggered extraction Lambda (extraction_mode = "lambda").

DB-free: the consumer builds a control engine to resolve the tenant DB name,
then a tenant engine to load the invoice and run extraction. We mock both
engines/sessions to assert the orchestration the existing suite never reaches:

  * the tenant engine targets ``org.db_name`` (so a message for org A never
    runs against org B / the control plane) — tenant-isolation-adjacent
  * org-not-found and invoice-not-found short-circuits dispose engines and
    never call run_extraction
  * a run_extraction failure rolls back AND re-raises (so SQS redelivers),
    with both engines disposed in finally
  * the handler SQS batch loop parses each record and reports no item failures
"""

from __future__ import annotations

import json
import uuid
from contextlib import contextmanager
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from app.services import extraction_lambda

BASE_URL = "postgresql+asyncpg://u:p@host:5432/feohledger"
_TENANT_DB = "feoh_" + "acme"


def _body(**overrides) -> dict:
    body = {
        "invoice_id": str(uuid.uuid4()),
        "org_id": str(uuid.uuid4()),
        "actor_id": str(uuid.uuid4()),
    }
    body.update(overrides)
    return body


def _result(scalar):
    r = MagicMock()
    r.scalar_one_or_none = MagicMock(return_value=scalar)
    return r


class _FakeSession:
    def __init__(self, exec_result) -> None:
        self._exec_result = exec_result
        self.rollback = AsyncMock()

    async def __aenter__(self) -> _FakeSession:
        return self

    async def __aexit__(self, *_args) -> bool:
        return False

    async def execute(self, *_a, **_k):
        return self._exec_result


@contextmanager
def _harness(*, org, invoice, run_extraction: AsyncMock | None = None):
    control_engine = MagicMock(dispose=AsyncMock())
    tenant_engine = MagicMock(dispose=AsyncMock())
    ctrl_session = _FakeSession(_result(org))
    tenant_session = _FakeSession(_result(invoice))
    run = run_extraction if run_extraction is not None else AsyncMock()
    with (
        patch.dict("os.environ", {"DATABASE_URL": BASE_URL}),
        patch.object(
            extraction_lambda,
            "create_async_engine",
            MagicMock(side_effect=[control_engine, tenant_engine]),
        ) as create_engine,
        patch.object(
            extraction_lambda,
            "async_sessionmaker",
            MagicMock(
                side_effect=[
                    MagicMock(return_value=ctrl_session),
                    MagicMock(return_value=tenant_session),
                ]
            ),
        ),
        patch("app.services.extraction.run_extraction", run),
    ):
        yield SimpleNamespace(
            create_engine=create_engine,
            control_engine=control_engine,
            tenant_engine=tenant_engine,
            run_extraction=run,
        )


# ---------------------------------------------------------------------------
# happy path
# ---------------------------------------------------------------------------


async def test_process_message_runs_extraction_for_resolved_tenant():
    body = _body()
    invoice = SimpleNamespace(id=uuid.UUID(body["invoice_id"]))
    org = SimpleNamespace(id=uuid.UUID(body["org_id"]), db_name="feoh_acme", settings={})
    with _harness(org=org, invoice=invoice) as h:
        await extraction_lambda._process_message(body)

    h.run_extraction.assert_awaited_once()
    assert h.run_extraction.await_args.args[1] is invoice
    assert h.run_extraction.await_args.kwargs["actor_id"] == uuid.UUID(body["actor_id"])
    h.control_engine.dispose.assert_awaited_once()
    h.tenant_engine.dispose.assert_awaited_once()


async def test_process_message_connects_to_org_db_name_not_control():
    body = _body()
    invoice = SimpleNamespace(id=uuid.UUID(body["invoice_id"]))
    org = SimpleNamespace(id=uuid.UUID(body["org_id"]), db_name="feoh_acme", settings={})
    with _harness(org=org, invoice=invoice) as h:
        await extraction_lambda._process_message(body)
    # Second engine is the tenant one; URL swaps only the db name.
    assert (
        h.create_engine.call_args_list[1].args[0] == "postgresql+asyncpg://u:p@host:5432/feoh_acme"
    )


async def test_process_message_honours_the_re_extraction_options_on_the_body():
    """`lambda` mode must obey the same guards `local` mode does.

    The dispatcher puts `skip_vendor_match` / `suppress_auto_approve` on the SQS
    body for a supplier resubmission. A consumer that ignores them re-links the
    invoice to a different vendor (dropping it out of the supplier's own portal
    list) and re-enters auto-approve — letting a rejected invoice be laundered
    past the reviewer who rejected it. The flags travelling but not being read
    is the failure this pins."""
    body = _body(skip_vendor_match=True, suppress_auto_approve=True, land_in_draft=True)
    invoice = SimpleNamespace(id=uuid.UUID(body["invoice_id"]))
    org = SimpleNamespace(id=uuid.UUID(body["org_id"]), db_name="feoh_acme", settings={})
    with _harness(org=org, invoice=invoice) as h:
        await extraction_lambda._process_message(body)

    kwargs = h.run_extraction.await_args.kwargs
    assert kwargs["skip_vendor_match"] is True
    assert kwargs["suppress_auto_approve"] is True
    # An entry-only uploader's read lands in draft in `lambda` mode too.
    assert kwargs["land_in_draft"] is True


async def test_process_message_passes_the_orgs_settings_to_run_extraction():
    """`lambda` mode must extract under the org's OWN settings.

    Without them `run_extraction` resolves `program_type` to its `platform`
    default, so a BYOK org's documents were read on the platform's model key —
    our bill, and (decisions §253) a counted AI read against that org's plan
    allowance for a read it was supposed to pay its own provider for."""
    body = _body()
    invoice = SimpleNamespace(id=uuid.UUID(body["invoice_id"]))
    byok = {"extraction": {"program_type": "byok", "provider": "openai_vision"}}
    org = SimpleNamespace(id=uuid.UUID(body["org_id"]), db_name=_TENANT_DB, settings=byok)
    with _harness(org=org, invoice=invoice) as h:
        await extraction_lambda._process_message(body)

    assert h.run_extraction.await_args.kwargs["org_settings"] == byok


async def test_process_message_defaults_the_options_off_for_a_legacy_body():
    """A message enqueued before the flags existed must decode to today's
    behaviour, not to the guarded one — an absent key is False, never True."""
    body = _body()
    invoice = SimpleNamespace(id=uuid.UUID(body["invoice_id"]))
    org = SimpleNamespace(id=uuid.UUID(body["org_id"]), db_name="feoh_acme", settings={})
    with _harness(org=org, invoice=invoice) as h:
        await extraction_lambda._process_message(body)

    kwargs = h.run_extraction.await_args.kwargs
    assert kwargs["skip_vendor_match"] is False
    assert kwargs["suppress_auto_approve"] is False
    assert kwargs["land_in_draft"] is False


async def test_process_message_runs_under_a_dispatch_scope_and_drains_it_before_returning():
    """§822: the extraction runs under a `dispatch_engine_scope` bound to the
    handler's own engines, and work a commit hands to the scope's exit (the
    held ERP figure read, §816) runs before `_process_message` returns and
    before the engines are disposed: never as a task the end of the Lambda
    invocation can drop, which stranded the read's mark."""
    from app.database import (
        control_session_factory,
        defer_to_dispatch_scope_exit,
        get_tenant_engine,
        in_dispatch_scope,
    )

    body = _body()
    invoice = SimpleNamespace(id=uuid.UUID(body["invoice_id"]))
    org = SimpleNamespace(id=uuid.UUID(body["org_id"]), db_name=_TENANT_DB, settings={})
    order: list[str] = []
    seen: dict = {}

    async def _run(_db, _invoice, **_kw):
        seen["scoped"] = in_dispatch_scope()
        seen["control"] = control_session_factory()
        seen["tenant_engine"] = get_tenant_engine(_TENANT_DB)

        async def _job() -> None:
            order.append("scope-exit job")

        seen["deferred"] = defer_to_dispatch_scope_exit(_job)

    with _harness(org=org, invoice=invoice, run_extraction=AsyncMock(side_effect=_run)) as h:
        h.tenant_engine.dispose.side_effect = lambda: order.append("tenant dispose")
        h.control_engine.dispose.side_effect = lambda: order.append("control dispose")
        await extraction_lambda._process_message(body)

    assert seen["scoped"] is True and seen["deferred"] is True
    # Resolved to the handler's own engines, never the app-loop globals.
    assert seen["tenant_engine"] is h.tenant_engine
    assert isinstance(seen["control"], _FakeSession)
    assert order == ["scope-exit job", "tenant dispose", "control dispose"]
    assert in_dispatch_scope() is False


# ---------------------------------------------------------------------------
# short-circuits
# ---------------------------------------------------------------------------


async def test_process_message_org_not_found_disposes_and_returns():
    with _harness(org=None, invoice=None) as h:
        await extraction_lambda._process_message(_body())
    h.control_engine.dispose.assert_awaited_once()
    # No tenant engine was ever created (only the control engine was consumed).
    h.tenant_engine.dispose.assert_not_awaited()
    h.run_extraction.assert_not_awaited()
    assert h.create_engine.call_count == 1


async def test_process_message_invoice_not_found_disposes_both_engines():
    org = SimpleNamespace(id=uuid.uuid4(), db_name="feoh_acme", settings={})
    with _harness(org=org, invoice=None) as h:
        await extraction_lambda._process_message(_body())
    h.run_extraction.assert_not_awaited()
    h.control_engine.dispose.assert_awaited_once()
    h.tenant_engine.dispose.assert_awaited_once()


# ---------------------------------------------------------------------------
# failure / redelivery
# ---------------------------------------------------------------------------


async def test_process_message_rolls_back_and_reraises_on_extraction_error():
    org = SimpleNamespace(id=uuid.uuid4(), db_name="feoh_acme", settings={})
    invoice = SimpleNamespace(id=uuid.uuid4())
    boom = AsyncMock(side_effect=RuntimeError("extract failed"))
    with _harness(org=org, invoice=invoice, run_extraction=boom) as h:
        with pytest.raises(RuntimeError, match="extract failed"):
            await extraction_lambda._process_message(_body())
    h.control_engine.dispose.assert_awaited_once()
    h.tenant_engine.dispose.assert_awaited_once()


# ---------------------------------------------------------------------------
# handler batch loop
# ---------------------------------------------------------------------------


def test_handler_processes_each_record_and_reports_no_failures():
    bodies = [_body(), _body()]
    event = {"Records": [{"body": json.dumps(b)} for b in bodies]}
    seen: list[dict] = []
    process = AsyncMock(side_effect=seen.append)
    with patch.object(extraction_lambda, "_process_message", new=process):
        result = extraction_lambda.handler(event, None)
    assert result == {"batchItemFailures": []}
    assert [b["invoice_id"] for b in seen] == [b["invoice_id"] for b in bodies]


# ---------------------------------------------------------------------------
# the post-deploy smoke entry (aws-deploy.yml, decisions §958)
# ---------------------------------------------------------------------------


@pytest.fixture
def fresh_worker_loop():
    """A fresh Lambda container: no current loop until the worker makes one."""
    import asyncio

    from app.services import lambda_runtime

    asyncio.set_event_loop(None)
    lambda_runtime._loop = None
    yield
    if lambda_runtime._loop is not None and not lambda_runtime._loop.is_closed():
        lambda_runtime._loop.close()
    lambda_runtime._loop = None
    asyncio.set_event_loop(None)


def test_the_smoke_entry_loads_the_script_the_image_ships():
    # `parents[2]` of app/services/extraction_lambda.py is backend/, which the
    # image copies whole to its WORKDIR: the same file deploy.sh runs.
    assert extraction_lambda._SMOKE_SCRIPT.is_file()
    assert extraction_lambda._SMOKE_SCRIPT.name == "smoke_extraction.py"
    assert extraction_lambda._SMOKE_SCRIPT.parent.name == "scripts"


def test_the_smoke_event_runs_the_real_smoke_and_reports_its_verdict(
    monkeypatch, fresh_worker_loop
):
    """On the offline adapter outside a deployed environment the script passes
    without checking values; the point here is the wiring: the real script, on
    the real worker loop, its printed lines returned, nothing touched in a DB."""
    from app.config import settings

    monkeypatch.setattr(settings, "anthropic_api_key", "")
    monkeypatch.setattr(settings, "extraction_provider", "mock")
    monkeypatch.setattr(settings, "environment", "development")
    process = AsyncMock()
    with patch.object(extraction_lambda, "_process_message", new=process):
        result = extraction_lambda.handler(dict(extraction_lambda.SMOKE_EVENT), None)
    process.assert_not_awaited()
    assert result["smoke"] == "extraction"
    assert result["passed"] is True, result["log"]
    assert "extraction smoke passed." in result["log"]
    assert any(line.startswith("extraction smoke: adapter: mock") for line in result["log"])


def test_a_failed_smoke_is_reported_not_raised(monkeypatch, fresh_worker_loop):
    """`mock` in a deployed environment is a failure (decisions §699): the
    handler returns passed=false with the diagnosis, and the deploy step fails
    on that, the way deploy.sh fails on the script's exit code."""
    from app.config import settings

    monkeypatch.setattr(settings, "extraction_provider", "mock")
    monkeypatch.setattr(settings, "environment", "production")
    result = extraction_lambda.handler(dict(extraction_lambda.SMOKE_EVENT), None)
    assert result["passed"] is False
    assert any("extraction smoke FAILED" in line for line in result["log"])


@pytest.mark.parametrize(
    "event",
    [
        {"feohledger_smoke": "extraction", "Records": []},
        {"feohledger_smoke": "erp"},
        {"Records": [{"body": json.dumps({"feohledger_smoke": "extraction"})}]},
    ],
)
def test_only_the_exact_smoke_payload_selects_the_smoke(event, fresh_worker_loop):
    """An SQS message can never trigger it: a record body is handed to
    `_process_message` like any other, and an event with anything beside the
    one key is a batch."""
    smoke = MagicMock(side_effect=AssertionError("the smoke must not run"))
    process = AsyncMock()
    with (
        patch.object(extraction_lambda, "run_extraction_smoke", new=smoke),
        patch.object(extraction_lambda, "_process_message", new=process),
    ):
        result = extraction_lambda.handler(event, None)
    assert result == {"batchItemFailures": []}
    smoke.assert_not_called()
    assert process.await_count == len(event.get("Records", []))

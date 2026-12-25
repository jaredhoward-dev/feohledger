"""The durable local extraction queue (decisions §953), on real Postgres.

Two workers, a dead worker and a slow one are played without waiting for a
clock: a lease is aged by an UPDATE, a renewal's timer is a queue the test
feeds, and a read in progress is held on an event.
"""

from __future__ import annotations

import ast
import asyncio
import uuid
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest
from sqlalchemy import delete, func, select, text, update

from app.config import settings
from app.models.exception import Exception as APException
from app.models.extraction_job import ExtractionJob
from app.models.invoice import Invoice, InvoiceExtractionResult, InvoiceLineItem, InvoiceStatus
from app.models.invoice_embedding import InvoiceEmbedding
from app.models.usage import ExtractionUsage
from app.services import (
    draft_version,
    extraction_dispatch,
    extraction_jobs,
    extraction_queue_sweep,
)
from app.services import extraction_reaper as reaper
from app.services.extraction_adapters.base import ExtractedField, ExtractionResult

pytestmark = pytest.mark.asyncio

APP = Path(__file__).resolve().parents[1] / "app"


@pytest.fixture(autouse=True)
def _local_mode(monkeypatch):
    monkeypatch.setattr(settings, "extraction_mode", "local")
    monkeypatch.setattr(settings, "extraction_queue_enabled", True)


async def _queued(realdb, *, status=InvoiceStatus.pending, actor_id=None, queue=True) -> uuid.UUID:
    invoice_id = uuid.uuid4()
    async with realdb.sessionmaker("a")() as s:
        invoice = Invoice(
            id=invoice_id,
            invoice_number="",
            vendor_name="",
            description="",
            amount=Decimal("0"),
            currency="USD",
            status=status,
            organization_id=realdb.info("a").org_id,
            file_key=f"invoices/{invoice_id}.pdf",
        )
        s.add(invoice)
        if queue:
            await extraction_dispatch.queue_extraction(s, invoice, actor_id)
        await s.commit()
    return invoice_id


async def _job(realdb, invoice_id) -> ExtractionJob | None:
    async with realdb.sessionmaker("a")() as s:
        return await s.get(ExtractionJob, invoice_id)


async def _invoice(realdb, invoice_id) -> Invoice:
    async with realdb.sessionmaker("a")() as s:
        return await s.get(Invoice, invoice_id)


async def _count(realdb, model, invoice_id) -> int:
    async with realdb.sessionmaker("a")() as s:
        return (
            await s.execute(
                select(func.count()).select_from(model).where(model.invoice_id == invoice_id)
            )
        ).scalar_one()


async def _set_job(realdb, invoice_id, **values) -> None:
    async with realdb.sessionmaker("a")() as s:
        await s.execute(
            update(ExtractionJob).where(ExtractionJob.invoice_id == invoice_id).values(**values)
        )
        await s.commit()


async def _worker_dies(realdb, invoice_id) -> None:
    """Its lease has run out, unrenewed."""
    await _set_job(realdb, invoice_id, lease_expires_at=func.now() - timedelta(seconds=1))


async def _set_status(realdb, invoice_id, status, **values) -> None:
    async with realdb.sessionmaker("a")() as s:
        await s.execute(
            update(Invoice).where(Invoice.id == invoice_id).values(status=status, **values)
        )
        await s.commit()


class _Model:
    """The paid model. ``hold`` keeps it answering until the test says so."""

    provider_name = "claude_vision"

    def __init__(self, *, hold: bool = False, confidence: float = 0.5):
        self.calls = 0
        self.confidence = confidence
        self.asked = asyncio.Event()
        self.answer = asyncio.Event()
        if not hold:
            self.answer.set()

    async def extract(self, **_kwargs):
        self.calls += 1
        self.asked.set()
        await self.answer.wait()
        return ExtractionResult(
            success=True,
            overall_confidence=self.confidence,
            vendor_name=ExtractedField("Queue Vendor", 0.9),
            invoice_number=ExtractedField(f"Q-{uuid.uuid4().hex[:8]}", 0.9),
            amount=ExtractedField("120.00", 0.9),
            line_items=[],
            provider="claude_vision",
        )


@pytest.fixture
def worker(realdb, monkeypatch):
    """Run one worker's turn at a job, the real `_run_local` over a fake model."""
    monkeypatch.setattr(settings, "database_url", realdb.control_db_url())
    monkeypatch.setattr(settings, "extraction_provider", "claude_vision")
    monkeypatch.setattr(
        "app.services.storage._get_object",
        AsyncMock(return_value=(b"%PDF-1.4 scanned, no text layer", "application/pdf")),
    )

    async def run(invoice_id, model):
        with patch(
            "app.services.extraction_adapters.get_extraction_adapter", lambda _config: model
        ):
            await extraction_dispatch._run_local(invoice_id, realdb.info("a").org_id)

    return run


# --- Writing the job -------------------------------------------------------


async def test_a_job_commits_or_rolls_back_with_its_invoice(realdb):
    actor = uuid.uuid4()
    invoice_id = await _queued(realdb, actor_id=actor)
    job = await _job(realdb, invoice_id)
    assert job.actor_id == actor
    assert job.pending_since == (await _invoice(realdb, invoice_id)).pending_since
    assert (job.attempts, job.lease_token) == (0, None)

    async with realdb.sessionmaker("a")() as s:
        invoice = Invoice(
            invoice_number="",
            vendor_name="",
            amount=Decimal("0"),
            currency=None,
            status=InvoiceStatus.pending,
            organization_id=realdb.info("a").org_id,
        )
        s.add(invoice)
        await extraction_dispatch.queue_extraction(s, invoice, None)
        lost = invoice.id
        await s.rollback()
    assert await _job(realdb, lost) is None


async def test_lambda_mode_records_nothing(realdb, monkeypatch):
    monkeypatch.setattr(settings, "extraction_mode", "lambda")
    assert await _job(realdb, await _queued(realdb)) is None


async def test_a_deleted_invoice_takes_its_job_with_it(realdb):
    invoice_id = await _queued(realdb)
    async with realdb.sessionmaker("a")() as s:
        await s.execute(delete(Invoice).where(Invoice.id == invoice_id))
        await s.commit()
    assert await _job(realdb, invoice_id) is None


def _calls(tree: ast.AST, name: str) -> list[ast.Call]:
    return [
        n
        for n in ast.walk(tree)
        if isinstance(n, ast.Call)
        and (getattr(n.func, "id", None) == name or getattr(n.func, "attr", None) == name)
    ]


def _doors(tree: ast.Module) -> dict[str, str | None]:
    """Every function that dispatches a read, with what is wrong with it.

    In source order it must record the read, commit, then dispatch, with the
    same flags. The recording may sit in a helper of the same module that the
    function calls (email intake's does), at the line of that call.
    """
    functions = [
        n for n in ast.walk(tree) if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))
    ]
    recording = {f.name: calls[0] for f in functions if (calls := _calls(f, "queue_extraction"))}

    def flags(call: ast.Call) -> list[str]:
        return sorted(ast.dump(k) for k in call.keywords)

    doors: dict[str, str | None] = {}
    for f in functions:
        commits = [c.lineno for c in _calls(f, "commit")]
        recorded = [(c.lineno, flags(c)) for c in _calls(f, "queue_extraction")] or [
            (c.lineno, flags(call))
            for name, call in recording.items()
            if name != f.name
            for c in _calls(f, name)
        ]
        for dispatch in _calls(f, "dispatch_extraction"):
            before = [r for r in recorded if r[0] < dispatch.lineno]
            wrong = None
            if not before:
                wrong = "dispatches a read it never recorded"
            elif not any(before[-1][0] < line < dispatch.lineno for line in commits):
                wrong = "does not commit between the two"
            elif before[-1][1] != flags(dispatch):
                wrong = "records and dispatches different flags"
            doors[f.name] = doors.get(f.name) or wrong
    return doors


async def test_every_door_that_dispatches_a_read_records_it_first():
    """A read dispatched without its row never runs in local mode, and one
    recorded with other flags runs with those."""
    doors = {}
    for module in APP.rglob("*.py"):
        for name, wrong in _doors(ast.parse(module.read_text())).items():
            doors[f"{module.name}:{name}"] = wrong
    assert {d.split(":")[0] for d in doors} == {
        "portal.py",
        "workflow.py",
        "email_intake.py",
        "peppol_receive.py",
    }
    assert len(doors) == 7, sorted(doors)
    assert not {d: wrong for d, wrong in doors.items() if wrong}


@pytest.mark.parametrize(
    ("body", "wrong"),
    [
        ("queue_extraction(a=1); db.commit(); dispatch_extraction(a=1)", None),
        ("db.commit(); dispatch_extraction()", "never recorded"),
        ("db.commit(); queue_extraction(); dispatch_extraction()", "not commit between"),
        ("db.commit(); dispatch_extraction(); queue_extraction()", "never recorded"),
        ("queue_extraction(a=1); db.commit(); dispatch_extraction()", "different flags"),
        ("queue_extraction(a=1); db.commit(); dispatch_extraction(a=2)", "different flags"),
    ],
)
async def test_the_door_check_sees_each_mistake(body, wrong):
    source = "def door():\n" + "".join(f"    {line.strip()}\n" for line in body.split(";"))
    found = _doors(ast.parse(source))["door"]
    assert (found is None) if wrong is None else (wrong in found)


async def test_the_upload_door_leaves_a_job_when_the_process_dies_before_dispatch(
    realdb, monkeypatch
):
    """The gap between the commit and the dispatch: the row is already there."""

    async def _stored(org_id, invoice_id, _file):
        return f"{org_id}/{invoice_id}/a.pdf", "http://files/a.pdf", uuid.uuid4().hex * 2

    monkeypatch.setattr("app.api.workflow.upload_invoice_file", _stored)
    monkeypatch.setattr("app.api.workflow.dispatch_extraction", AsyncMock())
    monkeypatch.setattr("app.api.workflow.is_step_enabled", AsyncMock(return_value=True))
    async with realdb.client(key="a", role="ap_clerk") as c:
        resp = await c.post(
            "/api/invoices/upload", files={"file": ("a.pdf", b"%PDF-1.4", "application/pdf")}
        )
    assert resp.status_code == 202, resp.text

    job = await _job(realdb, uuid.UUID(resp.json()["id"]))
    options = extraction_dispatch.ExtractionOptions.from_payload(job.options)
    assert options.land_in_draft and options.suppress_auto_approve


# --- Claiming --------------------------------------------------------------


async def test_two_workers_claiming_at_once_get_one_job(realdb):
    mk = realdb.sessionmaker("a")
    invoice_id = await _queued(realdb)
    claims = await asyncio.gather(*(extraction_jobs.claim(mk, invoice_id) for _ in range(4)))
    assert len([c for c in claims if c]) == 1
    assert (await _job(realdb, invoice_id)).attempts == 1


async def test_a_claim_skips_a_row_another_worker_has_locked(realdb):
    """SKIP LOCKED: it returns while the other's transaction is still open."""
    mk = realdb.sessionmaker("a")
    invoice_id = await _queued(realdb)
    async with mk() as other:
        await other.execute(
            select(ExtractionJob).where(ExtractionJob.invoice_id == invoice_id).with_for_update()
        )
        assert await asyncio.wait_for(extraction_jobs.claim(mk, invoice_id), timeout=10) is None
        await other.rollback()
    assert await extraction_jobs.claim(mk, invoice_id) is not None


async def test_a_job_is_claimed_again_only_once_its_lease_has_run_out(realdb):
    mk = realdb.sessionmaker("a")
    invoice_id = await _queued(realdb)
    first = await extraction_jobs.claim(mk, invoice_id)
    assert await extraction_jobs.claim(mk, invoice_id) is None

    await _worker_dies(realdb, invoice_id)
    second = await extraction_jobs.claim(mk, invoice_id)
    assert (first.attempt, second.attempt) == (1, 2)
    # The first worker, if it lives after all, can neither renew nor end it.
    assert await extraction_jobs.renew(mk, first) is False
    await _set_status(realdb, invoice_id, InvoiceStatus.ready_for_review)
    await extraction_jobs.finish(mk, first)
    assert (await _job(realdb, invoice_id)).lease_token == second.lease_token


async def test_a_renewal_moves_the_deadline(realdb):
    mk = realdb.sessionmaker("a")
    invoice_id = await _queued(realdb)
    job = await extraction_jobs.claim(mk, invoice_id)
    await _worker_dies(realdb, invoice_id)  # late, but nobody else took it
    assert await extraction_jobs.renew(mk, job) is True
    assert await extraction_jobs.claim(mk, invoice_id) is None


@pytest.mark.parametrize("status", [InvoiceStatus.ready_for_review, InvoiceStatus.failed])
async def test_a_job_whose_read_is_over_is_dropped_not_run(realdb, status):
    """A worker that died between its result's commit and the job's delete, or an
    invoice reset by hand while its job waited."""
    invoice_id = await _queued(realdb)
    await _set_status(realdb, invoice_id, status)
    assert await extraction_jobs.claim(realdb.sessionmaker("a"), invoice_id) is None
    assert await _job(realdb, invoice_id) is None


async def test_asking_for_another_read_replaces_the_job(realdb):
    mk = realdb.sessionmaker("a")
    invoice_id = await _queued(realdb)
    old = await extraction_jobs.claim(mk, invoice_id)
    async with mk() as s:
        invoice = await s.get(Invoice, invoice_id, with_for_update=True)
        invoice.status = InvoiceStatus.failed
        await s.flush()
        invoice.status = InvoiceStatus.pending
        await extraction_dispatch.queue_extraction(s, invoice, None, land_in_draft=True)
        await s.commit()

    assert await extraction_jobs.renew(mk, old) is False
    new = await extraction_jobs.claim(mk, invoice_id)
    assert new.attempt == 1
    assert new.pending_since > old.pending_since
    assert new.options["land_in_draft"] is True


async def test_an_invoice_that_keeps_killing_its_worker_is_failed(realdb):
    mk = realdb.sessionmaker("a")
    invoice_id = await _queued(realdb)
    for attempt in range(1, extraction_jobs.MAX_ATTEMPTS + 1):
        assert (await extraction_jobs.claim(mk, invoice_id)).attempt == attempt
        await _worker_dies(realdb, invoice_id)

    assert await extraction_jobs.claim(mk, invoice_id) is None
    assert (await _invoice(realdb, invoice_id)).status == InvoiceStatus.failed
    assert await _job(realdb, invoice_id) is None
    assert await _count(realdb, APException, invoice_id) == 1
    assert await _count(realdb, ExtractionUsage, invoice_id) == 0


async def _exceptions(realdb, invoice_id) -> list[APException]:
    async with realdb.sessionmaker("a")() as s:
        return list(
            (
                await s.execute(select(APException).where(APException.invoice_id == invoice_id))
            ).scalars()
        )


async def test_a_draft_that_keeps_killing_its_worker_is_put_before_a_person(realdb):
    """It has no status to fail to, so the exception is all anyone would see."""
    mk = realdb.sessionmaker("a")
    invoice_id = await _queued(realdb, status=InvoiceStatus.new)
    for _ in range(extraction_jobs.MAX_ATTEMPTS):
        assert await extraction_jobs.claim(mk, invoice_id) is not None
        await _worker_dies(realdb, invoice_id)

    assert await extraction_jobs.claim(mk, invoice_id) is None
    assert (await _invoice(realdb, invoice_id)).status == InvoiceStatus.new
    assert await _job(realdb, invoice_id) is None
    (raised,) = await _exceptions(realdb, invoice_id)
    assert (raised.exception_type, raised.status) == ("extraction_failed", "open")
    assert raised.description_params == {"errorClass": "WorkerStopped"}


async def test_a_drafts_job_is_not_run_a_day_late(realdb):
    """No reaper watches a `new` invoice, so the claim bounds the wait."""
    mk = realdb.sessionmaker("a")
    invoice_id = await _queued(realdb, status=InvoiceStatus.new)
    await _set_job(realdb, invoice_id, queued_at=func.now() - extraction_jobs.MAX_WAIT)
    assert await extraction_jobs.claim(mk, invoice_id) is None
    assert await _job(realdb, invoice_id) is None
    (raised,) = await _exceptions(realdb, invoice_id)
    assert raised.description_params == {"errorClass": "ReadOverdue"}


async def test_a_spent_job_for_a_draft_since_corrected_raises_nothing(realdb):
    mk = realdb.sessionmaker("a")
    invoice_id = await _queued(realdb, status=InvoiceStatus.new)
    await _set_job(realdb, invoice_id, attempts=extraction_jobs.MAX_ATTEMPTS)
    await _set_status(realdb, invoice_id, InvoiceStatus.new, amount=Decimal("900"))
    assert await extraction_jobs.claim(mk, invoice_id) is None
    assert await _job(realdb, invoice_id) is None
    assert await _exceptions(realdb, invoice_id) == []


# --- A draft someone corrects while its read waits or runs (PEPPOL) --------


async def _edit_header(c, invoice_id):
    return await c.patch(f"/api/invoices/{invoice_id}", json={"amount": "900.00"})


async def _edit_lines(c, invoice_id):
    return await c.put(
        f"/api/invoices/{invoice_id}/line-items", json=[{"description": "Keyed", "total": "900.00"}]
    )


async def _swap_file(c, invoice_id):
    return await c.put(
        f"/api/invoices/{invoice_id}/file",
        files={"file": ("b.pdf", b"%PDF-1.4 b", "application/pdf")},
    )


DOORS = pytest.mark.parametrize("edit", [_edit_header, _edit_lines, _swap_file])


async def _content(realdb, invoice_id) -> tuple:
    async with realdb.sessionmaker("a")() as s:
        invoice = await s.get(Invoice, invoice_id)
        lines = (
            await s.execute(
                select(InvoiceLineItem.description, InvoiceLineItem.total).where(
                    InvoiceLineItem.invoice_id == invoice_id
                )
            )
        ).all()
        return invoice.status, invoice.vendor_name, invoice.amount, invoice.file_key, lines


@pytest.fixture
def correct(realdb, monkeypatch):
    """A manager corrects the draft through one of the edit doors."""

    async def _stored(org_id, invoice_id, _file, **_kwargs):
        return f"{org_id}/{invoice_id}/b.pdf", "http://files/b.pdf", uuid.uuid4().hex * 2

    monkeypatch.setattr("app.api.invoices.upload_invoice_file", _stored)

    async def run(edit, invoice_id):
        async with realdb.client(key="a", role="ap_manager") as c:
            resp = await edit(c, invoice_id)
        assert resp.status_code == 200, resp.text
        return await _content(realdb, invoice_id)

    return run


@DOORS
async def test_a_draft_corrected_before_the_claim_is_not_read(realdb, worker, correct, edit):
    invoice_id = await _queued(realdb, status=InvoiceStatus.new)
    corrected = await correct(edit, invoice_id)
    model = _Model(confidence=1.0)
    await worker(invoice_id, model)

    assert model.calls == 0
    assert await _content(realdb, invoice_id) == corrected
    assert corrected[0] == InvoiceStatus.new
    assert await _job(realdb, invoice_id) is None


@DOORS
async def test_a_draft_corrected_while_it_is_read_keeps_the_correction(
    realdb, worker, correct, edit
):
    """The check that decides is the one under the row lock, at the write."""
    invoice_id = await _queued(realdb, status=InvoiceStatus.new)
    model = _Model(hold=True, confidence=1.0)
    reading = asyncio.create_task(worker(invoice_id, model))
    try:
        await asyncio.wait_for(model.asked.wait(), timeout=30)
        corrected = await correct(edit, invoice_id)
    finally:
        model.answer.set()
        await reading

    assert model.calls == 1
    assert await _content(realdb, invoice_id) == corrected
    assert await _job(realdb, invoice_id) is None
    assert await _count(realdb, InvoiceExtractionResult, invoice_id) == 0
    assert await _count(realdb, ExtractionUsage, invoice_id) == 1  # the provider was asked


async def test_an_old_read_ending_late_leaves_the_newer_one_waiting(realdb, worker):
    """The `pending` counterpart: its invoice was sent for another read meanwhile."""
    invoice_id = await _queued(realdb)
    model = _Model(hold=True)
    reading = asyncio.create_task(worker(invoice_id, model))
    try:
        await asyncio.wait_for(model.asked.wait(), timeout=30)
        async with realdb.sessionmaker("a")() as s:
            invoice = await s.get(Invoice, invoice_id, with_for_update=True)
            invoice.status = InvoiceStatus.failed
            await s.flush()
            invoice.status = InvoiceStatus.pending
            await extraction_dispatch.queue_extraction(s, invoice, None)
            await s.commit()
    finally:
        model.answer.set()
        await reading

    assert (await _invoice(realdb, invoice_id)).status == InvoiceStatus.pending
    assert (await _job(realdb, invoice_id)).attempts == 0


async def test_a_draft_nobody_touched_is_read(realdb, worker):
    invoice_id = await _queued(realdb, status=InvoiceStatus.new)
    async with realdb.sessionmaker("a")() as s:  # the app's own bookkeeping
        await s.execute(update(Invoice).where(Invoice.id == invoice_id).values(warnings=[]))
        await s.commit()
    await worker(invoice_id, _Model())
    status, vendor, amount, _key, _lines = await _content(realdb, invoice_id)
    assert (status, vendor, amount) == (
        InvoiceStatus.ready_for_review,
        "Queue Vendor",
        Decimal("120"),
    )


async def test_a_drafts_failed_read_raises_an_exception_and_leaves_the_draft(realdb, worker):
    invoice_id = await _queued(realdb, status=InvoiceStatus.new)
    model = _Model()
    model.extract = AsyncMock(side_effect=ValueError("unreadable"))
    await worker(invoice_id, model)
    assert (await _invoice(realdb, invoice_id)).status == InvoiceStatus.new
    assert await _job(realdb, invoice_id) is None
    (raised,) = await _exceptions(realdb, invoice_id)
    assert raised.description_params == {"errorClass": "ValueError"}


async def test_a_drafts_read_that_breaks_beyond_recording_is_tried_again(realdb, worker):
    invoice_id = await _queued(realdb, status=InvoiceStatus.new)
    with patch("app.services.extraction.run_extraction", AsyncMock(side_effect=OSError)):
        with pytest.raises(OSError):
            await worker(invoice_id, _Model())
    assert (await _job(realdb, invoice_id)).attempts == 1


async def test_every_field_the_edit_form_takes_is_part_of_a_drafts_version():
    from app.schemas.invoice import InvoiceUpdate

    editable = {"vendor_name" if f == "vendor" else f for f in InvoiceUpdate.model_fields}
    assert editable - {"expected_updated_at"} <= set(draft_version.HEADER_FIELDS)
    # Not content: the row's identity.
    assert set(InvoiceLineItem.__table__.columns.keys()) - set(draft_version.LINE_FIELDS) == {
        "id",
        "invoice_id",
        "created_at",
        "updated_at",
    }


# --- Reading under the lease -----------------------------------------------


async def test_a_dead_workers_job_is_read_once_by_the_next(realdb, worker):
    """The deploy: the old container claimed it and died before its result
    committed; the new one finds it and finishes it, metered once."""
    invoice_id = await _queued(realdb)
    await extraction_jobs.claim(realdb.sessionmaker("a"), invoice_id)
    model = _Model()

    await worker(invoice_id, model)
    assert model.calls == 0, "still leased: it may be alive"

    await _worker_dies(realdb, invoice_id)
    await worker(invoice_id, model)
    await worker(invoice_id, model)  # a second offer of the same job

    assert model.calls == 1
    assert (await _invoice(realdb, invoice_id)).status == InvoiceStatus.ready_for_review
    assert await _job(realdb, invoice_id) is None
    assert await _count(realdb, ExtractionUsage, invoice_id) == 1
    assert await _count(realdb, InvoiceExtractionResult, invoice_id) == 1


async def test_a_worker_that_died_after_its_commit_is_not_repeated(realdb, worker, monkeypatch):
    invoice_id = await _queued(realdb)
    model = _Model()
    with monkeypatch.context() as m:
        m.setattr(extraction_jobs, "finish", AsyncMock(side_effect=RuntimeError("killed")))
        with pytest.raises(RuntimeError):
            await worker(invoice_id, model)
    await _worker_dies(realdb, invoice_id)

    await worker(invoice_id, model)
    assert model.calls == 1
    assert await _job(realdb, invoice_id) is None
    assert await _count(realdb, ExtractionUsage, invoice_id) == 1


async def _open_transactions(realdb) -> int:
    async with realdb.sessionmaker("a")() as s:
        return (
            await s.execute(
                text(
                    "SELECT count(*) FROM pg_stat_activity "
                    "WHERE datname = current_database() AND pid <> pg_backend_pid() "
                    "AND xact_start IS NOT NULL AND backend_type = 'client backend'"
                )
            )
        ).scalar_one()


async def test_nothing_is_held_open_while_the_model_answers(realdb, worker, monkeypatch):
    """No transaction (so no row lock) is open in the tenant while the embedding
    provider or the model answers, and the lease can be renewed over the
    engine's one connection."""
    open_while_embedding = []

    class Embedder:
        async def embed(self, _text):
            open_while_embedding.append(await _open_transactions(realdb))
            return SimpleNamespace(vector=[0.1] * InvoiceEmbedding.embedding.type.dim)

    monkeypatch.setattr(settings, "rag_enabled", True)
    monkeypatch.setattr("app.services.rag.read_invoice_text", AsyncMock(return_value="a bill"))
    for module in ("rag", "duplicate_detection"):
        monkeypatch.setattr(f"app.services.{module}.get_embedding_adapter", Embedder)

    invoice_id = await _queued(realdb)
    model = _Model(hold=True)
    reading = asyncio.create_task(worker(invoice_id, model))
    try:
        await asyncio.wait_for(model.asked.wait(), timeout=30)
        assert await _open_transactions(realdb) == 0
        assert await extraction_jobs.claim(realdb.sessionmaker("a"), invoice_id) is None
    finally:
        model.answer.set()
        await reading
    assert (await _invoice(realdb, invoice_id)).status == InvoiceStatus.ready_for_review
    # Asked once, for the examples and the duplicate search alike.
    assert open_while_embedding == [0]


async def test_a_worker_whose_job_was_taken_stops_reading(realdb, worker, monkeypatch):
    """It came back after its lease ran out and another worker had started:
    it stops, writes nothing and meters nothing."""
    ticks: asyncio.Queue = asyncio.Queue()
    real = extraction_jobs.keep_lease

    def keep(*args, **kwargs):
        return real(*args, **kwargs, wait=lambda _seconds: ticks.get())

    monkeypatch.setattr(extraction_jobs, "keep_lease", keep)
    invoice_id = await _queued(realdb)
    slow = _Model(hold=True)
    reading = asyncio.create_task(worker(invoice_id, slow))
    await asyncio.wait_for(slow.asked.wait(), timeout=30)

    await _worker_dies(realdb, invoice_id)
    taken = await extraction_jobs.claim(realdb.sessionmaker("a"), invoice_id)
    ticks.put_nowait(None)
    await asyncio.wait_for(reading, timeout=30)

    assert (await _invoice(realdb, invoice_id)).status == InvoiceStatus.pending
    assert (await _job(realdb, invoice_id)).lease_token == taken.lease_token
    assert await _count(realdb, ExtractionUsage, invoice_id) == 0


async def test_a_read_that_breaks_beyond_recording_is_tried_again(realdb, worker, monkeypatch):
    """The read and both failure handlers raise (the database went away): the
    job stays, instead of an invoice left `pending` with nothing to read it."""
    invoice_id = await _queued(realdb)
    with monkeypatch.context() as m:
        m.setattr("app.services.extraction.run_extraction", AsyncMock(side_effect=OSError))
        m.setattr(extraction_dispatch, "_fail_invoice_safely", AsyncMock())
        await worker(invoice_id, _Model())
    assert (await _job(realdb, invoice_id)).attempts == 1

    await _worker_dies(realdb, invoice_id)
    await worker(invoice_id, _Model())
    assert (await _invoice(realdb, invoice_id)).status == InvoiceStatus.ready_for_review


# --- Keeping the lease -----------------------------------------------------


class _Timer:
    """Drives `keep_lease`: every wait advances the clock, up to ``rounds``."""

    def __init__(self, rounds: int):
        self.now, self.rounds = 0.0, rounds

    async def wait(self, seconds: float) -> None:
        if self.rounds == 0:
            raise asyncio.CancelledError
        self.rounds -= 1
        self.now += seconds

    def clock(self) -> float:
        return self.now


async def _keep(renew, *, rounds=20, reading=True, taken=True) -> tuple[_Timer, int]:
    job = extraction_jobs.ClaimedJob(uuid.uuid4(), None, {}, None, uuid.uuid4(), 1)
    timer, stops = _Timer(rounds), []
    with (
        patch.object(extraction_jobs, "renew", renew),
        patch.object(extraction_jobs, "_another_worker_has_it", AsyncMock(return_value=taken)),
    ):
        try:
            await extraction_jobs.keep_lease(
                None,
                job,
                reading=lambda: reading,
                give_way=lambda: stops.append(1),
                wait=timer.wait,
                clock=timer.clock,
            )
        except asyncio.CancelledError:
            pass
    return timer, len(stops)


async def test_a_slow_living_worker_keeps_its_job():
    renew = AsyncMock(return_value=True)
    timer, stops = await _keep(renew, rounds=50)
    assert timer.now > 5 * extraction_jobs.LEASE_SECONDS
    assert (renew.await_count, stops) == (50, 0)


async def test_a_worker_that_cannot_renew_stops_before_the_lease_runs_out():
    timer, stops = await _keep(AsyncMock(side_effect=OSError))
    assert stops == 1
    # One more renewal may have been hanging for its whole limit.
    assert timer.now + extraction_jobs.RENEW_SECONDS < extraction_jobs.LEASE_SECONDS


async def test_a_missed_renewal_or_two_is_not_a_lost_lease():
    renew = AsyncMock(side_effect=[OSError, OSError, True, OSError, OSError, True])
    _, stops = await _keep(renew, rounds=6)
    assert stops == 0


@pytest.mark.parametrize(
    ("reading", "taken"),
    [(False, True), (True, False)],
    ids=["result already decided", "invoice moved on"],
)
async def test_a_lost_lease_does_not_always_stop_the_read(reading, taken):
    _, stops = await _keep(AsyncMock(return_value=False), reading=reading, taken=taken)
    assert stops == 0


# --- The reaper ------------------------------------------------------------


async def _reap(realdb) -> int:
    reaped, failed = await reaper._reap_tenant(
        realdb.info("a").db_name, datetime.now(UTC) - timedelta(seconds=600), threshold_seconds=600
    )
    assert failed == 0
    return reaped


async def _pending_for_an_hour(realdb, *, queue=True) -> uuid.UUID:
    invoice_id = await _queued(realdb, queue=queue)
    since = datetime.now(UTC) - timedelta(hours=1)
    async with realdb.sessionmaker("a")() as s:
        await s.execute(update(Invoice).where(Invoice.id == invoice_id).values(pending_since=since))
        await s.commit()
    await _set_job(realdb, invoice_id, pending_since=since, queued_at=since)
    return invoice_id


async def test_the_reaper_leaves_a_waiting_job_and_a_dead_workers_job(realdb):
    waiting = await _pending_for_an_hour(realdb)
    orphaned = await _pending_for_an_hour(realdb)
    await extraction_jobs.claim(realdb.sessionmaker("a"), orphaned)
    await _worker_dies(realdb, orphaned)

    assert await _reap(realdb) == 0
    for invoice_id in (waiting, orphaned):
        assert (await _invoice(realdb, invoice_id)).status == InvoiceStatus.pending


async def test_the_reaper_times_a_running_read_from_its_claim(realdb):
    invoice_id = await _pending_for_an_hour(realdb)
    await extraction_jobs.claim(realdb.sessionmaker("a"), invoice_id)
    assert await _reap(realdb) == 0, "it waited an hour but has only just started"

    await _set_job(realdb, invoice_id, claimed_at=func.now() - timedelta(seconds=700))
    assert await _reap(realdb) == 1
    assert (await _invoice(realdb, invoice_id)).status == InvoiceStatus.failed
    assert await _job(realdb, invoice_id) is None


async def test_the_reaper_takes_what_no_queue_will_run(realdb, monkeypatch):
    """No job, a job nothing worked for a day, and any job once the mode is
    lambda or the queue sweep is off."""
    await _pending_for_an_hour(realdb, queue=False)
    old = await _pending_for_an_hour(realdb)
    await _set_job(realdb, old, queued_at=func.now() - extraction_jobs.MAX_WAIT)
    assert await _reap(realdb) == 2

    await _pending_for_an_hour(realdb)
    monkeypatch.setattr(settings, "extraction_mode", "lambda")
    assert await _reap(realdb) == 1

    await _pending_for_an_hour(realdb)
    monkeypatch.setattr(settings, "extraction_mode", "local")
    monkeypatch.setattr(settings, "extraction_queue_enabled", False)
    assert await _reap(realdb) == 1


async def test_a_worker_does_not_read_an_invoice_reaped_after_its_claim(realdb, worker):
    invoice_id = await _queued(realdb)
    real = extraction_jobs.claim

    async def claim_then_reaped(sessions, claimed_id):
        job = await real(sessions, claimed_id)
        await _set_status(realdb, claimed_id, InvoiceStatus.failed)
        return job

    model = _Model()
    with patch.object(extraction_jobs, "claim", claim_then_reaped):
        await worker(invoice_id, model)
    assert model.calls == 0
    assert (await _invoice(realdb, invoice_id)).status == InvoiceStatus.failed


# --- The sweep -------------------------------------------------------------


async def test_the_sweep_offers_free_jobs_and_leaves_held_ones(realdb):
    waiting, orphaned, held = [await _queued(realdb) for _ in range(3)]
    mk = realdb.sessionmaker("a")
    for invoice_id in (orphaned, held):
        await extraction_jobs.claim(mk, invoice_id)
    await _worker_dies(realdb, orphaned)

    offered = []
    with patch.object(
        extraction_queue_sweep, "offer_job", lambda *job: offered.append(job) or True
    ):
        result = await extraction_queue_sweep.offer_waiting_jobs_once()
    org_id = realdb.info("a").org_id
    assert sorted(offered) == sorted([(waiting, org_id), (orphaned, org_id)])
    assert result.jobs_offered == 2


async def test_a_sweep_tick_does_nothing_in_lambda_mode(realdb, monkeypatch):
    await _queued(realdb)
    monkeypatch.setattr(settings, "extraction_mode", "lambda")
    result = await extraction_queue_sweep.offer_waiting_jobs_once()
    assert (result.tenants_scanned, result.jobs_offered) == (0, 0)


async def test_a_broken_reads_fallback_leaves_a_later_read_alone(realdb):
    """Its error handler broke too, and meanwhile the invoice was sent to be
    read again: failing it now would throw the later read's answer away."""
    invoice_id = await _queued(realdb)
    first = (await _invoice(realdb, invoice_id)).pending_since
    later = first + timedelta(minutes=5)
    await _set_status(realdb, invoice_id, InvoiceStatus.pending, pending_since=later)
    for since, ends in ((first, InvoiceStatus.pending), (later, InvoiceStatus.failed)):
        async with realdb.sessionmaker("a")() as s:
            await extraction_dispatch._fail_invoice_safely(
                s, invoice_id, None, "boom", pending_since=since
            )
        assert (await _invoice(realdb, invoice_id)).status == ends

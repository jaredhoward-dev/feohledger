"""A person's edit and the AI read of the same invoice (decisions §996).

A read replaces the header and the lines when it lands, so an edit saved to a
``pending`` invoice disappeared under it. The edit doors now refuse while a read
is under way or still to come, and only then: an invoice whose read is lost,
overdue, reset, failed or paused stays a person's to correct.

Real Postgres, the real worker over a fake model held on an event.
"""

from __future__ import annotations

import asyncio
import uuid
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from unittest.mock import AsyncMock, patch

import pytest
from sqlalchemy import func, select, update

from app.config import settings
from app.models.extraction_job import ExtractionJob
from app.models.invoice import Invoice, InvoiceLineItem, InvoiceStatus
from app.models.vendor import Vendor
from app.models.vendor_priors import VendorExtractionPrior
from app.services import extraction_dispatch, extraction_jobs
from app.services.approval_chain import violates_segregation
from app.services.extraction_adapters.base import ExtractedField, ExtractionResult

pytestmark = pytest.mark.asyncio

CODE = "invoice_still_extracting"
LINES = [{"description": "Keyed by hand", "quantity": "1", "unit_price": "77.00", "total": "77.00"}]


@pytest.fixture(autouse=True)
def _local_mode(monkeypatch):
    monkeypatch.setattr(settings, "extraction_mode", "local")
    monkeypatch.setattr(settings, "extraction_queue_enabled", True)


async def _pending(realdb, *, queue: bool = True, **fields) -> uuid.UUID:
    """An invoice waiting for its read, with its queue row unless ``queue`` is off."""
    invoice_id = uuid.uuid4()
    async with realdb.sessionmaker("a")() as s:
        invoice = Invoice(
            currency=fields.pop("currency", "USD"),
            **{
                "id": invoice_id,
                "invoice_number": "",
                "vendor_name": "",
                "description": "",
                "amount": Decimal("0"),
                "status": InvoiceStatus.pending,
                "organization_id": realdb.info("a").org_id,
                "file_key": f"invoices/{invoice_id}.pdf",
                **fields,
            },
        )
        s.add(invoice)
        if queue:
            await extraction_dispatch.queue_extraction(s, invoice, None)
        await s.commit()
    return invoice_id


async def _invoice(realdb, invoice_id) -> Invoice:
    async with realdb.sessionmaker("a")() as s:
        return await s.get(Invoice, invoice_id)


async def _job(realdb, invoice_id) -> ExtractionJob | None:
    async with realdb.sessionmaker("a")() as s:
        return await s.get(ExtractionJob, invoice_id)


async def _line_descriptions(realdb, invoice_id) -> list[str]:
    async with realdb.sessionmaker("a")() as s:
        rows = await s.execute(
            select(InvoiceLineItem.description).where(InvoiceLineItem.invoice_id == invoice_id)
        )
        return list(rows.scalars())


async def _set_job(realdb, invoice_id, **values) -> None:
    async with realdb.sessionmaker("a")() as s:
        await s.execute(
            update(ExtractionJob).where(ExtractionJob.invoice_id == invoice_id).values(**values)
        )
        await s.commit()


async def _pending_for(realdb, invoice_id, age: timedelta) -> None:
    """Age this spell in ``pending``, and the job written for it."""
    since = datetime.now(UTC) - age
    async with realdb.sessionmaker("a")() as s:
        await s.execute(update(Invoice).where(Invoice.id == invoice_id).values(pending_since=since))
        await s.execute(
            update(ExtractionJob)
            .where(ExtractionJob.invoice_id == invoice_id)
            .values(pending_since=since)
        )
        await s.commit()


async def _patch(realdb, invoice_id, **body):
    async with realdb.client(key="a", role="ap_manager") as c:
        return await c.patch(f"/api/invoices/{invoice_id}", json=body)


async def _put_lines(realdb, invoice_id):
    async with realdb.client(key="a", role="ap_manager") as c:
        return await c.put(f"/api/invoices/{invoice_id}/line-items", json=LINES)


async def _edit_verdict(realdb, invoice_id):
    async with realdb.client(key="a", role="ap_manager") as c:
        resp = await c.get(f"/api/invoices/{invoice_id}/review-actions")
    assert resp.status_code == 200, resp.text
    return resp.json()["edit_financials"]


class _Model:
    """The paid model, answering only once the test lets it."""

    provider_name = "claude_vision"

    def __init__(self):
        self.calls = 0
        self.asked = asyncio.Event()
        self.answer = asyncio.Event()

    async def extract(self, **_kwargs):
        self.calls += 1
        self.asked.set()
        await self.answer.wait()
        return ExtractionResult(
            success=True,
            overall_confidence=0.5,
            vendor_name=ExtractedField("Read Vendor", 0.9),
            invoice_number=ExtractedField(f"READ-{uuid.uuid4().hex[:8]}", 0.9),
            amount=ExtractedField("120.00", 0.9),
            line_items=[],
            provider="claude_vision",
        )


@pytest.fixture
def worker(realdb, monkeypatch):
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


async def test_an_edit_during_the_read_is_refused_and_one_after_it_stands(realdb, worker):
    invoice_id = await _pending(realdb)
    model = _Model()
    read = asyncio.create_task(worker(invoice_id, model))
    try:
        await asyncio.wait_for(model.asked.wait(), 30)
        header = await _patch(realdb, invoice_id, vendor="Hand Vendor", amount="77.00")
        note = await _patch(realdb, invoice_id, description="only a note")
        lines = await _put_lines(realdb, invoice_id)
        verdict = await _edit_verdict(realdb, invoice_id)
    finally:
        model.answer.set()
        await read

    landed = await _invoice(realdb, invoice_id)
    assert (landed.vendor_name, landed.amount) == ("Read Vendor", Decimal("120.00"))
    # An accepted edit would have been lost here, with nothing to say so.
    for resp in (header, note, lines):
        assert resp.status_code == 409, resp.text
        assert resp.json()["detail"]["code"] == CODE
    assert verdict == header.json()["detail"]

    assert await _edit_verdict(realdb, invoice_id) is None
    after = await _patch(realdb, invoice_id, vendor="Hand Vendor", amount="77.00")
    assert after.status_code == 200, after.text
    assert (await _put_lines(realdb, invoice_id)).status_code == 200
    row = await _invoice(realdb, invoice_id)
    assert (row.vendor_name, row.amount) == ("Hand Vendor", Decimal("77.00"))
    assert await _line_descriptions(realdb, invoice_id) == ["Keyed by hand"]


async def _never_claimed(_realdb, _invoice_id, _monkeypatch):
    return None


async def _worker_died(realdb, invoice_id, _monkeypatch):
    """Its lease ran out: another worker takes the read up."""
    await _set_job(
        realdb,
        invoice_id,
        attempts=1,
        claimed_at=func.now() - timedelta(minutes=5),
        lease_token=uuid.uuid4(),
        lease_expires_at=func.now() - timedelta(seconds=1),
    )


async def _slow_worker(realdb, invoice_id, _monkeypatch):
    """Past the reaper's limit, but the worker still renews: its read may land."""
    await _pending_for(realdb, invoice_id, timedelta(hours=1))
    await _set_job(
        realdb,
        invoice_id,
        attempts=1,
        claimed_at=func.now() - timedelta(hours=1),
        lease_token=uuid.uuid4(),
        lease_expires_at=func.now() + timedelta(minutes=2),
    )


async def _long_queue(realdb, invoice_id, _monkeypatch):
    await _pending_for(realdb, invoice_id, timedelta(hours=1))
    await _set_job(realdb, invoice_id, queued_at=func.now() - timedelta(hours=1))


async def _sweep_off(_realdb, _invoice_id, monkeypatch):
    """Only the process that queued it will run it, so it has the reaper's limit."""
    monkeypatch.setattr(settings, "extraction_queue_enabled", False)


@pytest.mark.parametrize(
    "state", [_never_claimed, _worker_died, _slow_worker, _long_queue, _sweep_off]
)
async def test_a_read_still_to_come_refuses_the_edit(realdb, monkeypatch, state):
    invoice_id = await _pending(realdb)
    await state(realdb, invoice_id, monkeypatch)
    resp = await _patch(realdb, invoice_id, vendor="Hand Vendor")
    assert resp.status_code == 409, resp.text
    assert resp.json()["detail"]["code"] == CODE
    assert (await _edit_verdict(realdb, invoice_id))["code"] == CODE
    assert await _job(realdb, invoice_id) is not None, "a refusal leaves the read alone"


async def _stuck_queue(realdb, invoice_id, _monkeypatch):
    await _pending_for(realdb, invoice_id, timedelta(hours=25))
    await _set_job(realdb, invoice_id, queued_at=func.now() - extraction_jobs.MAX_WAIT)


async def _overdue_with_the_sweep_off(realdb, invoice_id, monkeypatch):
    monkeypatch.setattr(settings, "extraction_queue_enabled", False)
    await _pending_for(realdb, invoice_id, timedelta(hours=1))


@pytest.mark.parametrize("state", [_stuck_queue, _overdue_with_the_sweep_off])
async def test_a_read_given_up_on_does_not_hold_the_invoice_nor_land_later(
    realdb, worker, monkeypatch, state
):
    invoice_id = await _pending(realdb)
    await state(realdb, invoice_id, monkeypatch)
    assert await _edit_verdict(realdb, invoice_id) is None

    # A save that is itself refused gives nothing up.
    refused = await _patch(realdb, invoice_id, currency="nope")
    assert refused.status_code == 422, refused.text
    assert await _job(realdb, invoice_id) is not None

    resp = await _patch(realdb, invoice_id, vendor="Hand Vendor", amount="77.00")
    assert resp.status_code == 200, resp.text
    # The queue comes back to life: the abandoned read must not land on the edit.
    model = _Model()
    model.answer.set()
    await worker(invoice_id, model)
    row = await _invoice(realdb, invoice_id)
    assert (row.vendor_name, row.amount, model.calls) == ("Hand Vendor", Decimal("77.00"), 0)


async def test_a_pending_invoice_no_read_is_recorded_for_can_be_edited(realdb):
    invoice_id = await _pending(realdb, queue=False)
    assert await _edit_verdict(realdb, invoice_id) is None
    assert (await _patch(realdb, invoice_id, vendor="Hand Vendor")).status_code == 200
    assert (await _put_lines(realdb, invoice_id)).status_code == 200


@pytest.mark.parametrize("door", ["edit", "line_items"])
async def test_whoever_keys_a_stuck_invoice_is_one_of_its_preparers(realdb, door):
    """They typed the figures, so they may not approve them (decisions §697), even
    after the reaper fails the read and a bulk move takes the bill to draft."""
    invoice_id = await _pending(realdb, queue=False)
    assert not (await _invoice(realdb, invoice_id)).segregation_actor_ids
    resp = (
        await _patch(realdb, invoice_id, vendor="Hand Vendor", amount="77.00")
        if door == "edit"
        else await _put_lines(realdb, invoice_id)
    )
    assert resp.status_code == 200, resp.text
    row = await _invoice(realdb, invoice_id)
    assert row.uploaded_by_id is None
    keyer = uuid.UUID(str(realdb.info("a").users["ap_manager"]))
    assert violates_segregation(row, keyer, {})


async def test_in_lambda_mode_the_read_has_the_reapers_limit(realdb, monkeypatch):
    """SQS keeps no row to ask, so the time since it was sent decides."""
    monkeypatch.setattr(settings, "extraction_mode", "lambda")
    invoice_id = await _pending(realdb)
    assert await _job(realdb, invoice_id) is None
    refused = await _patch(realdb, invoice_id, vendor="Hand Vendor")
    assert refused.status_code == 409, refused.text
    assert refused.json()["detail"]["code"] == CODE

    limit = timedelta(seconds=settings.extraction_timeout_seconds)
    await _pending_for(realdb, invoice_id, limit + timedelta(seconds=1))
    assert (await _patch(realdb, invoice_id, vendor="Hand Vendor")).status_code == 200


async def test_a_save_from_before_the_read_began_is_told_to_reload(realdb):
    """The modal's answer to a stale save is to reopen the invoice, which then
    shows the read; the plain refusal would leave a form that cannot save."""
    invoice_id = await _pending(realdb)
    resp = await _patch(
        realdb, invoice_id, vendor="Hand Vendor", expected_updated_at="2020-01-01T00:00:00+00:00"
    )
    assert resp.status_code == 409, resp.text
    assert resp.json()["detail"]["code"] == "invoice_stale_edit"


async def test_a_bulk_recode_skips_and_counts_an_invoice_being_read(realdb):
    """The read sets the GL code itself, so a re-code under it would be lost."""
    vendor_id = uuid.uuid4()
    async with realdb.sessionmaker("a")() as s:
        org_id = realdb.info("a").org_id
        s.add(Vendor(id=vendor_id, name="Recode Vendor", organization_id=org_id))
        await s.flush()
        s.add(
            VendorExtractionPrior(
                vendor_id=vendor_id,
                field_name="gl_account",
                value="6100",
            )
        )
        await s.commit()
    reading = await _pending(realdb, vendor_id=vendor_id)
    idle = await _pending(realdb, queue=False, vendor_id=vendor_id)

    async with realdb.client(key="a", role="admin") as c:
        resp = await c.post(
            "/api/invoices/bulk-recode-gl",
            json={"dry_run": False, "vendor_ids": [str(vendor_id)]},
        )
    assert resp.status_code == 200, resp.text
    report = resp.json()
    assert (report["matched"], report["skipped"]["still_extracting"]) == (1, 1)
    assert [c["invoice_id"] for c in report["changes"]] == [str(idle)]
    assert (await _invoice(realdb, reading)).gl_account is None
    assert (await _invoice(realdb, idle)).gl_account == "6100"


async def test_a_reset_takes_the_invoice_from_a_running_read(realdb, worker):
    """The way out of a read that is really running, open to a clerk too."""
    invoice_id = await _pending(realdb)
    model = _Model()
    read = asyncio.create_task(worker(invoice_id, model))
    try:
        await asyncio.wait_for(model.asked.wait(), 30)
        async with realdb.client(key="a", role="ap_clerk") as c:
            blocked = await c.patch(f"/api/invoices/{invoice_id}", json={"vendor": "Hand Vendor"})
            assert blocked.json()["detail"]["code"] == CODE
            reset = await c.post(f"/api/invoices/{invoice_id}/reset-extraction")
            assert reset.status_code == 200, reset.text
            keyed = await c.patch(f"/api/invoices/{invoice_id}", json={"vendor": "Hand Vendor"})
            assert keyed.status_code == 200, keyed.text
    finally:
        model.answer.set()
        await read
    row = await _invoice(realdb, invoice_id)
    assert (row.vendor_name, row.status) == ("Hand Vendor", InvoiceStatus.new)


@pytest.mark.parametrize("status", [InvoiceStatus.new, InvoiceStatus.failed])
async def test_a_paused_or_failed_read_leaves_the_invoice_editable(realdb, status):
    invoice_id = await _pending(realdb, queue=False, status=status)
    assert await _edit_verdict(realdb, invoice_id) is None
    assert (await _patch(realdb, invoice_id, vendor="Hand Vendor")).status_code == 200

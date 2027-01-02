"""A bulk GL re-code beside everyone else's work (decisions §1002).

The pass used to read its invoices once, unlocked, and write them all at the
end. With AI reads in it that is minutes later: whatever a person, an approval
or an AI read did meanwhile was overwritten or overwrote it. Each code is now
saved by itself, under the invoice's lock, after asking everything again.

Real Postgres. The paid model is a fake that can look at, and change, the
database from other sessions while it "thinks".
"""

from __future__ import annotations

import asyncio
import uuid
from decimal import Decimal
from unittest.mock import AsyncMock

import pytest
from sqlalchemy import select, text, update

from app.config import settings
from app.models.entity import Entity
from app.models.extraction_job import ExtractionJob
from app.models.gl_account import GLAccount
from app.models.invoice import Invoice, InvoiceStatus
from app.models.usage import ExtractionUsage
from app.models.vendor import Vendor
from app.models.vendor_priors import VendorExtractionPrior
from app.models.workflow import AuditLog, WorkflowInstance
from app.services import audit, extraction_dispatch
from app.services.approval_chain import get_chain_progress
from app.services.extraction_adapters.base import ExtractedField, ExtractionResult
from app.services.gl_recode import RecodeFilter, bulk_recode_gl
from tests.test_approval_outside_answers import _steps
from tests.test_invoice_save_outside_answers import _assert_nothing_held

pytestmark = pytest.mark.asyncio

CHART = ("6100", "6200", "6300")


@pytest.fixture(autouse=True)
def _local_mode(monkeypatch):
    monkeypatch.setattr(settings, "extraction_mode", "local")
    monkeypatch.setattr(settings, "extraction_queue_enabled", True)


@pytest.fixture
async def mk(realdb):
    async with realdb.sessionmaker("a")() as s:
        org_id = realdb.info("a").org_id
        s.add_all([GLAccount(organization_id=org_id, code=c, name=c) for c in CHART])
        await s.commit()
    return realdb.sessionmaker("a")


async def _bill(realdb, number: str, *, learned: str | None = None, **fields) -> uuid.UUID:
    """An invoice in review coded 6100, from a vendor of its own."""
    org_id = realdb.info("a").org_id
    invoice_id, vendor_id = uuid.uuid4(), uuid.uuid4()
    async with realdb.sessionmaker("a")() as s:
        s.add(Vendor(id=vendor_id, organization_id=org_id, name=f"Vendor {number}"))
        await s.flush()
        if learned:
            s.add(
                VendorExtractionPrior(vendor_id=vendor_id, field_name="gl_account", value=learned)
            )
        s.add(
            Invoice(
                currency=fields.pop("currency", "USD"),
                **{
                    "id": invoice_id,
                    "organization_id": org_id,
                    "invoice_number": number,
                    "vendor_id": vendor_id,
                    "vendor_name": f"Vendor {number}",
                    "amount": Decimal("100.00"),
                    "status": InvoiceStatus.ready_for_review,
                    "gl_account": "6100",
                    "file_key": f"{org_id}/invoices/{invoice_id}/doc.pdf",
                    **fields,
                },
            )
        )
        await s.commit()
    return invoice_id


def _model(monkeypatch, *, code: str = "6200", during=None) -> list[str]:
    """The paid model, suggesting ``code``. Returns the files it was given."""
    calls: list[str] = []

    class _Model:
        async def extract(self, *, file_key, **_kwargs):
            calls.append(file_key)
            if during is not None:
                await during(len(calls))
            return ExtractionResult(
                success=True,
                overall_confidence=0.9,
                suggested_gl_account=ExtractedField(code, 0.9),
                provider="mock",
            )

    monkeypatch.setattr(
        "app.services.extraction_adapters.get_extraction_adapter", lambda _config: _Model()
    )
    monkeypatch.setattr(
        "app.services.storage._get_object",
        AsyncMock(return_value=(b"%PDF-1.4 scanned, no text layer", "application/pdf")),
    )
    return calls


async def _recode(realdb, *, ai: bool = True) -> dict:
    """One pass, straight through the service. ``skipped`` holds only the
    buckets that are not empty."""
    async with realdb.sessionmaker("a")() as s:
        report = await bulk_recode_gl(
            s,
            organization_id=realdb.info("a").org_id,
            filt=RecodeFilter(),
            include_ai_fallback=ai,
            dry_run=False,
            actor_id=realdb.info("a").users["admin"],
            org_settings={},
        )
    return _told(report.as_dict())


def _told(body: dict) -> dict:
    skipped = {k: n for k, n in body["skipped"].items() if n}
    inside = {k: n for k, n in skipped.items() if k not in ("still_extracting", "immutable_status")}
    # Every matched invoice is in exactly one bucket, whatever happened to it.
    assert body["applied"] + sum(inside.values()) == body["matched"]
    assert body["applied"] == len(body["changes"]) == sum(body["by_source"].values())
    return {**body, "skipped": skipped}


async def _invoice(mk, invoice_id) -> Invoice:
    async with mk() as s:
        return await s.get(Invoice, invoice_id)


async def _set(mk, invoice_id, **values) -> None:
    async with mk() as s:
        await s.execute(update(Invoice).where(Invoice.id == invoice_id).values(**values))
        await s.commit()


async def _recoded(mk) -> dict[uuid.UUID, str]:
    """What the audit trail says was re-coded, and to what."""
    async with mk() as s:
        rows = await s.execute(select(AuditLog).where(AuditLog.action == "invoice.gl_recoded"))
        return {row.entity_id: row.details["new_gl"] for row in rows.scalars()}


async def _start_read(mk, invoice_id) -> None:
    """What a re-extract does: back to `pending`, with a job on the queue."""
    async with mk() as s:
        invoice = await s.get(Invoice, invoice_id, with_for_update=True)
        invoice.status = InvoiceStatus.pending
        await extraction_dispatch.queue_extraction(s, invoice, None)
        await s.commit()


async def test_nothing_is_held_during_a_model_read_and_earlier_codes_are_saved(
    realdb, mk, monkeypatch
):
    """Through the route, so the request's own two sessions are held to it."""
    learned = await _bill(realdb, "LEARNED", learned="6300")
    read = [await _bill(realdb, "READ-1"), await _bill(realdb, "READ-2")]
    seen: list[dict] = []

    async def during(_n):
        for invoice_id in (learned, *read):
            await _assert_nothing_held(mk, invoice_id)
        await _assert_nothing_held(realdb.control_sessionmaker())
        seen.append(await _recoded(mk))

    _model(monkeypatch, during=during)
    async with realdb.client(key="a", role="admin") as c:
        resp = await c.post(
            "/api/invoices/bulk-recode-gl", json={"dry_run": False, "include_ai_fallback": True}
        )
    assert resp.status_code == 200, resp.text
    body = _told(resp.json())
    assert (body["applied"], body["skipped"]) == (3, {})
    assert body["by_source"] == {"vendor_prior": 1, "ai": 2}
    # A failed probe would be counted as a failed read, so it must be seen to
    # have passed; and each read found the codes before it already saved.
    assert [len(s) for s in seen] == [1, 2]
    assert await _recoded(mk) == {learned: "6300", **dict.fromkeys(read, "6200")}


async def test_a_read_that_starts_during_the_pass_keeps_the_invoice(realdb, mk, monkeypatch):
    invoice_id = await _bill(realdb, "READ")

    async def during(_n):
        await _start_read(mk, invoice_id)

    _model(monkeypatch, during=during)
    body = await _recode(realdb)
    assert body["skipped"] == {"changed_during_run": 1}
    row = await _invoice(mk, invoice_id)
    assert (row.gl_account, row.status) == ("6100", InvoiceStatus.pending)
    assert await _recoded(mk) == {}
    async with mk() as s:
        # The read is still owed; the one this pass paid for is still metered.
        assert await s.get(ExtractionJob, invoice_id) is not None
        usage = (await s.execute(select(ExtractionUsage.invoice_id))).scalars().all()
    assert usage == [invoice_id]


async def test_a_read_is_not_paid_for_an_invoice_that_has_moved_on(realdb, mk, monkeypatch):
    ids = {await _bill(realdb, "ONE"), await _bill(realdb, "TWO")}

    async def during(_n):
        async with mk() as s:
            rows = (await s.execute(select(Invoice))).scalars().all()
        for other in rows:
            if other.file_key != calls[0]:
                await _start_read(mk, other.id)

    calls = _model(monkeypatch, during=during)
    body = await _recode(realdb)
    assert len(calls) == 1
    assert (body["applied"], body["skipped"]) == (1, {"changed_during_run": 1})
    assert set(await _recoded(mk)) < ids


@pytest.mark.parametrize(
    "edit",
    [{"gl_account": "6300"}, {"amount": "250.00"}, {"vendor": "Somebody Else"}],
    ids=["code", "amount", "vendor"],
)
async def test_a_persons_edit_during_the_pass_stands(realdb, mk, monkeypatch, edit):
    invoice_id = await _bill(realdb, "EDITED")
    saved: list[int] = []

    async def during(_n):
        async with realdb.client(key="a", role="ap_manager") as c:
            saved.append((await c.patch(f"/api/invoices/{invoice_id}", json=edit)).status_code)

    _model(monkeypatch, during=during)
    body = await _recode(realdb)
    assert saved == [200]
    assert body["skipped"] == {"changed_during_run": 1}
    assert (await _invoice(mk, invoice_id)).gl_account == edit.get("gl_account", "6100")
    assert await _recoded(mk) == {}


async def test_an_edit_the_suggestion_does_not_depend_on_is_kept_beside_the_code(
    realdb, mk, monkeypatch
):
    invoice_id = await _bill(realdb, "NOTED")

    async def during(_n):
        await _set(mk, invoice_id, notes="call them first")

    _model(monkeypatch, during=during)
    assert (await _recode(realdb))["applied"] == 1
    row = await _invoice(mk, invoice_id)
    assert (row.gl_account, row.notes) == ("6200", "call them first")


async def test_an_approval_during_the_pass_stands_and_the_code_may_still_change(
    realdb, mk, monkeypatch
):
    """An approved invoice's coding is open until it is sent on, as at PATCH."""
    invoice_id = await _bill(realdb, "SIGNED")
    signed: list[int] = []

    async def during(_n):
        async with realdb.client(key="a", role="ap_manager") as c:
            resp = await c.post(f"/api/invoices/{invoice_id}/approve", json={})
            signed.append(resp.status_code)

    _model(monkeypatch, during=during)
    body = await _recode(realdb)
    assert signed == [200]
    assert (body["applied"], body["skipped"]) == (1, {})
    row = await _invoice(mk, invoice_id)
    assert (row.status, row.gl_account) == (InvoiceStatus.approved, "6200")
    assert row.approved_by_user_id == realdb.info("a").users["ap_manager"]


async def test_an_invoice_sent_to_the_erp_during_the_pass_is_left_alone(realdb, mk, monkeypatch):
    """The bill in the ERP carries the old code."""
    invoice_id = await _bill(realdb, "SENT", status=InvoiceStatus.approved)

    async def during(_n):
        await _set(mk, invoice_id, status=InvoiceStatus.sending_to_erp)

    _model(monkeypatch, during=during)
    assert (await _recode(realdb))["skipped"] == {"changed_during_run": 1}
    assert (await _invoice(mk, invoice_id)).gl_account == "6100"


async def test_the_pass_waits_for_an_edit_in_flight_and_then_sees_it(realdb, mk):
    """Without the lock the pass would write over a save about to commit."""
    invoice_id = await _bill(realdb, "HELD", learned="6200")
    async with mk() as editor:
        invoice = await editor.get(Invoice, invoice_id, with_for_update=True)
        invoice.gl_account = "6300"
        await editor.flush()
        run = asyncio.create_task(_recode(realdb, ai=False))
        async with asyncio.timeout(30):
            while not await _somebody_waits(mk):
                assert not run.done(), "the pass did not wait for the row"
                await asyncio.sleep(0.05)
        await editor.commit()
    assert (await run)["skipped"] == {"changed_during_run": 1}
    assert (await _invoice(mk, invoice_id)).gl_account == "6300"


async def _somebody_waits(mk) -> bool:
    async with mk() as s:
        return bool(
            await s.scalar(
                text(
                    "SELECT count(*) FROM pg_stat_activity WHERE datname = current_database() "
                    "AND wait_event_type = 'Lock'"
                )
            )
        )


async def test_a_code_that_cannot_be_saved_does_not_take_the_others_with_it(
    realdb, mk, monkeypatch
):
    ids = [await _bill(realdb, f"INV-{n}", learned="6200") for n in range(3)]
    log_action = audit.log_action

    async def _log(db, **kwargs):
        if kwargs["entity_id"] == ids[1]:
            raise RuntimeError("audit queue away")
        return await log_action(db, **kwargs)

    monkeypatch.setattr(audit, "log_action", _log)
    body = await _recode(realdb, ai=False)
    assert (body["applied"], body["skipped"]) == (2, {"not_saved": 1})
    assert {c["invoice_id"] for c in body["changes"]} == {str(ids[0]), str(ids[2])}
    # No code without its audit row.
    assert (await _invoice(mk, ids[1])).gl_account == "6100"
    assert await _recoded(mk) == {ids[0]: "6200", ids[2]: "6200"}
    await _assert_nothing_held(mk, ids[1])


async def test_a_pass_cut_short_keeps_what_it_saved(realdb, mk, monkeypatch):
    ids = [await _bill(realdb, "READ-1"), await _bill(realdb, "READ-2")]

    async def during(n):
        if n == 2:
            raise asyncio.CancelledError

    _model(monkeypatch, during=during)
    with pytest.raises(asyncio.CancelledError):
        await _recode(realdb)
    recoded = await _recoded(mk)
    assert len(recoded) == 1
    codes = {i: (await _invoice(mk, i)).gl_account for i in ids}
    assert codes == {i: recoded.get(i, "6100") for i in ids}


async def test_an_account_retired_during_the_pass_is_not_used(realdb, mk, monkeypatch):
    invoice_id = await _bill(realdb, "RETIRED")

    async def during(_n):
        async with mk() as s:
            await s.execute(
                update(GLAccount).where(GLAccount.code == "6200").values(is_active=False)
            )
            await s.commit()

    # Suggested from the chart as it was, then judged by the chart as it is.
    calls = _model(monkeypatch)

    async def runner(db, target, *, org_settings):
        from app.services.gl_recode import suggest_gl_with_ai

        code = await suggest_gl_with_ai(db, target, org_settings=org_settings)
        await during(1)
        return code

    async with mk() as s:
        report = await bulk_recode_gl(
            s,
            organization_id=realdb.info("a").org_id,
            filt=RecodeFilter(),
            include_ai_fallback=True,
            dry_run=False,
            org_settings={},
            ai_runner=runner,
        )
    assert len(calls) == 1
    assert _told(report.as_dict())["skipped"] == {"invalid_code": 1}
    assert (await _invoice(mk, invoice_id)).gl_account == "6100"


async def test_an_invoice_moved_to_another_entity_is_left_for_the_next_pass(
    realdb, mk, monkeypatch
):
    """The code was judged against the first entity's chart."""
    invoice_id = await _bill(realdb, "MOVED")
    entity_id = uuid.uuid4()
    async with mk() as s:
        s.add(
            Entity(
                id=entity_id, organization_id=realdb.info("a").org_id, name="Second", slug="second"
            )
        )
        await s.commit()

    async def during(_n):
        await _set(mk, invoice_id, entity_id=entity_id)

    _model(monkeypatch, during=during)
    assert (await _recode(realdb))["skipped"] == {"changed_during_run": 1}


async def test_a_code_unlearned_during_the_pass_is_not_applied(realdb, mk, monkeypatch):
    """Somebody corrects the second vendor's code while the first is saved."""
    ids = [await _bill(realdb, f"INV-{n}", learned="6200") for n in range(2)]
    log_action = audit.log_action
    first: list[uuid.UUID] = []

    async def _log(db, **kwargs):
        if not first:
            first.append(kwargs["entity_id"])
            [other] = set(ids) - set(first)
            vendor_id = (await _invoice(mk, other)).vendor_id
            async with mk() as s:
                await s.execute(
                    update(VendorExtractionPrior)
                    .where(VendorExtractionPrior.vendor_id == vendor_id)
                    .values(value="6300")
                )
                await s.commit()
        return await log_action(db, **kwargs)

    monkeypatch.setattr(audit, "log_action", _log)
    body = await _recode(realdb, ai=False)
    assert body["skipped"] == {"changed_during_run": 1}
    assert await _recoded(mk) == {first[0]: "6200"}


async def test_a_recode_discards_sign_offs_given_to_the_old_code(realdb, mk):
    """Approval levels are routed on the GL code. `PATCH` has always restarted a
    signed chain on a new one; the bulk pass left it to complete on the old."""
    signer = realdb.info("a").users["ap_manager"]
    config = {
        "approver_strategy": "chain",
        "approval_chain": [
            {"name": "L1", "approver_ids": [str(signer)]},
            {"name": "L2", "approver_ids": [str(realdb.info("a").users["cfo"])]},
        ],
    }
    invoice_id = await _bill(realdb, "CHAIN", learned="6200")
    await _steps(mk, invoice_id, config)
    async with realdb.client(key="a", role="ap_manager") as c:
        resp = await c.post(f"/api/invoices/{invoice_id}/approve", json={})
    assert resp.status_code == 200, resp.text

    async def signatures() -> list[int]:
        async with mk() as s:
            instance = await s.scalar(
                select(WorkflowInstance).where(WorkflowInstance.invoice_id == invoice_id)
            )
        return [len(level["approvals"]) for level in get_chain_progress(instance)["levels"]]

    assert await signatures() == [1, 0]
    assert (await _recode(realdb, ai=False))["applied"] == 1
    assert await signatures() == [0, 0]
    async with mk() as s:
        actions = (
            await s.execute(select(AuditLog.action).where(AuditLog.entity_id == invoice_id))
        ).scalars()
        assert "invoice.approval_chain_reset" in set(actions)


async def test_the_job_of_a_read_nobody_will_run_goes_with_the_code(realdb, mk, monkeypatch):
    """As at the edit doors (§996): a queue that comes back to life would read
    over the code just given."""
    invoice_id = await _bill(realdb, "LOST", learned="6200")
    await _start_read(mk, invoice_id)
    async with mk() as s:
        await s.execute(
            text(
                "UPDATE extraction_jobs SET queued_at = now() - interval '25 hours' "
                "WHERE invoice_id = :id"
            ),
            {"id": invoice_id},
        )
        await s.commit()
    assert (await _recode(realdb, ai=False))["applied"] == 1
    assert (await _invoice(mk, invoice_id)).gl_account == "6200"
    async with mk() as s:
        assert await s.get(ExtractionJob, invoice_id) is None

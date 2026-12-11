"""Supplier portal — revise & resubmit a rejected invoice.

persona-supplier finding (issue #328): a rejected invoice was a dead end — the
only way forward was uploading a brand-new file, which risks a duplicate flag
against the original and loses the thread. `POST /portal/invoices/{id}/resubmit`
swaps the file on the SAME row and resolves the open `review_rejected`
exception.

The corrected document is then RE-EXTRACTED (`docs/followups.md`), so the
reviewer no longer reconciles a new PDF against the stale fields from the
version they rejected. Two constraints make that safe and are pinned below:
`skip_vendor_match=True` (a fresh matching pass could re-link the invoice to a
different supplier and drop it out of this vendor's own portal list) and
`suppress_auto_approve=True` (a human rejected this document; its replacement
must not be approved unattended). With the extraction step disabled the invoice
still goes straight to `ready_for_review`.
"""

from __future__ import annotations

import asyncio
import io
import uuid
from decimal import Decimal
from unittest.mock import AsyncMock, patch

import pytest
from sqlalchemy import select, update

from app.api.deps import create_vendor_access_token
from app.models.exception import Exception as APException
from app.models.invoice import Invoice, InvoiceStatus
from app.models.vendor import Vendor
from app.models.vendor_user import VendorUser
from app.models.workflow import AuditLog, WorkflowDefinition

TENANT = "a"
PDF = ("fix.pdf", b"%PDF-1.4\n corrected invoice \n%%EOF", "application/pdf")


async def _seed(mk, org_id, *, entity_id=None):
    vendor_id, vu_id = uuid.uuid4(), uuid.uuid4()
    async with mk() as s:
        s.add(
            Vendor(
                id=vendor_id,
                name="Resubmit Co",
                organization_id=org_id,
                entity_id=entity_id,
                status="active",
                source="manual",
            )
        )
        s.add(
            VendorUser(
                id=vu_id,
                vendor_id=vendor_id,
                email=f"{vu_id}@portal.test",
                full_name="Portal User",
                hashed_password="x",
                is_active=True,
            )
        )
        await s.commit()
    return vendor_id, vu_id


async def _add_invoice(mk, org_id, vendor_id, *, status, number="RS-1", file_key=None) -> uuid.UUID:
    inv_id = uuid.uuid4()
    async with mk() as s:
        s.add(
            Invoice(
                id=inv_id,
                invoice_number=number,
                vendor_name="Resubmit Co",
                vendor_id=vendor_id,
                amount=Decimal("10.00"),
                currency="USD",
                status=status,
                file_key=file_key or f"{org_id}/{inv_id}/original.pdf",
                organization_id=org_id,
            )
        )
        await s.commit()
    return inv_id


async def _add_rejection_exc(mk, org_id, inv_id) -> uuid.UUID:
    exc_id = uuid.uuid4()
    async with mk() as s:
        s.add(
            APException(
                id=exc_id,
                invoice_id=inv_id,
                exception_type="review_rejected",
                severity="warning",
                description="Wrong PO number",
                status="open",
                organization_id=org_id,
            )
        )
        await s.commit()
    return exc_id


def _no_extraction():
    """Force the resubmit down the extraction-disabled branch.

    The realdb harness builds tenants with `create_all`, not `provision_tenant`,
    so a tenant with no `WorkflowDefinition` falls back to the fail-closed
    `DEFAULT_STEPS_CONFIG` (extraction OFF). `_enable_extraction` below seeds the
    real provisioned pipeline for the tests that need the other branch.
    """
    return patch("app.api.portal.is_step_enabled", AsyncMock(return_value=False))


async def _enable_extraction(mk, org_id) -> None:
    """Seed the workflow every freshly provisioned tenant really starts on, so
    `is_step_enabled` is exercised for real rather than mocked."""
    from app.services.tenant_provisioning import PROVISIONED_STEPS_CONFIG

    async with mk() as s:
        s.add(
            WorkflowDefinition(
                name="Default",
                steps_config=PROVISIONED_STEPS_CONFIG,
                is_active=True,
                is_default=True,
                organization_id=org_id,
            )
        )
        await s.commit()


def _client(realdb, vu_id, vendor_id):
    token = create_vendor_access_token(vu_id, vendor_id)
    c = realdb.client(key=TENANT, role=None)
    c.headers["Authorization"] = f"Bearer {token}"
    return c


@pytest.mark.asyncio
async def test_resubmit_without_extraction_goes_straight_back_to_review(realdb):
    org_id = realdb.info(TENANT).org_id
    mk = realdb.sessionmaker(TENANT)
    vendor_id, vu_id = await _seed(mk, org_id)
    inv_id = await _add_invoice(mk, org_id, vendor_id, status=InvoiceStatus.rejected)
    exc_id = await _add_rejection_exc(mk, org_id, inv_id)

    with _no_extraction():
        async with _client(realdb, vu_id, vendor_id) as client:
            resp = await client.post(f"/api/portal/invoices/{inv_id}/resubmit", files={"file": PDF})
    assert resp.status_code == 202, resp.text
    assert resp.json()["id"] == str(inv_id)
    assert resp.json()["status"] == "ready_for_review"

    async with mk() as s:
        inv = (await s.execute(select(Invoice).where(Invoice.id == inv_id))).scalar_one()
        assert inv.status == InvoiceStatus.ready_for_review
        # Same row — the invoice stays this vendor's, keeps its number.
        assert inv.vendor_id == vendor_id
        assert inv.invoice_number == "RS-1"
        assert inv.file_key and inv.file_key.endswith("fix.pdf")

        exc = (await s.execute(select(APException).where(APException.id == exc_id))).scalar_one()
        assert exc.status == "resolved"

        audit_rows = (await s.execute(select(AuditLog))).scalars().all()
        actions = {r.action for r in audit_rows}
    assert "invoice.resubmitted_by_vendor" in actions
    # The rejected version is kept, not deleted, and its audit row names it
    # (decisions §363).
    resubmitted = next(r for r in audit_rows if r.action == "invoice.resubmitted_by_vendor")
    assert resubmitted.details["previous_file_key"] == f"{org_id}/{inv_id}/original.pdf"


@pytest.mark.asyncio
async def test_resubmit_does_not_re_read_an_invoice_ap_once_approved(realdb):
    """An invoice AP approved, then recalled (decisions §374) and rejected for
    the supplier to reissue, is not re-extracted even with the extraction step
    on: a re-read would rewrite signed-off figures, and the engine refuses
    `→ pending` for it. The corrected document goes straight to review."""
    from datetime import date

    org_id = realdb.info(TENANT).org_id
    mk = realdb.sessionmaker(TENANT)
    vendor_id, vu_id = await _seed(mk, org_id)
    await _enable_extraction(mk, org_id)
    inv_id = await _add_invoice(mk, org_id, vendor_id, status=InvoiceStatus.rejected)
    async with mk() as s:
        inv = await s.get(Invoice, inv_id)
        inv.approved_by = "Original Approver"
        inv.approval_date = date(2026, 11, 1)
        await s.commit()
    await _add_rejection_exc(mk, org_id, inv_id)

    dispatch = AsyncMock()
    with patch("app.api.portal.dispatch_extraction", dispatch):
        async with _client(realdb, vu_id, vendor_id) as client:
            resp = await client.post(f"/api/portal/invoices/{inv_id}/resubmit", files={"file": PDF})

    assert resp.status_code == 202, resp.text
    assert resp.json()["status"] == "ready_for_review"
    dispatch.assert_not_awaited()


@pytest.mark.asyncio
async def test_resubmit_re_extracts_the_corrected_document(realdb):
    """The invoice takes the documented `rejected → new → pending` rework loop
    and hands the corrected file to extraction with BOTH guards on. Without the
    re-extraction the reviewer sees the new PDF beside the rejected version's
    numbers; without the guards, re-extraction can move the payee or approve the
    replacement with no human in the loop."""
    org_id = realdb.info(TENANT).org_id
    mk = realdb.sessionmaker(TENANT)
    vendor_id, vu_id = await _seed(mk, org_id)
    await _enable_extraction(mk, org_id)
    inv_id = await _add_invoice(mk, org_id, vendor_id, status=InvoiceStatus.rejected)
    exc_id = await _add_rejection_exc(mk, org_id, inv_id)

    dispatch = AsyncMock()
    with patch("app.api.portal.dispatch_extraction", dispatch):
        async with _client(realdb, vu_id, vendor_id) as client:
            resp = await client.post(f"/api/portal/invoices/{inv_id}/resubmit", files={"file": PDF})

    assert resp.status_code == 202, resp.text
    # `run_extraction` performs the final `pending → ready_for_review`.
    assert resp.json()["status"] == "pending"

    dispatch.assert_awaited_once()
    args, kwargs = dispatch.await_args
    assert args[0] == inv_id
    assert kwargs == {"skip_vendor_match": True, "suppress_auto_approve": True}

    async with mk() as s:
        inv = (await s.execute(select(Invoice).where(Invoice.id == inv_id))).scalar_one()
        assert inv.status == InvoiceStatus.pending
        assert inv.vendor_id == vendor_id
        assert inv.file_key and inv.file_key.endswith("fix.pdf")

        exc = (await s.execute(select(APException).where(APException.id == exc_id))).scalar_one()
        assert exc.status == "resolved"

        actions = [r.action for r in (await s.execute(select(AuditLog))).scalars().all()]
    # Two honest rows: the vendor's resubmission, then the extraction dispatch.
    assert "invoice.resubmitted_by_vendor" in actions
    assert "invoice.extraction_dispatched" in actions


@pytest.mark.asyncio
async def test_resubmit_dispatches_only_after_the_commit(realdb):
    """The extraction worker opens its OWN session — dispatching before the
    commit would hand it the pre-commit row (the old file key, the old status)."""
    org_id = realdb.info(TENANT).org_id
    mk = realdb.sessionmaker(TENANT)
    vendor_id, vu_id = await _seed(mk, org_id)
    await _enable_extraction(mk, org_id)
    inv_id = await _add_invoice(mk, org_id, vendor_id, status=InvoiceStatus.rejected)

    observed: dict = {}

    async def _observe(invoice_id, org, actor, **kwargs):
        async with mk() as s:
            inv = (await s.execute(select(Invoice).where(Invoice.id == invoice_id))).scalar_one()
            observed["status"] = inv.status
            observed["file_key"] = inv.file_key

    with patch("app.api.portal.dispatch_extraction", _observe):
        async with _client(realdb, vu_id, vendor_id) as client:
            resp = await client.post(f"/api/portal/invoices/{inv_id}/resubmit", files={"file": PDF})

    assert resp.status_code == 202, resp.text
    assert observed["status"] == InvoiceStatus.pending
    assert observed["file_key"].endswith("fix.pdf")


@pytest.mark.asyncio
async def test_resubmit_409s_unless_rejected(realdb):
    org_id = realdb.info(TENANT).org_id
    mk = realdb.sessionmaker(TENANT)
    vendor_id, vu_id = await _seed(mk, org_id)
    inv_id = await _add_invoice(mk, org_id, vendor_id, status=InvoiceStatus.approved)

    async with _client(realdb, vu_id, vendor_id) as client:
        resp = await client.post(f"/api/portal/invoices/{inv_id}/resubmit", files={"file": PDF})
    assert resp.status_code == 409, resp.text


@pytest.mark.asyncio
async def test_resubmit_cannot_touch_another_vendors_invoice(realdb):
    org_id = realdb.info(TENANT).org_id
    mk = realdb.sessionmaker(TENANT)
    mine_vendor, mine_vu = await _seed(mk, org_id)

    other_vendor = uuid.uuid4()
    async with mk() as s:
        s.add(
            Vendor(
                id=other_vendor,
                name="Other",
                organization_id=org_id,
                status="active",
                source="manual",
            )
        )
        await s.commit()
    their_inv = await _add_invoice(
        mk, org_id, other_vendor, status=InvoiceStatus.rejected, number="RS-OTHER"
    )

    async with _client(realdb, mine_vu, mine_vendor) as client:
        resp = await client.post(f"/api/portal/invoices/{their_inv}/resubmit", files={"file": PDF})
    assert resp.status_code == 404, resp.text


async def _wait_for_lock_waiter_or_done(mk, task: asyncio.Task, *, timeout: float = 15.0) -> bool:
    """True once Postgres reports another backend in this database waiting on
    a lock; False as soon as ``task`` finishes without having waited, or after
    ``timeout``. Asked of `pg_stat_activity` — the real signal, never a sleep."""
    from sqlalchemy import text

    loop = asyncio.get_running_loop()
    deadline = loop.time() + timeout
    while loop.time() < deadline:
        async with mk() as s:
            waiting = (
                await s.execute(
                    text(
                        "SELECT count(*) FROM pg_stat_activity "
                        "WHERE datname = current_database() "
                        "AND pid <> pg_backend_pid() "
                        "AND wait_event_type = 'Lock'"
                    )
                )
            ).scalar_one()
        if waiting:
            return True
        if task.done():
            return False
        await asyncio.sleep(0.05)
    return False


@pytest.mark.asyncio
async def test_concurrent_resubmits_apply_once(realdb):
    """Two resubmits of one rejected invoice racing (a double-click, a retry):
    the first lands, the second is the 409 for a non-`rejected` invoice, and
    the trail holds one resubmission.

    Before the row lock both read `rejected`, both passed the gate and both
    transitioned — two `invoice.resubmitted_by_vendor` rows, the second
    racer's document silently replacing the first's. The first racer is parked
    inside its transition (status changed, not committed) while the second
    starts; the second must then WAIT ON A LOCK.
    """
    from fastapi import HTTPException, UploadFile
    from starlette.datastructures import Headers

    from app.api import portal as portal_api

    org_id = realdb.info(TENANT).org_id
    mk = realdb.sessionmaker(TENANT)
    vendor_id, vu_id = await _seed(mk, org_id)
    inv_id = await _add_invoice(mk, org_id, vendor_id, status=InvoiceStatus.rejected)

    real_transition = portal_api.transition_invoice
    parked = asyncio.Event()
    release = asyncio.Event()
    calls = 0

    async def _gated_transition(db, invoice, target, **kwargs):
        nonlocal calls
        calls += 1
        result = await real_transition(db, invoice, target, **kwargs)
        if calls == 1:
            parked.set()
            await release.wait()
        return result

    async def _fake_upload(org, invoice_id, file, *, versioned=False):
        return f"{org}/{invoice_id}/{uuid.uuid4()}-fix.pdf", "/unused", "0" * 64

    async def _resubmit():
        async with mk() as db, realdb.control_sessionmaker()() as ctrl_db:
            vu = (await db.execute(select(VendorUser).where(VendorUser.id == vu_id))).scalar_one()
            upload = UploadFile(
                file=io.BytesIO(PDF[1]),
                filename=PDF[0],
                headers=Headers({"content-type": PDF[2]}),
            )
            try:
                return (
                    "ok",
                    await portal_api.resubmit_invoice(
                        inv_id, upload, db=db, ctrl_db=ctrl_db, vu=vu
                    ),
                )
            except HTTPException as exc:
                await db.rollback()
                return ("http", exc.status_code, exc.detail)

    with (
        _no_extraction(),
        patch.object(portal_api, "upload_invoice_file", _fake_upload),
        patch.object(portal_api, "transition_invoice", _gated_transition),
    ):
        first_task = asyncio.create_task(_resubmit())
        second_task = None
        try:
            await asyncio.wait_for(parked.wait(), timeout=15)
            second_task = asyncio.create_task(_resubmit())
            second_queued = await _wait_for_lock_waiter_or_done(mk, second_task)
        finally:
            # Never leave the first racer parked mid-transaction: the harness's
            # per-test TRUNCATE would queue behind it forever.
            release.set()
            results = await asyncio.gather(*[t for t in (first_task, second_task) if t is not None])

    async with mk() as s:
        resubmissions = (
            (
                await s.execute(
                    select(AuditLog).where(
                        AuditLog.entity_id == inv_id,
                        AuditLog.action == "invoice.resubmitted_by_vendor",
                    )
                )
            )
            .scalars()
            .all()
        )
    assert len(resubmissions) == 1, results
    assert second_queued, "the second resubmit did not wait on the invoice's row lock"
    assert results[0][0] == "ok", results[0]
    assert results[1] == ("http", 409, "Only a rejected invoice can be resubmitted.")


# ---------------------------------------------------------------------------
# The portal's submit and resubmit stamp the document's digest and derive the
# document-level duplicate (decisions §772): a supplier sending the same PDF
# twice is flagged before either copy is read, and a resubmission with a
# corrected document retires the flag. Pinned at the doors, not only in the
# service — dropping the stamp or the refresh here leaves the service tests green.
# ---------------------------------------------------------------------------

DOCUMENT_CODES = {"duplicate_document", "duplicate_document_unnumbered"}


def _document_codes(warnings) -> list[str]:
    return [w["code"] for w in (warnings or []) if w.get("code") in DOCUMENT_CODES]


async def _default_entity_id(mk) -> uuid.UUID:
    from app.models.entity import Entity

    async with mk() as s:
        return (await s.execute(select(Entity.id).where(Entity.is_default))).scalar_one()


async def _open_duplicate_rows(mk, inv_id) -> list[APException]:
    async with mk() as s:
        return (
            (
                await s.execute(
                    select(APException).where(
                        APException.invoice_id == inv_id,
                        APException.exception_type == "duplicate",
                        APException.status.in_(("open", "escalated")),
                    )
                )
            )
            .scalars()
            .all()
        )


@pytest.mark.asyncio
async def test_submitting_the_same_document_twice_is_flagged_and_a_resubmission_retires_it(realdb):
    """Submit the same bytes twice (extraction ON, dispatcher stubbed): both rows
    carry the bytes' sha256; the second is `duplicate_document_unnumbered`
    (neither has been read) naming the first and holds the one open `duplicate`
    row. Resubmitting the second with different bytes moves its digest and
    retires the flag."""
    import hashlib

    org_id = realdb.info(TENANT).org_id
    mk = realdb.sessionmaker(TENANT)
    # The vendor sits in the default entity: the gate compares bills within one
    # entity, and a portal bill inherits its vendor's.
    vendor_id, vu_id = await _seed(mk, org_id, entity_id=await _default_entity_id(mk))
    await _enable_extraction(mk, org_id)

    same = b"%PDF-1.4 " + uuid.uuid4().hex.encode()
    digest = hashlib.sha256(same).hexdigest()
    ids: list[uuid.UUID] = []
    dispatch = AsyncMock()
    with patch("app.api.portal.dispatch_extraction", dispatch):
        async with _client(realdb, vu_id, vendor_id) as client:
            for _ in range(2):
                resp = await client.post(
                    "/api/portal/invoices",
                    files={"file": ("statement.pdf", same, "application/pdf")},
                )
                assert resp.status_code == 202, resp.text
                assert resp.json()["status"] == "pending"
                ids.append(uuid.UUID(resp.json()["id"]))
    assert dispatch.await_count == 2
    first, second = ids

    async with mk() as s:
        rows = {
            r.id: r for r in (await s.execute(select(Invoice).where(Invoice.id.in_(ids)))).scalars()
        }
    assert rows[first].file_sha256 == digest
    assert rows[second].file_sha256 == digest
    assert rows[first].entity_id is not None
    assert _document_codes(rows[first].warnings) == []
    assert _document_codes(rows[second].warnings) == ["duplicate_document_unnumbered"]
    flag = next(w for w in rows[second].warnings if w["code"] in DOCUMENT_CODES)
    assert [r["invoice_id"] for r in flag["related_invoices"]] == [str(first)]
    assert await _open_duplicate_rows(mk, first) == []
    assert len(await _open_duplicate_rows(mk, second)) == 1

    # AP rejects the copy; the supplier resubmits a different document.
    async with mk() as s:
        await s.execute(
            update(Invoice).where(Invoice.id == second).values(status=InvoiceStatus.rejected)
        )
        await s.commit()
    different = b"%PDF-1.4 " + uuid.uuid4().hex.encode()
    with patch("app.api.portal.dispatch_extraction", AsyncMock()):
        async with _client(realdb, vu_id, vendor_id) as client:
            resp = await client.post(
                f"/api/portal/invoices/{second}/resubmit",
                files={"file": ("corrected.pdf", different, "application/pdf")},
            )
    assert resp.status_code == 202, resp.text

    async with mk() as s:
        inv = (await s.execute(select(Invoice).where(Invoice.id == second))).scalar_one()
    assert inv.file_sha256 == hashlib.sha256(different).hexdigest()
    assert inv.file_sha256 != digest
    assert _document_codes(inv.warnings) == []

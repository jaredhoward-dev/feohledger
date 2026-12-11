"""Real-DB coverage for an invoice's source-document routes.

`POST /{id}/file` (attach_invoice_file) is attach-only. This pins it and its two
companions: `PUT /{id}/file` (replace_invoice_file) and `DELETE /{id}/file`
(delete_invoice_file) — replace/delete require an existing file (404
otherwise), all three refuse once the document is frozen (409
`invoice_document_locked`, from `approved` on — decisions §363), and each writes
an append-only audit row. Before the lock a replaced or removed document is
KEPT in storage under its own key, and the audit row names it.
"""

import hashlib
import uuid

import pytest
from sqlalchemy import select

from app.models.exception import Exception as APException
from app.models.invoice import Invoice, InvoiceStatus
from app.models.invoice_status import FINANCIALLY_LOCKED_STATUSES
from app.models.workflow import AuditLog
from app.services import storage

#: Every status the document is frozen in, by name for the test ids.
LOCKED = sorted(s.value for s in FINANCIALLY_LOCKED_STATUSES)


async def _create_invoice_with_file(c, invoice_number: str) -> str:
    """Create a manual invoice and attach an initial file; return the invoice id."""
    create = await c.post(
        "/api/invoices",
        json={
            "currency": "USD",
            "vendor": "File Mgmt Vendor Co",
            "invoice_number": invoice_number,
            "amount": "250.00",
        },
    )
    assert create.status_code == 201, create.text
    invoice_id = create.json()["id"]

    attach = await c.post(
        f"/api/invoices/{invoice_id}/file",
        files={"file": ("original.pdf", b"%PDF-1.4 original", "application/pdf")},
    )
    assert attach.status_code == 201, attach.text
    return invoice_id


async def _get_invoice_row(realdb, invoice_id: str) -> Invoice:
    mk = realdb.sessionmaker("a")
    async with mk() as s:
        return (await s.execute(select(Invoice).where(Invoice.id == invoice_id))).scalar_one()


async def test_replace_file_succeeds_when_file_exists(realdb):
    async with realdb.client(key="a", role="admin") as c:
        invoice_id = await _create_invoice_with_file(c, "REPLACE-001")
        old_row = await _get_invoice_row(realdb, invoice_id)
        old_file_key = old_row.file_key
        assert (await storage.get_file(old_file_key))[0]

        replace = await c.put(
            f"/api/invoices/{invoice_id}/file",
            files={"file": ("replacement.pdf", b"%PDF-1.4 replacement", "application/pdf")},
        )
        assert replace.status_code == 200, replace.text
        body = replace.json()
        assert body["file_url"] is not None

    new_row = await _get_invoice_row(realdb, invoice_id)
    assert new_row.file_key != old_file_key
    assert storage.invoice_file_display_name(new_row.file_key) == "replacement.pdf"

    # The superseded document is kept, untouched; the new one is served.
    assert (await storage.get_file(old_file_key))[0] == b"%PDF-1.4 original"
    assert (await storage.get_file(new_row.file_key))[0] == b"%PDF-1.4 replacement"

    mk = realdb.sessionmaker("a")
    async with mk() as s:
        rows = (
            (
                await s.execute(
                    select(AuditLog).where(
                        AuditLog.entity_id == invoice_id,
                        AuditLog.action == "invoice.file_replaced",
                    )
                )
            )
            .scalars()
            .all()
        )
        assert len(rows) == 1
        assert rows[0].details["previous_filename"] == "original.pdf"
        assert rows[0].details["filename"] == "replacement.pdf"
        # The audit row is the kept object's reference.
        assert rows[0].details["previous_file_key"] == old_file_key
        assert rows[0].details["file_key"] == new_row.file_key


async def test_replace_file_with_same_filename_keeps_both_versions(realdb):
    """A corrected `original.pdf` replacing `original.pdf` used to land on the
    same key and overwrite the version under review in place. The key is
    versioned, so both objects survive with their own content."""
    async with realdb.client(key="a", role="admin") as c:
        invoice_id = await _create_invoice_with_file(c, "REPLACE-SAMENAME-001")
        old_file_key = (await _get_invoice_row(realdb, invoice_id)).file_key

        for body in (b"%PDF-1.4 corrected content", b"%PDF-1.4 corrected again"):
            replace = await c.put(
                f"/api/invoices/{invoice_id}/file",
                files={"file": ("original.pdf", body, "application/pdf")},
            )
            assert replace.status_code == 200, replace.text

    new_row = await _get_invoice_row(realdb, invoice_id)
    assert new_row.file_key != old_file_key
    assert storage.invoice_file_display_name(new_row.file_key) == "original.pdf"
    assert (await storage.get_file(new_row.file_key))[0] == b"%PDF-1.4 corrected again"
    assert (await storage.get_file(old_file_key))[0] == b"%PDF-1.4 original"

    mk = realdb.sessionmaker("a")
    async with mk() as s:
        rows = (
            (
                await s.execute(
                    select(AuditLog)
                    .where(
                        AuditLog.entity_id == invoice_id,
                        AuditLog.action == "invoice.file_replaced",
                    )
                    .order_by(AuditLog.created_at)
                )
            )
            .scalars()
            .all()
        )
    # Every intermediate version is still readable through its audit row.
    middle = rows[0].details["file_key"]
    assert rows[1].details["previous_file_key"] == middle
    assert (await storage.get_file(middle))[0] == b"%PDF-1.4 corrected content"


async def test_replace_file_404_when_no_file(realdb):
    async with realdb.client(key="a", role="admin") as c:
        create = await c.post(
            "/api/invoices",
            json={
                "currency": "USD",
                "vendor": "V",
                "invoice_number": "REPLACE-NOFILE-001",
                "amount": "1.00",
            },
        )
        invoice_id = create.json()["id"]

        resp = await c.put(
            f"/api/invoices/{invoice_id}/file",
            files={"file": ("x.pdf", b"%PDF-1.4 x", "application/pdf")},
        )
    assert resp.status_code == 404


async def _force_status(realdb, invoice_id, status, *, approved_by=None, drop_file=False):
    async with realdb.sessionmaker("a")() as s:
        row = (await s.execute(select(Invoice).where(Invoice.id == invoice_id))).scalar_one()
        row.status = InvoiceStatus(status)
        row.approved_by = approved_by
        if drop_file:
            row.file_key = None
            row.file_url = None
        await s.commit()


async def _assert_document_locked(realdb, c, invoice_id, status):
    """Replace and delete both answer 409 `invoice_document_locked`, and the
    document (row pointer and object) is exactly as it was."""
    before = await _get_invoice_row(realdb, invoice_id)
    replace = await c.put(
        f"/api/invoices/{invoice_id}/file",
        files={"file": ("x.pdf", b"%PDF-1.4 x", "application/pdf")},
    )
    delete = await c.delete(f"/api/invoices/{invoice_id}/file")
    for resp in (replace, delete):
        assert resp.status_code == 409, resp.text
        detail = resp.json()["detail"]
        assert detail["code"] == "invoice_document_locked"
        assert detail["params"] == {"status": status}
    after = await _get_invoice_row(realdb, invoice_id)
    assert (after.file_key, after.file_url) == (before.file_key, before.file_url)
    assert (await storage.get_file(after.file_key))[0] == b"%PDF-1.4 original"

    verdict = (await c.get(f"/api/invoices/{invoice_id}/review-actions")).json()
    assert verdict["manage_file"]["code"] == "invoice_document_locked"


@pytest.mark.parametrize("status", LOCKED)
async def test_the_document_is_frozen_in_every_locked_status(realdb, status):
    """From `approved` on, the document is what the approver signed off and
    what the payment is made against (decisions §363). `paid` and `approved`
    were the gap: only `done` refused."""
    async with realdb.client(key="a", role="admin") as c:
        invoice_id = await _create_invoice_with_file(c, f"LOCKED-{status}")
        await _force_status(realdb, invoice_id, status, approved_by="Approver")
        await _assert_document_locked(realdb, c, invoice_id, status)


@pytest.mark.parametrize("status", LOCKED)
async def test_no_document_is_attached_in_a_locked_status(realdb, status):
    """A document added after sign-off is one nobody approved against — the
    shape of covering a paid invoice with a made-up one."""
    async with realdb.client(key="a", role="admin") as c:
        invoice_id = await _create_invoice_with_file(c, f"LOCKED-ATTACH-{status}")
        await _force_status(realdb, invoice_id, status, approved_by="Approver", drop_file=True)
        resp = await c.post(
            f"/api/invoices/{invoice_id}/file",
            files={"file": ("late.pdf", b"%PDF-1.4 late", "application/pdf")},
        )
    assert resp.status_code == 409, resp.text
    assert resp.json()["detail"]["code"] == "invoice_document_locked"
    assert (await _get_invoice_row(realdb, invoice_id)).file_key is None


async def test_an_approved_invoices_failed_push_keeps_the_document_frozen(realdb):
    """`/retry-erp` pushes a `failed` approved invoice again with no new
    approval, so its document stays the one approved."""
    async with realdb.client(key="a", role="admin") as c:
        invoice_id = await _create_invoice_with_file(c, "LOCKED-FAILED-PUSH")
        await _force_status(realdb, invoice_id, "failed", approved_by="Approver")
        await _assert_document_locked(realdb, c, invoice_id, "failed")


async def test_a_failed_extraction_may_still_change_its_document(realdb):
    """`failed` from `pending` was never approved: the corrected scan is the fix."""
    async with realdb.client(key="a", role="admin") as c:
        invoice_id = await _create_invoice_with_file(c, "FAILED-EXTRACTION")
        await _force_status(realdb, invoice_id, "failed")
        assert (await c.get(f"/api/invoices/{invoice_id}/review-actions")).json()[
            "manage_file"
        ] is None
        resp = await c.put(
            f"/api/invoices/{invoice_id}/file",
            files={"file": ("rescan.pdf", b"%PDF-1.4 rescan", "application/pdf")},
        )
    assert resp.status_code == 200, resp.text


@pytest.mark.parametrize("status", ["new", "ready_for_review", "rejected"])
async def test_the_document_verdict_is_open_before_approval(realdb, status):
    async with realdb.client(key="a", role="admin") as c:
        invoice_id = await _create_invoice_with_file(c, f"OPEN-{status}")
        await _force_status(realdb, invoice_id, status)
        verdict = (await c.get(f"/api/invoices/{invoice_id}/review-actions")).json()
    assert verdict["manage_file"] is None


async def test_delete_file_succeeds(realdb):
    async with realdb.client(key="a", role="admin") as c:
        invoice_id = await _create_invoice_with_file(c, "DELETE-001")
        old_row = await _get_invoice_row(realdb, invoice_id)
        old_file_key = old_row.file_key
        assert (await storage.get_file(old_file_key))[0]

        resp = await c.delete(f"/api/invoices/{invoice_id}/file")
        assert resp.status_code == 200, resp.text
        body = resp.json()
        assert body["file_url"] is None

    new_row = await _get_invoice_row(realdb, invoice_id)
    assert new_row.file_key is None
    assert new_row.file_url is None

    # Detached, not destroyed: the object stays, named by the audit row.
    assert (await storage.get_file(old_file_key))[0] == b"%PDF-1.4 original"

    mk = realdb.sessionmaker("a")
    async with mk() as s:
        rows = (
            (
                await s.execute(
                    select(AuditLog).where(
                        AuditLog.entity_id == invoice_id,
                        AuditLog.action == "invoice.file_deleted",
                    )
                )
            )
            .scalars()
            .all()
        )
        assert len(rows) == 1
        assert rows[0].details["filename"] == "original.pdf"
        assert rows[0].details["file_key"] == old_file_key


async def test_attaching_after_a_removal_never_overwrites_the_kept_document(realdb):
    async with realdb.client(key="a", role="admin") as c:
        invoice_id = await _create_invoice_with_file(c, "DELETE-REATTACH-001")
        kept = (await _get_invoice_row(realdb, invoice_id)).file_key
        assert (await c.delete(f"/api/invoices/{invoice_id}/file")).status_code == 200
        attach = await c.post(
            f"/api/invoices/{invoice_id}/file",
            files={"file": ("original.pdf", b"%PDF-1.4 second", "application/pdf")},
        )
        assert attach.status_code == 201, attach.text

    current = (await _get_invoice_row(realdb, invoice_id)).file_key
    assert current != kept
    assert (await storage.get_file(kept))[0] == b"%PDF-1.4 original"
    assert (await storage.get_file(current))[0] == b"%PDF-1.4 second"


async def test_delete_file_404_when_no_file(realdb):
    async with realdb.client(key="a", role="admin") as c:
        create = await c.post(
            "/api/invoices",
            json={
                "currency": "USD",
                "vendor": "V",
                "invoice_number": "DELETE-NOFILE-001",
                "amount": "1.00",
            },
        )
        invoice_id = create.json()["id"]

        resp = await c.delete(f"/api/invoices/{invoice_id}/file")
    assert resp.status_code == 404


async def test_ap_clerk_may_replace_and_delete_before_approval(realdb):
    """A clerk fixes a wrongly-uploaded source document while the invoice is
    still being entered (`api/invoice_entry`)."""
    async with realdb.client(key="a", role="admin") as c:
        invoice_id = await _create_invoice_with_file(c, "CLERK-FILE-001")

    async with realdb.client(key="a", role="ap_clerk") as c:
        replace = await c.put(
            f"/api/invoices/{invoice_id}/file",
            files={"file": ("x.pdf", b"%PDF-1.4 x", "application/pdf")},
        )
        assert replace.status_code == 200, replace.text

        delete = await c.delete(f"/api/invoices/{invoice_id}/file")
        assert delete.status_code == 200, delete.text


async def test_ap_clerk_forbidden_on_replace_and_delete_once_approved(realdb):
    """After sign-off the file is the evidence an approver signed against — a
    clerk's entry window is closed, though a manager may still manage it."""
    async with realdb.client(key="a", role="admin") as c:
        invoice_id = await _create_invoice_with_file(c, "CLERK-FILE-002")

    mk = realdb.sessionmaker("a")
    async with mk() as s:
        row = (await s.execute(select(Invoice).where(Invoice.id == invoice_id))).scalar_one()
        row.status = InvoiceStatus.approved
        row.approved_by = "Some Approver"
        await s.commit()

    async with realdb.client(key="a", role="ap_clerk") as c:
        replace = await c.put(
            f"/api/invoices/{invoice_id}/file",
            files={"file": ("x.pdf", b"%PDF-1.4 x", "application/pdf")},
        )
        assert replace.status_code == 403
        assert replace.json()["detail"]["code"] == "invoice_entry_window_closed"

        delete = await c.delete(f"/api/invoices/{invoice_id}/file")
        assert delete.status_code == 403

    row = await _get_invoice_row(realdb, invoice_id)
    assert row.file_key is not None, "a refused delete must leave the file in place"

    async with realdb.client(key="a", role="ap_clerk") as c:
        verdict = (await c.get(f"/api/invoices/{invoice_id}/review-actions")).json()
    # The door's order: the clerk's window closes before the lock is reached.
    assert verdict["manage_file"]["code"] == "invoice_entry_window_closed"


@pytest.mark.parametrize("role", ["admin", "ap_manager", "ap_clerk", "cfo"])
async def test_the_document_verdict_matches_the_door(realdb, role):
    """`manage_file` is null exactly when replace succeeds, and otherwise names
    the code it refuses with — for each role, open and locked."""
    for status, approved_by in (("new", None), ("approved", "Approver")):
        async with realdb.client(key="a", role="admin") as c:
            invoice_id = await _create_invoice_with_file(c, f"PARITY-{role}-{status}")
        await _force_status(realdb, invoice_id, status, approved_by=approved_by)
        async with realdb.client(key="a", role=role) as c:
            verdict = (await c.get(f"/api/invoices/{invoice_id}/review-actions")).json()
            resp = await c.put(
                f"/api/invoices/{invoice_id}/file",
                files={"file": ("p.pdf", b"%PDF-1.4 p", "application/pdf")},
            )
        if verdict["manage_file"] is None:
            assert resp.status_code == 200, (role, status, resp.text)
        else:
            assert resp.json()["detail"]["code"] == verdict["manage_file"]["code"], (
                role,
                status,
            )


# ---------------------------------------------------------------------------
# The document itself is a duplicate signal (decisions §772)
#
# Every door that stores a document stamps `Invoice.file_sha256` and runs the
# narrow document check, so a second copy of a stored file is flagged before
# anyone has read it. The service is covered in test_duplicate_normalization;
# this pins the three HTTP doors this module owns — attach stamps and flags,
# replace re-derives on the new bytes, detach clears the digest and the flag —
# since reverting either the stamp or the refresh at a door leaves the service
# tests green.
# ---------------------------------------------------------------------------

DOCUMENT_CODES = {"duplicate_document", "duplicate_document_unnumbered"}


def _unique_pdf() -> bytes:
    # Unique per run: the tenant keeps every earlier test's `original.pdf`
    # bytes, and a repeated digest would match one of those rows instead.
    return b"%PDF-1.4 " + uuid.uuid4().hex.encode()


async def _create_bill(c, invoice_number: str) -> str:
    create = await c.post(
        "/api/invoices",
        json={
            "currency": "USD",
            "vendor": "Document Dup Vendor Co",
            "invoice_number": invoice_number,
            "amount": "250.00",
        },
    )
    assert create.status_code == 201, create.text
    return create.json()["id"]


async def _document_findings(c, invoice_id: str) -> list[dict]:
    resp = await c.get(f"/api/invoices/{invoice_id}")
    assert resp.status_code == 200, resp.text
    return [w for w in (resp.json().get("warnings") or []) if w.get("code") in DOCUMENT_CODES]


async def _open_duplicate_rows(realdb, invoice_id: str) -> list[APException]:
    mk = realdb.sessionmaker("a")
    async with mk() as s:
        return (
            (
                await s.execute(
                    select(APException).where(
                        APException.invoice_id == uuid.UUID(invoice_id),
                        APException.exception_type == "duplicate",
                        APException.status.in_(("open", "escalated")),
                    )
                )
            )
            .scalars()
            .all()
        )


async def test_attach_replace_and_detach_derive_the_document_duplicate(realdb):
    """Attach: the second bill holding the same bytes is flagged against the
    first (which has a number, so `duplicate_document`), opens ONE
    payment-blocking `duplicate` row on the second only, and both rows carry the
    digest of the bytes. Replace with different bytes: the flag retires and the
    digest moves. A third copy is flagged; detaching its document clears the
    digest and leaves no document code behind."""
    same = _unique_pdf()
    digest = hashlib.sha256(same).hexdigest()
    run = uuid.uuid4().hex[:8]

    async with realdb.client(key="a", role="admin") as c:
        first = await _create_bill(c, f"DOC-DUP-{run}-1")
        second = await _create_bill(c, f"DOC-DUP-{run}-2")
        for inv in (first, second):
            attach = await c.post(
                f"/api/invoices/{inv}/file",
                files={"file": ("copy.pdf", same, "application/pdf")},
            )
            assert attach.status_code == 201, attach.text

        # The first copy duplicates nothing; the second names the first.
        assert await _document_findings(c, first) == []
        findings = await _document_findings(c, second)
        assert [w["code"] for w in findings] == ["duplicate_document"]
        assert findings[0]["params"]["invoiceNumber"] == f"DOC-DUP-{run}-1"
        assert [r["invoice_id"] for r in findings[0]["related_invoices"]] == [first]

        first_row = await _get_invoice_row(realdb, first)
        second_row = await _get_invoice_row(realdb, second)
        assert first_row.file_sha256 == digest
        assert second_row.file_sha256 == digest
        assert first_row.entity_id is not None and first_row.entity_id == second_row.entity_id
        assert await _open_duplicate_rows(realdb, first) == []
        assert len(await _open_duplicate_rows(realdb, second)) == 1

        # Replace: different bytes retire the finding and move the digest.
        different = _unique_pdf()
        replace = await c.put(
            f"/api/invoices/{second}/file",
            files={"file": ("other.pdf", different, "application/pdf")},
        )
        assert replace.status_code == 200, replace.text
        assert await _document_findings(c, second) == []
        second_row = await _get_invoice_row(realdb, second)
        assert second_row.file_sha256 == hashlib.sha256(different).hexdigest()
        assert second_row.file_sha256 != digest

        # A third copy of the first document is flagged ...
        third = await _create_bill(c, f"DOC-DUP-{run}-3")
        attach = await c.post(
            f"/api/invoices/{third}/file",
            files={"file": ("copy.pdf", same, "application/pdf")},
        )
        assert attach.status_code == 201, attach.text
        assert [w["code"] for w in await _document_findings(c, third)] == ["duplicate_document"]
        assert (await _get_invoice_row(realdb, third)).file_sha256 == digest
        assert len(await _open_duplicate_rows(realdb, third)) == 1

        # ... and detaching it clears the digest and the document code (§772).
        detach = await c.delete(f"/api/invoices/{third}/file")
        assert detach.status_code == 200, detach.text
        assert await _document_findings(c, third) == []
        third_row = await _get_invoice_row(realdb, third)
        assert third_row.file_key is None
        assert third_row.file_sha256 is None

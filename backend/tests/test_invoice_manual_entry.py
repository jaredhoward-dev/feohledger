"""Real-DB coverage for manually-entered invoices (no OCR/extraction).

`POST /api/invoices` already created a fully-keyed invoice at `new` status
with no file — this pins that path plus the new `POST /{id}/file` companion
endpoint that lets a manually-entered invoice carry its source document.
`attach_invoice_file` is attach-only: it refuses once the invoice already has
a file (409), and it never triggers extraction — a manually-entered invoice
stays exactly as keyed in.
"""

import uuid
from decimal import Decimal

from sqlalchemy import select, update

from app.models.invoice import Invoice, InvoiceStatus
from app.models.workflow import AuditLog


async def test_manual_create_lands_at_new_with_no_file(realdb):
    org_id = realdb.info("a").org_id
    async with realdb.client(key="a", role="ap_manager") as c:
        resp = await c.post(
            "/api/invoices",
            json={
                "vendor": "Manual Vendor Co",
                "invoice_number": "MANUAL-001",
                "amount": "500.00",
                "currency": "USD",
            },
        )
    assert resp.status_code == 201, resp.text
    body = resp.json()
    assert body["status"] == "new"
    assert body["file_url"] is None

    mk = realdb.sessionmaker("a")
    async with mk() as s:
        inv = (await s.execute(select(Invoice).where(Invoice.id == body["id"]))).scalar_one()
        assert inv.organization_id == org_id
        assert inv.status == InvoiceStatus.new
        assert inv.amount == Decimal("500.00")
        assert inv.file_key is None


async def test_manual_create_stamps_uploaded_by_id(realdb):
    """A hand-keyed invoice must carry the same authorship tracking a file
    upload gets (`app/api/workflow.py`) — otherwise `approval_chain.
    violates_segregation` treats it as a NULL-uploader "pre-existing" row and
    exempts it from segregation of duties entirely (the creator could then
    approve their own fabricated invoice with zero friction)."""
    actor_id = realdb.info("a").users["ap_manager"]
    async with realdb.client(key="a", role="ap_manager") as c:
        resp = await c.post(
            "/api/invoices",
            json={
                "vendor": "SoD Test Vendor",
                "invoice_number": "SOD-001",
                "amount": "500.00",
                "currency": "USD",
            },
        )
    assert resp.status_code == 201, resp.text
    body = resp.json()

    mk = realdb.sessionmaker("a")
    async with mk() as s:
        inv = (await s.execute(select(Invoice).where(Invoice.id == body["id"]))).scalar_one()
        assert inv.uploaded_by_id == actor_id


async def test_manual_create_then_self_approve_is_blocked_by_segregation(realdb):
    """End-to-end proof the SoD gap is closed at the API, not just on the
    model: the same user who hand-keyed an invoice cannot also approve it."""
    async with realdb.client(key="a", role="ap_manager") as c:
        create = await c.post(
            "/api/invoices",
            json={
                "vendor": "SoD Approve Test Vendor",
                "invoice_number": "SOD-002",
                "amount": "500.00",
                "currency": "USD",
            },
        )
        assert create.status_code == 201, create.text
        invoice_id = create.json()["id"]

        # Into review, where the approve door accepts a decision at all
        # (`review.refuse_unless_in_review`) — so the 403 below is the
        # segregation gate, not the stage.
        async with realdb.sessionmaker("a")() as s:
            (await s.get(Invoice, uuid.UUID(invoice_id))).status = InvoiceStatus.ready_for_review
            await s.commit()

        resp = await c.post(f"/api/invoices/{invoice_id}/approve", json={})
    assert resp.status_code == 403, resp.text
    assert resp.json()["detail"]["code"] == "approval_segregation"
    # The harness workspace has several active users: no sole-user hint.
    assert "sole_user" not in (resp.json()["detail"].get("params") or {})


async def _self_approve_refusal(realdb, number: str) -> dict:
    async with realdb.client(key="a", role="ap_manager") as c:
        create = await c.post(
            "/api/invoices",
            json={
                "vendor": "SoD Sole Vendor",
                "invoice_number": number,
                "amount": "50.00",
                "currency": "USD",
            },
        )
        assert create.status_code == 201, create.text
        invoice_id = create.json()["id"]
        async with realdb.sessionmaker("a")() as s:
            (await s.get(Invoice, uuid.UUID(invoice_id))).status = InvoiceStatus.ready_for_review
            await s.commit()
        resp = await c.post(f"/api/invoices/{invoice_id}/approve", json={})
        verdicts = await c.get(f"/api/invoices/{invoice_id}/review-actions")
    assert resp.status_code == 403, resp.text
    assert verdicts.status_code == 200, verdicts.text
    return {"approve": resp.json()["detail"], "verdict": verdicts.json()["approve"]}


async def test_sole_user_segregation_refusal_carries_the_hint(realdb, monkeypatch):
    """A one-person workspace's segregation refusal says so in ``params``, on
    the approve door and on its pre-click verdict alike, so the client can
    offer the way out (invite a second approver / turn segregation off)."""

    async def _sole(_actor_id, _organization_id):
        return True

    monkeypatch.setattr("app.services.approval_chain.is_sole_active_user", _sole)
    got = await _self_approve_refusal(realdb, "SOD-SOLE-1")
    for detail in got.values():
        assert detail["code"] == "approval_segregation"
        assert detail["params"]["sole_user"] is True


async def test_is_sole_active_user_counts_the_actors_workspace(realdb):
    """The harness org has several active users; an unknown id is never sole,
    nor is anyone in a workspace they are not a member of."""
    from app.models.user import User
    from app.services.approval_chain import is_sole_active_user

    async with realdb.control_sessionmaker()() as s:
        user_id = await s.scalar(
            select(User.id).where(User.email == realdb.email("a", "ap_manager"))
        )
    assert user_id is not None
    org_a, org_b = realdb.info("a").org_id, realdb.info("b").org_id
    assert await is_sole_active_user(user_id, org_a) is False
    assert await is_sole_active_user(uuid.uuid4(), org_a) is False
    assert await is_sole_active_user(user_id, org_b) is False


async def test_manual_create_runs_duplicate_detection(realdb):
    """A byte-identical resubmission (same vendor + invoice number + amount)
    must raise the same `duplicate` warning + exception the extraction path
    gets — `create_invoice` never called `refresh_warnings` before, so this
    detection layer was entirely dark for hand-keyed invoices."""
    async with realdb.client(key="a", role="ap_manager") as c:
        first = await c.post(
            "/api/invoices",
            json={
                "vendor": "Dupe Test Vendor",
                "invoice_number": "DUPE-001",
                "amount": "2500.00",
                "currency": "USD",
            },
        )
        assert first.status_code == 201, first.text

        second = await c.post(
            "/api/invoices",
            json={
                "vendor": "Dupe Test Vendor",
                "invoice_number": "DUPE-001",
                "amount": "2500.00",
                "currency": "USD",
            },
        )
        assert second.status_code == 201, second.text
        second_body = second.json()

    warnings = second_body["warnings"] or []
    assert any(w.get("type") == "duplicate" for w in warnings), second_body

    mk = realdb.sessionmaker("a")
    async with mk() as s:
        from app.models.exception import Exception as ExceptionModel

        rows = (
            (
                await s.execute(
                    select(ExceptionModel).where(
                        ExceptionModel.invoice_id == second_body["id"],
                        ExceptionModel.exception_type == "duplicate",
                    )
                )
            )
            .scalars()
            .all()
        )
        assert len(rows) == 1, "expected exactly one open duplicate exception"
        assert rows[0].status == "open"


async def test_ap_clerk_can_manually_create_an_invoice_and_is_its_uploader(realdb):
    """Entering invoices is the AP clerk's job (`api/invoice_entry`), and a
    clerk-keyed invoice carries the clerk as `uploaded_by_id` — the column
    segregation of duties keys on — exactly as a manager-keyed one does."""
    clerk_id = realdb.info("a").users["ap_clerk"]
    async with realdb.client(key="a", role="ap_clerk") as c:
        resp = await c.post(
            "/api/invoices",
            json={
                "currency": "USD",
                "vendor": "X",
                "invoice_number": "CLERK-001",
                "amount": "1.00",
            },
        )
    assert resp.status_code == 201, resp.text

    mk = realdb.sessionmaker("a")
    async with mk() as s:
        inv = (await s.execute(select(Invoice).where(Invoice.id == resp.json()["id"]))).scalar_one()
    assert inv.uploaded_by_id == clerk_id
    assert inv.status == InvoiceStatus.new


async def test_attach_file_to_manual_invoice_succeeds_once(realdb):
    async with realdb.client(key="a", role="admin") as c:
        create = await c.post(
            "/api/invoices",
            json={
                "currency": "USD",
                "vendor": "File Vendor Co",
                "invoice_number": "MANUAL-FILE-001",
                "amount": "125.00",
            },
        )
        invoice_id = create.json()["id"]

        attach = await c.post(
            f"/api/invoices/{invoice_id}/file",
            files={"file": ("invoice.pdf", b"%PDF-1.4 fake", "application/pdf")},
        )
        assert attach.status_code == 201, attach.text
        body = attach.json()
        assert body["file_url"] is not None
        assert body["file_url"].startswith("/api/invoices/file/")
        # No extraction ran — manual entry keeps its keyed-in fields verbatim.
        assert body["status"] == "new"
        assert body["invoice_number"] == "MANUAL-FILE-001"

        # A second attach attempt is refused — attach-only, not replace.
        again = await c.post(
            f"/api/invoices/{invoice_id}/file",
            files={"file": ("other.pdf", b"%PDF-1.4 other", "application/pdf")},
        )
        assert again.status_code == 409

    mk = realdb.sessionmaker("a")
    async with mk() as s:
        rows = (
            (
                await s.execute(
                    select(AuditLog).where(
                        AuditLog.entity_id == invoice_id,
                        AuditLog.action == "invoice.file_attached",
                    )
                )
            )
            .scalars()
            .all()
        )
        assert len(rows) == 1
        assert rows[0].details["filename"] == "invoice.pdf"


async def test_attach_file_rejects_disallowed_content_type(realdb):
    async with realdb.client(key="a", role="admin") as c:
        create = await c.post(
            "/api/invoices",
            json={
                "currency": "USD",
                "vendor": "V",
                "invoice_number": "MANUAL-BAD-001",
                "amount": "1.00",
            },
        )
        invoice_id = create.json()["id"]

        resp = await c.post(
            f"/api/invoices/{invoice_id}/file",
            files={"file": ("virus.exe", b"MZ\x90\x00", "application/x-msdownload")},
        )
    assert resp.status_code == 400

    mk = realdb.sessionmaker("a")
    async with mk() as s:
        inv = (await s.execute(select(Invoice).where(Invoice.id == invoice_id))).scalar_one()
        assert inv.file_key is None


async def test_manual_create_writes_an_invoice_created_audit_row(realdb):
    """Manual entry produced NO audit row at all: the invoice stays at `new`, so
    `transition_invoice` never fires and a SOX export opened at
    `invoice.approved` with the creation event, actor and timestamp missing.
    Every sibling ingest path audits (`invoice.uploaded`, `invoice.file_attached`,
    `invoice.edited`), and `services/recurring_invoices` already writes exactly
    this action."""
    import uuid

    number = f"MANUAL-AUDIT-{uuid.uuid4().hex[:8]}"
    async with realdb.client(key="a", role="ap_manager") as c:
        resp = await c.post(
            "/api/invoices",
            json={
                "vendor": "Audited Manual Vendor",
                "invoice_number": number,
                "amount": "1234.56",
                "currency": "USD",
            },
        )
    assert resp.status_code == 201, resp.text
    invoice_id = resp.json()["id"]
    actor_id = realdb.info("a").users["ap_manager"]

    mk = realdb.sessionmaker("a")
    async with mk() as s:
        rows = (
            (
                await s.execute(
                    select(AuditLog).where(
                        AuditLog.entity_id == invoice_id,
                        AuditLog.action == "invoice.created",
                    )
                )
            )
            .scalars()
            .all()
        )
    assert len(rows) == 1, [r.action for r in rows]
    row = rows[0]
    assert row.entity_type == "invoice"
    assert row.actor_id == actor_id
    assert row.created_at is not None
    details = row.details or {}
    assert details["source"] == "manual"
    assert details["invoice_number"] == number
    # Money is an exact decimal STRING on the wire — never a float.
    assert details["amount"] == "1234.56"
    assert isinstance(details["amount"], str)
    assert details["currency"] == "USD"
    assert details["status"] == "new"
    assert details["vendor_action"] in {"linked", "created"}
    # PII-free: no address / tax id / bank detail leaks into the trail.
    assert set(details) == {
        "source",
        "invoice_number",
        "amount",
        "currency",
        "vendor_action",
        "status",
    }


async def test_manual_create_audit_row_is_on_the_invoice_trail(realdb):
    """The row must be correlation-keyed to the invoice so `/api/audit/invoice/{id}`
    (the SOX per-invoice export) actually returns it."""
    import uuid

    async with realdb.client(key="a", role="ap_manager") as c:
        resp = await c.post(
            "/api/invoices",
            json={
                "currency": "USD",
                "vendor": "Trail Vendor",
                "invoice_number": f"MANUAL-TRAIL-{uuid.uuid4().hex[:8]}",
                "amount": "10.00",
            },
        )
    assert resp.status_code == 201, resp.text
    invoice_id = resp.json()["id"]

    async with realdb.client(key="a", role="admin") as c:
        trail = await c.get(f"/api/audit/invoice/{invoice_id}")
    assert trail.status_code == 200, trail.text
    entries = trail.json()
    actions = [e["action"] for e in entries]
    assert "invoice.created" in actions, actions


async def test_an_invoice_due_before_it_is_dated_is_refused_at_entry(realdb):
    """Live QuickBooks sandbox, 2026-10-20: moving an invoice's date out of a
    closed period left it due five days before it was dated, and the bill that
    posted was invalid in QuickBooks. Entry refuses the pair; an edit is judged
    on the pair as it will stand."""
    body = {
        "vendor": "Date Order Co",
        "invoice_number": "DATES-001",
        "amount": "10.00",
        "currency": "USD",
        "invoice_date": "2026-10-20",
        "due_date": "2026-10-15",
    }
    async with realdb.client(key="a", role="ap_manager") as c:
        refused = await c.post("/api/invoices", json=body)
        assert refused.status_code == 422, refused.text
        assert refused.json()["detail"]["code"] == "invoice_due_before_date"

        created = await c.post("/api/invoices", json={**body, "invoice_date": "2026-10-01"})
        assert created.status_code == 201, created.text
        inv_id = created.json()["id"]

        # Moving the date past the due date alone is refused...
        moved = await c.patch(f"/api/invoices/{inv_id}", json={"invoice_date": "2026-10-20"})
        assert moved.status_code == 422, moved.text
        assert moved.json()["detail"]["code"] == "invoice_due_before_date"
        # ...moving both together is not, and neither is an edit of other fields.
        both = await c.patch(
            f"/api/invoices/{inv_id}",
            json={"invoice_date": "2026-10-20", "due_date": "2026-11-19"},
        )
        assert both.status_code == 200, both.text
        other = await c.patch(f"/api/invoices/{inv_id}", json={"description": "fine"})
        assert other.status_code == 200, other.text


async def test_a_create_must_state_its_currency(realdb):
    """`POST /api/invoices` used to book an omitted currency as USD (decisions
    §473). An omitted, null or blank code is now the coded 422
    `invoice_currency_required`, a malformed one `invoice_currency_invalid`,
    and none of them writes a row."""
    number = f"CUR-CREATE-{uuid.uuid4().hex[:8]}"
    base = {"vendor": "Currency Create Co", "invoice_number": number, "amount": "10.00"}
    async with realdb.client(key="a", role="ap_manager") as c:
        for body, code in [
            (base, "invoice_currency_required"),
            ({**base, "currency": None}, "invoice_currency_required"),
            ({**base, "currency": "  "}, "invoice_currency_required"),
            ({**base, "currency": "EURO"}, "invoice_currency_invalid"),
        ]:
            resp = await c.post("/api/invoices", json=body)
            assert resp.status_code == 422, resp.text
            assert resp.json()["detail"]["code"] == code

        created = await c.post("/api/invoices", json={**base, "currency": " eur "})
        assert created.status_code == 201, created.text
        assert created.json()["currency"] == "EUR"

    async with realdb.sessionmaker("a")() as s:
        rows = (
            (await s.execute(select(Invoice).where(Invoice.invoice_number == number)))
            .scalars()
            .all()
        )
    assert [r.currency for r in rows] == ["EUR"]


async def test_an_edit_cannot_clear_or_garble_the_currency(realdb):
    """`invoices.currency` is NOT NULL, so a blanked currency used to land as
    `""`, a "no currency" every money path then had to recognise (decisions
    §457). An edit may change the currency, never erase it; and a row already
    blank stays editable for everything else (decisions §460)."""
    body = {
        "vendor": "Currency Edit Co",
        "invoice_number": "CUR-EDIT-001",
        "amount": "10.00",
        "currency": "USD",
    }
    async with realdb.client(key="a", role="ap_manager") as c:
        created = await c.post("/api/invoices", json=body)
        assert created.status_code == 201, created.text
        inv_id = created.json()["id"]

        for blank in ("", "   ", None):
            resp = await c.patch(f"/api/invoices/{inv_id}", json={"currency": blank})
            assert resp.status_code == 422, resp.text
            assert resp.json()["detail"]["code"] == "invoice_currency_required"
        for bad in ("EURO", "US", "ÄÖÜ"):
            resp = await c.patch(f"/api/invoices/{inv_id}", json={"currency": bad})
            assert resp.status_code == 422, resp.text
            detail = resp.json()["detail"]
            assert detail["code"] == "invoice_currency_invalid"
            assert detail["params"] == {"value": bad}

        async with realdb.sessionmaker("a")() as s:
            row = (
                await s.execute(select(Invoice).where(Invoice.id == uuid.UUID(inv_id)))
            ).scalar_one()
            assert row.currency == "USD"

        changed = await c.patch(f"/api/invoices/{inv_id}", json={"currency": " eur "})
        assert changed.status_code == 200, changed.text
        assert changed.json()["currency"] == "EUR"

        # A row whose currency is unknown (NULL: an upload extraction found no
        # code in, or a pre-0136 "" blank) is not held hostage: an edit that
        # leaves the currency out still saves, and reads back as unknown.
        async with realdb.sessionmaker("a")() as s:
            await s.execute(
                update(Invoice).where(Invoice.id == uuid.UUID(inv_id)).values(currency=None)
            )
            await s.commit()
        other = await c.patch(f"/api/invoices/{inv_id}", json={"description": "still editable"})
        assert other.status_code == 200, other.text
        assert other.json()["currency"] is None
        # Naming no currency explicitly is still refused, not written as NULL.
        cleared = await c.patch(f"/api/invoices/{inv_id}", json={"currency": None})
        assert cleared.status_code == 422, cleared.text
        assert cleared.json()["detail"]["code"] == "invoice_currency_required"
        # ...and naming a real code is how it gets one.
        fixed = await c.patch(f"/api/invoices/{inv_id}", json={"currency": "GBP"})
        assert fixed.status_code == 200, fixed.text
        assert fixed.json()["currency"] == "GBP"


async def _create(c, **over):
    body = {"vendor": "Fils Co", "invoice_number": f"FILS-{uuid.uuid4().hex[:8]}"}
    body.update(over)
    resp = await c.post("/api/invoices", json=body)
    assert resp.status_code == 201, resp.text
    return resp.json()["id"]


async def _stored(realdb, inv_id):
    async with realdb.sessionmaker("a")() as s:
        return (await s.execute(select(Invoice).where(Invoice.id == inv_id))).scalar_one()


async def test_a_patch_without_currency_is_held_to_the_invoices_own_code(realdb):
    """An amount-only correction of a KWD invoice was refused at three places:
    the body has no currency, so the schema held it to two. The handler judges
    it against the stored code (decisions §823)."""
    async with realdb.client(key="a", role="ap_manager") as c:
        kwd = await _create(c, amount="1234.567", currency="KWD")
        usd = await _create(c, amount="10.00", currency="USD")

        ok = await c.patch(f"/api/invoices/{kwd}", json={"amount": "1.234"})
        assert ok.status_code == 200, ok.text
        assert (await _stored(realdb, kwd)).amount == Decimal("1.234")

        refused = await c.patch(f"/api/invoices/{usd}", json={"amount": "1.234"})
        assert refused.status_code == 422, refused.text
        [err] = refused.json()["detail"]
        assert err["loc"] == ["body", "amount"]
        assert err["msg"] == "amount has more decimal places than USD allows"
        assert (await _stored(realdb, usd)).amount == Decimal("10.00")

        too_fine = await c.patch(f"/api/invoices/{kwd}", json={"tax_amount": "0.1234"})
        assert too_fine.status_code == 422, too_fine.text


async def test_recoding_a_fils_invoice_to_cents_is_refused_never_rounded(realdb):
    """PATCH {"currency": "USD"} on a KWD 1234.567 invoice kept 1234.567 as a
    USD amount. Rounding it to 1234.57 would change money nobody edited, so
    the re-code is refused naming the field; a figure that fits moves over."""
    from app.models.invoice import InvoiceLineItem

    async with realdb.client(key="a", role="ap_manager") as c:
        header = await _create(c, amount="1234.567", currency="KWD")
        refused = await c.patch(f"/api/invoices/{header}", json={"currency": "USD"})
        assert refused.status_code == 422, refused.text
        assert refused.json()["detail"][0]["loc"] == ["body", "amount"]
        assert refused.json()["detail"][0]["msg"] == (
            "amount has more decimal places than USD allows"
        )
        stored = await _stored(realdb, header)
        assert (stored.currency, stored.amount) == ("KWD", Decimal("1234.567"))

        # The same edit that also corrects the amount is fine.
        both = await c.patch(
            f"/api/invoices/{header}", json={"currency": "USD", "amount": "1234.57"}
        )
        assert both.status_code == 200, both.text

        lined = await _create(c, amount="1234.560", currency="KWD")
        async with realdb.sessionmaker("a")() as s:
            s.add(InvoiceLineItem(invoice_id=uuid.UUID(lined), total=Decimal("9.876")))
            await s.commit()
        refused = await c.patch(f"/api/invoices/{lined}", json={"currency": "USD"})
        assert refused.status_code == 422, refused.text
        assert refused.json()["detail"][0]["loc"] == ["body", "line_items.total"]
        assert (await _stored(realdb, lined)).currency == "KWD"

        whole = await _create(c, amount="1234.560", currency="KWD")
        moved = await c.patch(f"/api/invoices/{whole}", json={"currency": "BHD"})
        assert moved.status_code == 200, moved.text
        moved = await c.patch(f"/api/invoices/{whole}", json={"currency": "USD"})
        assert moved.status_code == 200, moved.text
        stored = await _stored(realdb, whole)
        assert (stored.currency, stored.amount) == ("USD", Decimal("1234.56"))

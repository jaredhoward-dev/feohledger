"""Supplier-portal self-service — PO flip, remittance, company self-update.

DB-backed (the `realdb` fixture) because the security-critical behaviour here
is data-layer: a flipped invoice carries the right vendor_id + Decimal amount,
a bank change stages WITHOUT mutating the vendor, and AP approval applies it.
Source-level mocks can't prove the staging table actually leaves the vendor
untouched — only a real round-trip can.

Each test uses ONE tenant sessionmaker (`realdb.sessionmaker`) threaded through
every seed/read so a single engine is reused per test — matching the stable
pattern in `test_credit_memos.py`.
"""

from __future__ import annotations

import asyncio
import uuid
from datetime import UTC, datetime
from decimal import Decimal
from unittest.mock import AsyncMock, patch

import pytest
from fastapi import HTTPException
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError

from app.api.deps import create_vendor_access_token
from app.models.invoice import Invoice, InvoiceLineItem, InvoiceStatus
from app.models.payment import Payment, PaymentRun
from app.models.procurement import UNISSUED_PO_STATUS, POLineItem, PurchaseOrder
from app.models.vendor import Vendor
from app.models.vendor_change_request import VendorChangeRequest
from app.models.vendor_user import VendorUser
from app.models.workflow import AuditLog

TENANT = "a"


async def _seed_vendor_and_user(mk, org_id, *, name="Acme Supply") -> tuple[uuid.UUID, uuid.UUID]:
    vendor_id = uuid.uuid4()
    vu_id = uuid.uuid4()
    async with mk() as s:
        s.add(
            Vendor(
                id=vendor_id,
                name=name,
                organization_id=org_id,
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


def _portal_client(realdb, vendor_user_id: uuid.UUID, vendor_id: uuid.UUID):
    """A realdb ASGI client carrying a vendor JWT instead of an employee one."""
    token = create_vendor_access_token(vendor_user_id, vendor_id)
    client = realdb.client(key=TENANT, role=None)
    client.headers["Authorization"] = f"Bearer {token}"
    return client


# ---------------------------------------------------------------------------
# PO flip
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_po_flip_creates_invoice_from_po(realdb):
    org_id = realdb.info(TENANT).org_id
    mk = realdb.sessionmaker(TENANT)
    vendor_id, vu_id = await _seed_vendor_and_user(mk, org_id)

    po_id = uuid.uuid4()
    async with mk() as s:
        s.add(
            PurchaseOrder(
                id=po_id,
                po_number="PO-FLIP-1",
                vendor_id=vendor_id,
                total=Decimal("4250.75"),
                status="open",
                organization_id=org_id,
            )
        )
        s.add(
            POLineItem(
                po_id=po_id,
                description="Widgets",
                quantity=Decimal("10"),
                unit_price=Decimal("425.075"),
                total=Decimal("4250.75"),
            )
        )
        await s.commit()

    async with _portal_client(realdb, vu_id, vendor_id) as client:
        resp = await client.post(f"/api/portal/purchase-orders/{po_id}/flip")
    assert resp.status_code == 202, resp.text
    body = resp.json()
    assert body["status"] in (InvoiceStatus.new.value, "pending")

    async with mk() as s:
        inv = (
            await s.execute(select(Invoice).where(Invoice.id == uuid.UUID(body["id"])))
        ).scalar_one()
        assert inv.vendor_id == vendor_id
        assert inv.po_number == "PO-FLIP-1"
        assert inv.amount == Decimal("4250.75")
        assert isinstance(inv.amount, Decimal)
        lines = (
            (await s.execute(select(InvoiceLineItem).where(InvoiceLineItem.invoice_id == inv.id)))
            .scalars()
            .all()
        )
        assert lines  # PO line copied across
        assert lines[0].description == "Widgets"
        actions = {r.action for r in (await s.execute(select(AuditLog))).scalars().all()}
    assert "invoice.created_from_po" in actions


@pytest.mark.asyncio
async def test_portal_pos_carry_their_own_currency_and_the_flip_inherits_it(realdb):
    """A supplier sees each PO in the currency it was raised in, and an
    invoice flipped from it is booked in that currency.

    `PortalPOListItem.currency` defaulted to "USD" and the handler never set
    it, so every PO a supplier saw read as dollars; the flip hardcoded "USD"
    on the invoice too — a EUR order billed as a USD invoice of the same
    figure (decisions §197). A PO that records no currency is served `null`
    (the portal renders it bare), not a borrowed code.
    """
    org_id = realdb.info(TENANT).org_id
    mk = realdb.sessionmaker(TENANT)
    vendor_id, vu_id = await _seed_vendor_and_user(mk, org_id)
    eur_id, bare_id = uuid.uuid4(), uuid.uuid4()
    async with mk() as s:
        for po_id, number, currency in ((eur_id, "PO-P-EUR", "EUR"), (bare_id, "PO-P-NONE", None)):
            s.add(
                PurchaseOrder(
                    id=po_id,
                    po_number=number,
                    vendor_id=vendor_id,
                    total=Decimal("300.00"),
                    currency=currency,
                    status="open",
                    organization_id=org_id,
                )
            )
        await s.commit()

    async with _portal_client(realdb, vu_id, vendor_id) as client:
        listed = (await client.get("/api/portal/purchase-orders")).json()["items"]
        eur_detail = (await client.get(f"/api/portal/purchase-orders/{eur_id}")).json()
        bare_detail = (await client.get(f"/api/portal/purchase-orders/{bare_id}")).json()
        flipped = await client.post(f"/api/portal/purchase-orders/{eur_id}/flip")
    assert flipped.status_code == 202, flipped.text

    assert {row["po_number"]: row["currency"] for row in listed} == {
        "PO-P-EUR": "EUR",
        "PO-P-NONE": None,
    }
    assert eur_detail["currency"] == "EUR"
    assert bare_detail["currency"] is None
    async with mk() as s:
        inv = (
            await s.execute(select(Invoice).where(Invoice.id == uuid.UUID(flipped.json()["id"])))
        ).scalar_one()
    assert inv.currency == "EUR"


@pytest.mark.asyncio
async def test_flipping_a_currency_less_po_books_an_unknown_currency_invoice(realdb):
    """A PO that records no currency yields an invoice that records none
    either — NULL, "unknown" (decisions §473) — never the old `"USD"`
    placeholder, which billed a EUR order's figure as dollars."""
    org_id = realdb.info(TENANT).org_id
    mk = realdb.sessionmaker(TENANT)
    vendor_id, vu_id = await _seed_vendor_and_user(mk, org_id)
    po_id = uuid.uuid4()
    async with mk() as s:
        s.add(
            PurchaseOrder(
                id=po_id,
                po_number="PO-P-NOCUR",
                vendor_id=vendor_id,
                total=Decimal("300.00"),
                currency=None,
                status="open",
                organization_id=org_id,
            )
        )
        await s.commit()

    async with _portal_client(realdb, vu_id, vendor_id) as client:
        flipped = await client.post(f"/api/portal/purchase-orders/{po_id}/flip")
    assert flipped.status_code == 202, flipped.text
    async with mk() as s:
        inv = (
            await s.execute(select(Invoice).where(Invoice.id == uuid.UUID(flipped.json()["id"])))
        ).scalar_one()
    assert inv.currency is None
    assert inv.reporting_amount is None


@pytest.mark.asyncio
async def test_po_flip_is_idempotent(realdb):
    """Two flips of the same PO from the same vendor return the same invoice
    — a double-click can't mint two invoices that each seed the payment path."""
    org_id = realdb.info(TENANT).org_id
    mk = realdb.sessionmaker(TENANT)
    vendor_id, vu_id = await _seed_vendor_and_user(mk, org_id)
    po_id = uuid.uuid4()
    async with mk() as s:
        s.add(
            PurchaseOrder(
                id=po_id,
                po_number="PO-FLIP-DUP",
                vendor_id=vendor_id,
                total=Decimal("100.00"),
                status="open",
                organization_id=org_id,
            )
        )
        await s.commit()

    async with _portal_client(realdb, vu_id, vendor_id) as client:
        first = await client.post(f"/api/portal/purchase-orders/{po_id}/flip")
        second = await client.post(f"/api/portal/purchase-orders/{po_id}/flip")
    assert first.status_code == 202
    assert second.status_code == 202
    assert first.json()["id"] == second.json()["id"]

    async with mk() as s:
        count = (
            await s.execute(
                select(func.count()).select_from(Invoice).where(Invoice.po_number == "PO-FLIP-DUP")
            )
        ).scalar()
    assert count == 1


@pytest.mark.asyncio
async def test_po_flip_marker_has_db_level_unique_guard(realdb):
    """The durable backstop: the partial unique index on the `po-flip:<po_id>`
    marker (migration 0024 / Invoice.__table_args__) rejects a second invoice
    for the same PO at the DB layer, so a race that slips past the app-level
    existing-invoice check still cannot persist two payment-seeding invoices."""
    org_id = realdb.info(TENANT).org_id
    mk = realdb.sessionmaker(TENANT)
    vendor_id, _ = await _seed_vendor_and_user(mk, org_id)
    po_id = uuid.uuid4()
    marker = f"po-flip:{po_id}"

    async with mk() as s:
        s.add(
            Invoice(
                invoice_number="",
                vendor_name="Acme",
                vendor_id=vendor_id,
                amount=Decimal("10.00"),
                currency="USD",
                status=InvoiceStatus.new,
                reference_number=marker,
                organization_id=org_id,
            )
        )
        await s.commit()

    # A second invoice carrying the identical flip marker must be rejected by
    # the partial unique index — independent of any application-level check.
    with pytest.raises(IntegrityError):
        async with mk() as s:
            s.add(
                Invoice(
                    invoice_number="",
                    vendor_name="Acme",
                    vendor_id=vendor_id,
                    amount=Decimal("10.00"),
                    currency="USD",
                    status=InvoiceStatus.new,
                    reference_number=marker,
                    organization_id=org_id,
                )
            )
            await s.commit()

    # An ordinary invoice (reference_number not a flip marker) is unaffected —
    # the predicate keeps the constraint scoped to flips only.
    async with mk() as s:
        s.add(
            Invoice(
                invoice_number="",
                vendor_name="Acme",
                vendor_id=vendor_id,
                amount=Decimal("5.00"),
                currency="USD",
                status=InvoiceStatus.new,
                reference_number="REF-NORMAL-001",
                organization_id=org_id,
            )
        )
        s.add(
            Invoice(
                invoice_number="",
                vendor_name="Acme",
                vendor_id=vendor_id,
                amount=Decimal("6.00"),
                currency="USD",
                status=InvoiceStatus.new,
                reference_number="REF-NORMAL-001",
                organization_id=org_id,
            )
        )
        await s.commit()  # no raise — duplicate non-flip references are allowed


@pytest.mark.asyncio
async def test_po_flip_cross_vendor_404(realdb):
    """A PO owned by a different vendor is invisible — 404, never flipped."""
    org_id = realdb.info(TENANT).org_id
    mk = realdb.sessionmaker(TENANT)
    vendor_id, vu_id = await _seed_vendor_and_user(mk, org_id)
    other_vendor_id, _ = await _seed_vendor_and_user(mk, org_id, name="Other Co")
    po_id = uuid.uuid4()
    async with mk() as s:
        s.add(
            PurchaseOrder(
                id=po_id,
                po_number="PO-OTHER",
                vendor_id=other_vendor_id,
                total=Decimal("999.00"),
                status="open",
                organization_id=org_id,
            )
        )
        await s.commit()

    async with _portal_client(realdb, vu_id, vendor_id) as client:
        resp = await client.post(f"/api/portal/purchase-orders/{po_id}/flip")
    assert resp.status_code == 404


@pytest.mark.asyncio
async def test_po_flip_recovery_path_does_not_leak_foreign_invoice(realdb):
    """IntegrityError-recovery isolation: if the `po-flip:<po_id>` marker slot is
    already occupied by ANOTHER vendor's invoice, the losing flush's recovery
    query must be vendor-scoped — it must NOT hand our vendor the foreign
    invoice's id / correlation_id / status.

    We seed a foreign-vendor invoice carrying our PO's flip marker, then flip the
    PO as our vendor, once as the request sees it and once with the first look
    missing the marker, as when the other write lands in between: the insert
    then collides on the partial unique marker index → IntegrityError → the
    recovery branch runs. (An unscoped recovery — the bug — would return the
    other supplier's non-public identifiers.)
    """
    from types import SimpleNamespace

    from app.api.portal import flip_purchase_order

    org_id = realdb.info(TENANT).org_id
    mk = realdb.sessionmaker(TENANT)
    vendor_id, vu_id = await _seed_vendor_and_user(mk, org_id, name="Mine Co")
    foreign_vendor_id, _ = await _seed_vendor_and_user(mk, org_id, name="Foreign Co")

    po_id = uuid.uuid4()
    foreign_invoice_id = uuid.uuid4()
    marker = f"po-flip:{po_id}"
    async with mk() as s:
        # Our vendor owns the PO (so the fast-path PO lookup passes)…
        s.add(
            PurchaseOrder(
                id=po_id,
                po_number="PO-RACE",
                vendor_id=vendor_id,
                total=Decimal("100.00"),
                status="open",
                organization_id=org_id,
            )
        )
        # …but the flip marker slot is already taken by a FOREIGN vendor's invoice.
        s.add(
            Invoice(
                id=foreign_invoice_id,
                invoice_number="",
                vendor_name="Foreign Co",
                vendor_id=foreign_vendor_id,
                amount=Decimal("100.00"),
                currency="USD",
                status=InvoiceStatus.new,
                reference_number=marker,
                organization_id=org_id,
            )
        )
        await s.commit()

    vu = SimpleNamespace(id=vu_id, vendor_id=vendor_id)
    # No invoice for OUR vendor to replay, and the marker can never be used
    # again, so it is the already-invoiced refusal (it used to be a 500),
    # naming nothing of the foreign invoice.
    async with mk() as s, realdb.control_sessionmaker()() as ctrl:
        with pytest.raises(HTTPException) as exc:
            await flip_purchase_order(po_id=po_id, db=s, ctrl_db=ctrl, vu=vu, idempotency_key=None)
    assert exc.value.status_code == 409
    assert exc.value.detail == _ALREADY_INVOICED

    unseen = patch("app.api.portal._pos_already_invoiced", AsyncMock(return_value=set()))
    async with mk() as s, realdb.control_sessionmaker()() as ctrl:
        with unseen, pytest.raises(HTTPException) as raced:
            await flip_purchase_order(po_id=po_id, db=s, ctrl_db=ctrl, vu=vu, idempotency_key=None)
    assert raced.value.detail == _ALREADY_INVOICED

    # Belt-and-suspenders: no new invoice was minted for our vendor, and the
    # foreign row is untouched.
    async with mk() as s:
        mine = (
            (await s.execute(select(Invoice).where(Invoice.vendor_id == vendor_id))).scalars().all()
        )
        assert mine == []


@pytest.mark.asyncio
async def test_a_flip_whose_invoice_ap_moved_to_another_supplier_reads_as_invoiced(realdb):
    """AP corrects the vendor on a flipped invoice. The PO's marker is spent for
    good, so the flip can never mint again; the page went on offering "Create
    invoice" and every press answered 500."""
    org_id = realdb.info(TENANT).org_id
    mk = realdb.sessionmaker(TENANT)
    vendor_id, vu_id = await _seed_vendor_and_user(mk, org_id)
    other_vendor_id, _ = await _seed_vendor_and_user(mk, org_id, name="Other Supply")
    po_id, _ = await _seed_open_po(mk, org_id, vendor_id, prefix="PO-MOVED")

    async with _portal_client(realdb, vu_id, vendor_id) as client:
        first = await client.post(f"/api/portal/purchase-orders/{po_id}/flip")
        assert first.status_code == 202, first.text
        async with mk() as s:
            (await s.get(Invoice, uuid.UUID(first.json()["id"]))).vendor_id = other_vendor_id
            await s.commit()
        listed = (await client.get("/api/portal/purchase-orders")).json()["items"]
        again = await client.post(f"/api/portal/purchase-orders/{po_id}/flip")

    assert next(p for p in listed if p["id"] == str(po_id))["flip_verdict"] == _ALREADY_INVOICED
    assert again.status_code == 409, again.text
    assert again.json()["detail"] == _ALREADY_INVOICED


# ---------------------------------------------------------------------------
# Remittance
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "unpaid", ["pending", "pending_compliance", "processing", "failed", "cancelled", "voided"]
)
async def test_no_remittance_advice_for_a_payment_that_did_not_complete(realdb, unpaid):
    """The advice states an amount was paid on a date. It was rendered for a
    voided or failed payment too, so a supplier could hold our document saying
    they were paid money they never got."""
    org_id = realdb.info(TENANT).org_id
    mk = realdb.sessionmaker(TENANT)
    vendor_id, vu_id = await _seed_vendor_and_user(mk, org_id)
    inv_id, pay_id = uuid.uuid4(), uuid.uuid4()
    async with mk() as s:
        s.add(
            Invoice(
                id=inv_id,
                invoice_number="INV-UNPAID",
                vendor_name="Acme Supply",
                vendor_id=vendor_id,
                amount=Decimal("321.00"),
                currency="USD",
                status=InvoiceStatus.approved,
                organization_id=org_id,
            )
        )
        run = PaymentRun(organization_id=org_id, status="completed", total_amount=Decimal("321.00"))
        s.add(run)
        await s.flush()
        s.add(
            Payment(
                id=pay_id,
                payment_run_id=run.id,
                invoice_id=inv_id,
                amount=Decimal("321.00"),
                method="ach",
                status=unpaid,
            )
        )
        await s.commit()

    async with _portal_client(realdb, vu_id, vendor_id) as client:
        resp = await client.get(f"/api/portal/payments/{pay_id}/remittance")
    assert resp.status_code == 409, resp.headers.get("content-type")


@pytest.mark.asyncio
async def test_remittance_download_for_own_payment(realdb):
    org_id = realdb.info(TENANT).org_id
    mk = realdb.sessionmaker(TENANT)
    vendor_id, vu_id = await _seed_vendor_and_user(mk, org_id)
    inv_id = uuid.uuid4()
    pay_id = uuid.uuid4()
    async with mk() as s:
        s.add(
            Invoice(
                id=inv_id,
                invoice_number="INV-REM-1",
                vendor_name="Acme Supply",
                vendor_id=vendor_id,
                amount=Decimal("321.00"),
                currency="USD",
                status=InvoiceStatus.paid,
                organization_id=org_id,
            )
        )
        run = PaymentRun(organization_id=org_id, status="completed", total_amount=Decimal("321.00"))
        s.add(run)
        await s.flush()
        s.add(
            Payment(
                id=pay_id,
                payment_run_id=run.id,
                invoice_id=inv_id,
                amount=Decimal("321.00"),
                method="ach",
                status="completed",
                reference="REM-REF-1",
                completed_at=datetime.now(UTC),
            )
        )
        await s.commit()

    async with _portal_client(realdb, vu_id, vendor_id) as client:
        resp = await client.get(f"/api/portal/payments/{pay_id}/remittance")
    assert resp.status_code == 200, resp.text
    assert resp.headers["content-type"] == "application/pdf"
    assert resp.content[:4] == b"%PDF"


@pytest.mark.asyncio
async def test_remittance_filename_survives_quote_in_reference(realdb):
    """Issue #188: a payment `reference` (processor-supplied, not a validated
    identifier) carrying a `"` must not break the Content-Disposition
    header's quoted-string syntax."""
    org_id = realdb.info(TENANT).org_id
    mk = realdb.sessionmaker(TENANT)
    vendor_id, vu_id = await _seed_vendor_and_user(mk, org_id)
    inv_id = uuid.uuid4()
    pay_id = uuid.uuid4()
    async with mk() as s:
        s.add(
            Invoice(
                id=inv_id,
                invoice_number="INV-REM-2",
                vendor_name="Acme Supply",
                vendor_id=vendor_id,
                amount=Decimal("321.00"),
                currency="USD",
                status=InvoiceStatus.paid,
                organization_id=org_id,
            )
        )
        run = PaymentRun(organization_id=org_id, status="completed", total_amount=Decimal("321.00"))
        s.add(run)
        await s.flush()
        s.add(
            Payment(
                id=pay_id,
                payment_run_id=run.id,
                invoice_id=inv_id,
                amount=Decimal("321.00"),
                method="ach",
                status="completed",
                reference='REM-REF"2"',
                completed_at=datetime.now(UTC),
            )
        )
        await s.commit()

    async with _portal_client(realdb, vu_id, vendor_id) as client:
        resp = await client.get(f"/api/portal/payments/{pay_id}/remittance")
    assert resp.status_code == 200, resp.text
    disposition = resp.headers["content-disposition"]
    assert disposition.count('"') == 2
    assert "filename*=UTF-8''" in disposition


@pytest.mark.asyncio
async def test_remittance_foreign_payment_404(realdb):
    org_id = realdb.info(TENANT).org_id
    mk = realdb.sessionmaker(TENANT)
    vendor_id, vu_id = await _seed_vendor_and_user(mk, org_id)
    other_vendor_id, _ = await _seed_vendor_and_user(mk, org_id, name="Other Co")
    inv_id = uuid.uuid4()
    pay_id = uuid.uuid4()
    async with mk() as s:
        s.add(
            Invoice(
                id=inv_id,
                invoice_number="INV-OTHER",
                vendor_name="Other Co",
                vendor_id=other_vendor_id,
                amount=Decimal("50.00"),
                currency="USD",
                status=InvoiceStatus.paid,
                organization_id=org_id,
            )
        )
        await s.flush()
        s.add(
            Payment(
                id=pay_id,
                invoice_id=inv_id,
                amount=Decimal("50.00"),
                method="ach",
                status="completed",
                reference="FOREIGN",
            )
        )
        await s.commit()

    async with _portal_client(realdb, vu_id, vendor_id) as client:
        resp = await client.get(f"/api/portal/payments/{pay_id}/remittance")
    assert resp.status_code == 404


# ---------------------------------------------------------------------------
# Company self-service + change-request staging
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_company_patch_applies_contact_fields_live(realdb):
    org_id = realdb.info(TENANT).org_id
    mk = realdb.sessionmaker(TENANT)
    vendor_id, vu_id = await _seed_vendor_and_user(mk, org_id)
    async with _portal_client(realdb, vu_id, vendor_id) as client:
        resp = await client.patch(
            "/api/portal/company",
            json={"phone": "555-0100", "address": "1 New St"},
        )
    assert resp.status_code == 200, resp.text
    async with mk() as s:
        v = (await s.execute(select(Vendor).where(Vendor.id == vendor_id))).scalar_one()
        assert v.phone == "555-0100"
        assert v.address == "1 New St"


@pytest.mark.asyncio
async def test_company_patch_audit_names_only_the_contact_fields_that_changed(realdb):
    """The portal form resends phone, address and email together; the trail
    named all three on every save, so AP read a phone fix as an address change
    (#575). Field NAMES only — the address is PII — and a no-op save writes no
    row."""
    org_id = realdb.info(TENANT).org_id
    mk = realdb.sessionmaker(TENANT)
    vendor_id, vu_id = await _seed_vendor_and_user(mk, org_id)
    async with _portal_client(realdb, vu_id, vendor_id) as client:
        for body in (
            {"phone": "555-0100", "address": "1 Private Lane"},
            {"phone": "555-0199", "address": "1 Private Lane"},
            {"phone": "555-0199", "address": "1 Private Lane"},
        ):
            resp = await client.patch("/api/portal/company", json=body)
            assert resp.status_code == 200, resp.text

    async with mk() as s:
        rows = (
            (
                await s.execute(
                    select(AuditLog)
                    .where(
                        AuditLog.action == "vendor.contact_updated_by_vendor",
                        AuditLog.entity_id == vendor_id,
                    )
                    .order_by(AuditLog.created_at)
                )
            )
            .scalars()
            .all()
        )
    assert [r.details["fields"] for r in rows] == [["address", "phone"], ["phone"]]
    assert "Private Lane" not in repr([r.details for r in rows])


# ---------------------------------------------------------------------------
# Contact email: staged for AP approval, never applied live
# ---------------------------------------------------------------------------
#
# The vendor's contact email receives the one-time virtual-card reveal link, so
# a compromised portal login re-pointing it is the bank-redirect risk class: it
# stages an `email` VendorChangeRequest, the CURRENT address is told, and the
# audit trail carries domains only.


async def _set_vendor_email(mk, vendor_id, email):
    async with mk() as s:
        v = (await s.execute(select(Vendor).where(Vendor.id == vendor_id))).scalar_one()
        v.email = email
        await s.commit()


@pytest.fixture
def sent_notices(monkeypatch):
    """Every email the vendor notifier hands the adapter, as (to, subject, text)."""
    sent: list[tuple[str, str, str]] = []

    async def _capture(to, subject, body_text, body_html, *, event_type, brand=None):
        sent.append((to, subject, body_text + (body_html or "")))

    monkeypatch.setattr(
        "app.services.vendor_notifications._send_vendor_email_best_effort", _capture
    )
    return sent


@pytest.mark.asyncio
async def test_company_patch_stages_an_email_change_instead_of_applying_it(realdb, sent_notices):
    from app.services.post_commit import drain_post_commit

    org_id = realdb.info(TENANT).org_id
    mk = realdb.sessionmaker(TENANT)
    vendor_id, vu_id = await _seed_vendor_and_user(mk, org_id)
    await _set_vendor_email(mk, vendor_id, "billing@acme-supply.test")

    async with _portal_client(realdb, vu_id, vendor_id) as client:
        resp = await client.patch(
            "/api/portal/company",
            json={"email": "Takeover@Freemail.test", "phone": "555-0100"},
        )
    await drain_post_commit()
    assert resp.status_code == 200, resp.text
    body = resp.json()
    # The address in force is still the old one; the form is told it was staged.
    assert body["email"] == "billing@acme-supply.test"
    assert body["pending_email_change"] is True
    assert body["email_change_submitted"] is True
    # A pending email change does not take the bank / tax banner (or lock).
    assert body["pending_change"] is None

    async with mk() as s:
        v = (await s.execute(select(Vendor).where(Vendor.id == vendor_id))).scalar_one()
        assert v.email == "billing@acme-supply.test", "email must NOT apply live"
        assert v.phone == "555-0100", "the other contact fields still apply live"
        req = (
            await s.execute(
                select(VendorChangeRequest).where(VendorChangeRequest.vendor_id == vendor_id)
            )
        ).scalar_one()
        assert req.change_type == "email"
        assert req.status == "pending"
        # `from_email` pins the address replaced, for approval's staleness check.
        assert req.proposed_value == {
            "email": "takeover@freemail.test",
            "from_email": "billing@acme-supply.test",
        }
        assert req.requested_by_vendor_user_id == vu_id
        audit = (
            await s.execute(
                select(AuditLog).where(
                    AuditLog.action == "vendor.email_change_requested",
                    AuditLog.entity_id == vendor_id,
                )
            )
        ).scalar_one()
    assert audit.details["old_domain"] == "acme-supply.test"
    assert audit.details["new_domain"] == "freemail.test"
    assert audit.details["request_id"] == str(req.id)
    assert "billing@" not in repr(audit.details)
    assert "takeover@" not in repr(audit.details).lower()

    # The CURRENT address hears about it, and the mail never names the new one.
    assert [to for to, _subject, _text in sent_notices] == ["billing@acme-supply.test"]
    _to, subject, text = sent_notices[0]
    assert "freemail" not in (subject + text).lower()
    assert "takeover" not in (subject + text).lower()


@pytest.mark.asyncio
async def test_company_patch_resending_the_pending_email_is_a_no_op(realdb, sent_notices):
    """The form resends every field; a save after the request must neither
    stage a second request nor 409 on the same proposed address."""
    from app.services.post_commit import drain_post_commit

    org_id = realdb.info(TENANT).org_id
    mk = realdb.sessionmaker(TENANT)
    vendor_id, vu_id = await _seed_vendor_and_user(mk, org_id)
    await _set_vendor_email(mk, vendor_id, "billing@acme-supply.test")
    async with _portal_client(realdb, vu_id, vendor_id) as client:
        for phone in ("555-0100", "555-0101"):
            resp = await client.patch(
                "/api/portal/company", json={"email": "new@acme-supply.test", "phone": phone}
            )
            assert resp.status_code == 200, resp.text
        # And resending the address still in force stages nothing either.
        same = await client.patch("/api/portal/company", json={"email": "BILLING@acme-supply.test"})
        assert same.status_code == 200, same.text
        assert same.json()["email_change_submitted"] is False
    await drain_post_commit()

    async with mk() as s:
        n = (
            await s.execute(
                select(func.count())
                .select_from(VendorChangeRequest)
                .where(VendorChangeRequest.vendor_id == vendor_id)
            )
        ).scalar_one()
    assert n == 1
    assert len(sent_notices) == 1, "one request, one notice"


@pytest.mark.asyncio
async def test_company_patch_a_second_different_email_409s_and_applies_nothing(
    realdb, sent_notices
):
    from app.services.post_commit import drain_post_commit

    org_id = realdb.info(TENANT).org_id
    mk = realdb.sessionmaker(TENANT)
    vendor_id, vu_id = await _seed_vendor_and_user(mk, org_id)
    await _set_vendor_email(mk, vendor_id, "billing@acme-supply.test")
    async with _portal_client(realdb, vu_id, vendor_id) as client:
        first = await client.patch("/api/portal/company", json={"email": "a@acme-supply.test"})
        assert first.status_code == 200, first.text
        await drain_post_commit()
        second = await client.patch(
            "/api/portal/company", json={"email": "b@acme-supply.test", "phone": "555-0199"}
        )
    assert second.status_code == 409, second.text
    async with mk() as s:
        v = (await s.execute(select(Vendor).where(Vendor.id == vendor_id))).scalar_one()
        assert v.phone is None, "a refused save applies none of its fields"
        assert v.email == "billing@acme-supply.test"
    sent_notices.clear()  # the first, accepted request's notice
    await drain_post_commit()
    assert sent_notices == [], "a refused save mails nobody"


@pytest.mark.asyncio
async def test_company_patch_refuses_a_contact_email_on_the_erasure_domain(realdb, sent_notices):
    """``redacted.invalid`` is the erasure's own domain (decisions §839): a
    supplier cannot propose it. 400 as any non-address, nothing staged or
    applied, nobody mailed, and the value is not in the answer."""
    from app.services.post_commit import drain_post_commit

    org_id = realdb.info(TENANT).org_id
    mk = realdb.sessionmaker(TENANT)
    vendor_id, vu_id = await _seed_vendor_and_user(mk, org_id)
    await _set_vendor_email(mk, vendor_id, "billing@acme-supply.test")
    proposed = f"erased+{uuid.uuid4()}@Redacted.Invalid"
    async with _portal_client(realdb, vu_id, vendor_id) as client:
        resp = await client.patch(
            "/api/portal/company", json={"email": proposed, "phone": "555-0199"}
        )
    await drain_post_commit()
    assert resp.status_code == 400, resp.text
    assert resp.json()["detail"] == "email is not a valid email address"
    async with mk() as s:
        v = (await s.execute(select(Vendor).where(Vendor.id == vendor_id))).scalar_one()
        assert v.email == "billing@acme-supply.test"
        assert v.phone is None, "a refused save applies none of its fields"
        staged = (
            await s.execute(
                select(func.count())
                .select_from(VendorChangeRequest)
                .where(VendorChangeRequest.vendor_id == vendor_id)
            )
        ).scalar_one()
    assert staged == 0
    assert sent_notices == []


@pytest.mark.asyncio
async def test_the_notice_reaches_the_email_adapter_addressed_to_the_old_address(
    realdb, monkeypatch
):
    """The other notice tests stub the vendor sender; this one captures at the
    adapter, so the real recipient, subject and send path are exercised."""
    from app.services import email_adapters
    from app.services.post_commit import drain_post_commit

    sent = []

    class _Capture:
        async def send(self, message):
            sent.append(message)

    monkeypatch.setattr(email_adapters, "get_email_adapter", lambda *a, **k: _Capture())

    org_id = realdb.info(TENANT).org_id
    mk = realdb.sessionmaker(TENANT)
    vendor_id, vu_id = await _seed_vendor_and_user(mk, org_id)
    await _set_vendor_email(mk, vendor_id, "billing@acme-supply.test")
    async with _portal_client(realdb, vu_id, vendor_id) as client:
        resp = await client.patch("/api/portal/company", json={"email": "evil@freemail.test"})
    await drain_post_commit()
    assert resp.status_code == 200, resp.text

    assert [m.to for m in sent] == ["billing@acme-supply.test"]
    message = sent[0]
    assert "contact email was requested" in message.subject
    rendered = f"{message.subject}\n{message.body_text}\n{message.body_html or ''}".lower()
    assert "evil" not in rendered and "freemail" not in rendered


async def _add_portal_user(mk, vendor_id, email, locale):
    vu_id = uuid.uuid4()
    async with mk() as s:
        s.add(
            VendorUser(
                id=vu_id,
                vendor_id=vendor_id,
                email=email,
                full_name="Another Portal User",
                hashed_password="x",
                is_active=True,
                locale=locale,
            )
        )
        await s.commit()
    return vu_id


@pytest.mark.asyncio
async def test_the_notice_never_takes_the_requesters_locale(realdb, sent_notices):
    """The requester may be the compromised login, and its locale is theirs to
    set: a notice in their chosen language could be unreadable to the real
    owner. When the old address IS the requester's login, the notice is in
    English."""
    from app.services.post_commit import drain_post_commit

    org_id = realdb.info(TENANT).org_id
    mk = realdb.sessionmaker(TENANT)
    vendor_id, _seed_vu = await _seed_vendor_and_user(mk, org_id)
    requester = await _add_portal_user(mk, vendor_id, "owner@acme-supply.test", "ja")
    await _set_vendor_email(mk, vendor_id, "owner@acme-supply.test")
    async with _portal_client(realdb, requester, vendor_id) as client:
        resp = await client.patch("/api/portal/company", json={"email": "x@freemail.test"})
    await drain_post_commit()
    assert resp.status_code == 200, resp.text
    [(to, subject, _text)] = sent_notices
    assert to == "owner@acme-supply.test"
    assert "contact email was requested" in subject


@pytest.mark.asyncio
async def test_the_notice_takes_the_locale_of_another_portal_user_at_the_old_address(
    realdb, sent_notices
):
    from app.services.post_commit import drain_post_commit

    org_id = realdb.info(TENANT).org_id
    mk = realdb.sessionmaker(TENANT)
    vendor_id, requester = await _seed_vendor_and_user(mk, org_id)
    await _add_portal_user(mk, vendor_id, "owner@acme-supply.test", "de")
    await _set_vendor_email(mk, vendor_id, "owner@acme-supply.test")
    async with _portal_client(realdb, requester, vendor_id) as client:
        resp = await client.patch("/api/portal/company", json={"email": "x@freemail.test"})
    await drain_post_commit()
    assert resp.status_code == 200, resp.text
    [(_to, subject, _text)] = sent_notices
    assert "Lieferanten-Kontakt-E-Mail" in subject


@pytest.mark.asyncio
async def test_company_patch_refuses_a_malformed_email_without_echoing_it(realdb):
    org_id = realdb.info(TENANT).org_id
    mk = realdb.sessionmaker(TENANT)
    vendor_id, vu_id = await _seed_vendor_and_user(mk, org_id)
    async with _portal_client(realdb, vu_id, vendor_id) as client:
        resp = await client.patch("/api/portal/company", json={"email": "not-an-address"})
    assert resp.status_code == 400, resp.text
    assert "not-an-address" not in resp.text
    async with mk() as s:
        n = (
            await s.execute(
                select(func.count())
                .select_from(VendorChangeRequest)
                .where(VendorChangeRequest.vendor_id == vendor_id)
            )
        ).scalar_one()
    assert n == 0


@pytest.mark.asyncio
async def test_company_patch_email_on_a_vendor_with_none_stages_and_mails_nobody(
    realdb, sent_notices
):
    """Setting the first contact address is staged too (it is where the next
    card link goes); with no current address there is no one to notify."""
    from app.services.post_commit import drain_post_commit

    org_id = realdb.info(TENANT).org_id
    mk = realdb.sessionmaker(TENANT)
    vendor_id, vu_id = await _seed_vendor_and_user(mk, org_id)
    async with _portal_client(realdb, vu_id, vendor_id) as client:
        resp = await client.patch("/api/portal/company", json={"email": "ap@acme-supply.test"})
    await drain_post_commit()
    assert resp.status_code == 200, resp.text
    assert resp.json()["email"] is None
    assert resp.json()["pending_email_change"] is True
    assert sent_notices == []


_US_BANK = {"country": "US", "routing_number": "021000021", "account_number": "12345678"}


@pytest.mark.asyncio
async def test_bank_change_stages_and_does_not_mutate_vendor(realdb):
    """The fraud control: a bank change creates a PENDING row and leaves
    `Vendor.bank_details` untouched."""
    org_id = realdb.info(TENANT).org_id
    mk = realdb.sessionmaker(TENANT)
    vendor_id, vu_id = await _seed_vendor_and_user(mk, org_id)
    async with _portal_client(realdb, vu_id, vendor_id) as client:
        resp = await client.post(
            "/api/portal/company/bank-change",
            json={
                "bank_details": {
                    "country": "GB",
                    "sort_code": "200000",
                    "account_number": "12345678",
                    "bank_name": "New Bank",
                }
            },
        )
    assert resp.status_code == 202, resp.text
    body = resp.json()
    assert body["change_type"] == "bank_details"
    assert body["status"] == "pending"

    async with mk() as s:
        v = (await s.execute(select(Vendor).where(Vendor.id == vendor_id))).scalar_one()
        assert v.bank_details is None  # NOT applied
        req = (
            await s.execute(
                select(VendorChangeRequest).where(VendorChangeRequest.vendor_id == vendor_id)
            )
        ).scalar_one()
        assert req.status == "pending"
        assert req.proposed_value["bank_details"]["account_number"] == "12345678"


@pytest.mark.asyncio
async def test_bank_change_rejects_a_malformed_routing_number(realdb):
    """Same structural gate as the AP-initiated staging path — a vendor
    self-service submission is exactly as unvalidated otherwise.

    400, not 422: the check moved out of the Pydantic field validator, whose
    422 body echoed the submitted `bank_details` (account number included)."""
    org_id = realdb.info(TENANT).org_id
    mk = realdb.sessionmaker(TENANT)
    vendor_id, vu_id = await _seed_vendor_and_user(mk, org_id)
    async with _portal_client(realdb, vu_id, vendor_id) as client:
        resp = await client.post(
            "/api/portal/company/bank-change",
            json={
                "bank_details": {
                    "country": "US",
                    "routing_number": "021000020",
                    "account_number": "12345678",
                }
            },
        )
    assert resp.status_code == 400, resp.text
    detail = resp.json()["detail"]
    assert detail["code"] == "bank_details_invalid"
    assert detail["params"]["fields"] == {"routing_number": "invalid"}

    async with mk() as s:
        rows = (
            (
                await s.execute(
                    select(VendorChangeRequest).where(VendorChangeRequest.vendor_id == vendor_id)
                )
            )
            .scalars()
            .all()
        )
    assert rows == []


@pytest.mark.asyncio
async def test_bank_change_rejects_a_malformed_sort_code(realdb):
    """UK equivalent of the routing-number check — a vendor self-service
    submission with a bad sort code is rejected before staging, same as a
    bad ABA routing number."""
    org_id = realdb.info(TENANT).org_id
    mk = realdb.sessionmaker(TENANT)
    vendor_id, vu_id = await _seed_vendor_and_user(mk, org_id)
    async with _portal_client(realdb, vu_id, vendor_id) as client:
        resp = await client.post(
            "/api/portal/company/bank-change",
            json={
                "bank_details": {
                    "country": "GB",
                    "sort_code": "1234567",
                    "account_number": "12345678",
                }
            },
        )
    assert resp.status_code == 400, resp.text

    async with mk() as s:
        rows = (
            (
                await s.execute(
                    select(VendorChangeRequest).where(VendorChangeRequest.vendor_id == vendor_id)
                )
            )
            .scalars()
            .all()
        )
    assert rows == []


@pytest.mark.asyncio
async def test_bank_change_accepts_a_valid_sort_code(realdb):
    """A well-formed bare-digit sort code stages cleanly."""
    org_id = realdb.info(TENANT).org_id
    mk = realdb.sessionmaker(TENANT)
    vendor_id, vu_id = await _seed_vendor_and_user(mk, org_id)
    async with _portal_client(realdb, vu_id, vendor_id) as client:
        resp = await client.post(
            "/api/portal/company/bank-change",
            json={
                "bank_details": {
                    "country": "GB",
                    "sort_code": "200000",
                    "account_number": "12345678",
                }
            },
        )
    assert resp.status_code == 202, resp.text


@pytest.mark.asyncio
async def test_tax_id_change_stages_and_does_not_mutate_vendor(realdb):
    org_id = realdb.info(TENANT).org_id
    mk = realdb.sessionmaker(TENANT)
    vendor_id, vu_id = await _seed_vendor_and_user(mk, org_id)
    async with _portal_client(realdb, vu_id, vendor_id) as client:
        resp = await client.post("/api/portal/company/tax-id-change", json={"tax_id": "98-7654321"})
    assert resp.status_code == 202, resp.text

    async with mk() as s:
        v = (await s.execute(select(Vendor).where(Vendor.id == vendor_id))).scalar_one()
        assert v.tax_id is None  # NOT applied


async def _tax_id_requests(mk, vendor_id) -> list[VendorChangeRequest]:
    async with mk() as s:
        return list(
            (
                await s.execute(
                    select(VendorChangeRequest).where(
                        VendorChangeRequest.vendor_id == vendor_id,
                        VendorChangeRequest.change_type == "tax_id",
                    )
                )
            ).scalars()
        )


@pytest.mark.asyncio
async def test_tax_id_change_refuses_an_edited_mask_and_stages_nothing(realdb):
    """A mask that is not the TIN on file names no TIN. It used to be staged
    as-is, and approving it wrote `***0000` onto the vendor and into the 1099
    e-file. It is the coded 422 `tax_id_masked` now, and nothing is staged."""
    org_id = realdb.info(TENANT).org_id
    mk = realdb.sessionmaker(TENANT)
    vendor_id, vu_id = await _seed_vendor_and_user(mk, org_id)
    async with mk() as s:
        (await s.get(Vendor, vendor_id)).tax_id = "12-3456789"
        await s.commit()
    async with _portal_client(realdb, vu_id, vendor_id) as client:
        resp = await client.post("/api/portal/company/tax-id-change", json={"tax_id": "***0000"})
    assert resp.status_code == 422, resp.text
    assert resp.json()["detail"]["code"] == "tax_id_masked"
    assert await _tax_id_requests(mk, vendor_id) == []


@pytest.mark.asyncio
async def test_tax_id_change_echoing_the_mask_on_file_stages_nothing(realdb):
    """The exact mask of the TIN on file asks for no change: 204, no request."""
    org_id = realdb.info(TENANT).org_id
    mk = realdb.sessionmaker(TENANT)
    vendor_id, vu_id = await _seed_vendor_and_user(mk, org_id)
    async with mk() as s:
        (await s.get(Vendor, vendor_id)).tax_id = "12-3456789"
        await s.commit()
    async with _portal_client(realdb, vu_id, vendor_id) as client:
        resp = await client.post("/api/portal/company/tax-id-change", json={"tax_id": "***6789"})
    assert resp.status_code == 204, resp.text
    assert await _tax_id_requests(mk, vendor_id) == []


@pytest.mark.asyncio
async def test_duplicate_pending_bank_change_409(realdb):
    org_id = realdb.info(TENANT).org_id
    mk = realdb.sessionmaker(TENANT)
    vendor_id, vu_id = await _seed_vendor_and_user(mk, org_id)
    async with _portal_client(realdb, vu_id, vendor_id) as client:
        first = await client.post(
            "/api/portal/company/bank-change",
            json={"bank_details": {**_US_BANK, "account_number": "1111"}},
        )
        second = await client.post(
            "/api/portal/company/bank-change",
            json={"bank_details": {**_US_BANK, "account_number": "2222"}},
        )
    assert first.status_code == 202
    assert second.status_code == 409


async def _wait_for_lock_waiter_or_done(mk, task: asyncio.Task, *, timeout: float = 15.0) -> bool:
    """True once Postgres reports another backend in this database waiting on
    a lock; False as soon as ``task`` finishes without ever having waited (a
    racer that never queued) or after ``timeout``. Asked of
    `pg_stat_activity` from an independent session — the real signal, never a
    sleep — as `test_discounts_api` does."""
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


@pytest.mark.parametrize(
    ("route", "payloads"),
    [
        (
            "request_bank_change",
            (
                {"bank_details": {**_US_BANK, "account_number": "1111"}},
                {"bank_details": {**_US_BANK, "account_number": "2222"}},
            ),
        ),
        ("request_tax_id_change", ({"tax_id": "11-1111111"}, {"tax_id": "22-2222222"})),
    ],
    ids=["bank", "tax-id"],
)
@pytest.mark.asyncio
async def test_concurrent_change_requests_leave_one_pending(realdb, route, payloads):
    """Two concurrent submissions of the same change type: one stages, the
    other is the dedupe's 409, and exactly one request is pending.

    Before the vendor row lock in `_stage_change`, the dedupe was a plain
    read-then-insert: the second request read "nothing pending" while the first
    was still uncommitted, and both inserted — two competing bank redirects in
    AP's queue, and every later staging 500'd on the dedupe's
    `scalar_one_or_none`. The first racer is parked inside its audit write
    (after its insert, before its commit); the second must then WAIT ON A LOCK.
    """
    from fastapi import HTTPException

    from app.api import portal as portal_api
    from app.schemas.portal import PortalBankChangeRequest, PortalTaxIdChangeRequest

    org_id = realdb.info(TENANT).org_id
    mk = realdb.sessionmaker(TENANT)
    vendor_id, vu_id = await _seed_vendor_and_user(mk, org_id)
    body_cls = (
        PortalBankChangeRequest if route == "request_bank_change" else PortalTaxIdChangeRequest
    )
    handler = getattr(portal_api, route)

    real_dispatch = portal_api.dispatch_audit
    parked = asyncio.Event()
    release = asyncio.Event()
    calls = 0

    async def _gated_dispatch(db, **kwargs):
        nonlocal calls
        calls += 1
        if calls == 1:
            parked.set()
            await release.wait()
        return await real_dispatch(db, **kwargs)

    async def _submit(payload: dict):
        async with mk() as db:
            vu = (await db.execute(select(VendorUser).where(VendorUser.id == vu_id))).scalar_one()
            try:
                return ("ok", await handler(body=body_cls(**payload), db=db, vu=vu))
            except HTTPException as exc:
                await db.rollback()
                return ("http", exc.status_code, exc.detail)

    with patch.object(portal_api, "dispatch_audit", _gated_dispatch):
        first_task = asyncio.create_task(_submit(payloads[0]))
        second_task = None
        try:
            await asyncio.wait_for(parked.wait(), timeout=15)
            second_task = asyncio.create_task(_submit(payloads[1]))
            second_queued = await _wait_for_lock_waiter_or_done(mk, second_task)
        finally:
            # Never leave the first racer parked mid-transaction: the harness's
            # per-test TRUNCATE would queue behind it forever.
            release.set()
            results = await asyncio.gather(*[t for t in (first_task, second_task) if t is not None])

    async with mk() as s:
        pending = (
            await s.execute(
                select(func.count())
                .select_from(VendorChangeRequest)
                .where(
                    VendorChangeRequest.vendor_id == vendor_id,
                    VendorChangeRequest.status == "pending",
                )
            )
        ).scalar_one()
    assert pending == 1, results
    assert second_queued, "the second request did not wait on the vendor's row lock"
    assert results[0][0] == "ok", results[0]
    assert results[1] == ("http", 409, "A change of this type is already pending AP review.")


_AP_BANK_PENDING_DETAIL = "A bank-details change is already pending approval for this vendor."
_PORTAL_PENDING_DETAIL = "A change of this type is already pending AP review."


@pytest.mark.parametrize("parked_side", ["portal", "ap"])
@pytest.mark.asyncio
async def test_portal_and_ap_bank_changes_serialize_on_the_vendor_lock(realdb, parked_side):
    """A supplier's portal bank-change request and an AP proposal
    (`api/vendors._stage_ap_bank_change`) for the same vendor, concurrently.
    Whichever stages first is parked inside its audit write (after its insert,
    before its commit); the other must wait on the vendor row lock and then
    answer its own clean 409, leaving exactly one pending `bank_details`
    request. Without the waiting side's lock it reads "nothing pending" and
    inserts, and the second pending row is then refused only at the partial
    unique index (migration 0160) as an integrity error, not a 409.
    """
    from types import SimpleNamespace

    from fastapi import HTTPException

    from app.api import portal as portal_api
    from app.api import vendors as vendors_api
    from app.schemas.portal import PortalBankChangeRequest

    org_id = realdb.info(TENANT).org_id
    mk = realdb.sessionmaker(TENANT)
    vendor_id, vu_id = await _seed_vendor_and_user(mk, org_id)
    ap_user = SimpleNamespace(id=uuid.uuid4())

    parked = asyncio.Event()
    release = asyncio.Event()

    def _gate(real):
        calls = 0

        async def _gated(db, **kwargs):
            nonlocal calls
            calls += 1
            if calls == 1:
                parked.set()
                await release.wait()
            return await real(db, **kwargs)

        return _gated

    async def _portal():
        async with mk() as db:
            vu = (await db.execute(select(VendorUser).where(VendorUser.id == vu_id))).scalar_one()
            try:
                body = PortalBankChangeRequest(bank_details={**_US_BANK, "account_number": "1111"})
                return ("ok", await portal_api.request_bank_change(body=body, db=db, vu=vu))
            except HTTPException as exc:
                await db.rollback()
                return ("http", exc.status_code, exc.detail)
            except IntegrityError:
                await db.rollback()
                return ("integrity",)

    async def _ap():
        async with mk() as db:
            vendor = (await db.execute(select(Vendor).where(Vendor.id == vendor_id))).scalar_one()
            try:
                req = await vendors_api._stage_ap_bank_change(
                    db,
                    vendor=vendor,
                    # A whole account: a lone account number is refused before
                    # the lock is reached (decisions §701).
                    incoming={"account_number": "2222", "routing_number": "021000021"},
                    user=ap_user,
                    org_id=org_id,
                )
                await db.commit()
                return ("ok", req.id)
            except HTTPException as exc:
                await db.rollback()
                return ("http", exc.status_code, exc.detail)
            except IntegrityError:
                await db.rollback()
                return ("integrity",)

    first, second = (_portal, _ap) if parked_side == "portal" else (_ap, _portal)
    parked_module = portal_api if parked_side == "portal" else vendors_api
    with patch.object(parked_module, "dispatch_audit", _gate(parked_module.dispatch_audit)):
        first_task = asyncio.create_task(first())
        second_task = None
        try:
            await asyncio.wait_for(parked.wait(), timeout=15)
            second_task = asyncio.create_task(second())
            second_queued = await _wait_for_lock_waiter_or_done(mk, second_task)
        finally:
            release.set()
            results = await asyncio.gather(*[t for t in (first_task, second_task) if t is not None])

    async with mk() as s:
        pending = (
            await s.execute(
                select(func.count())
                .select_from(VendorChangeRequest)
                .where(
                    VendorChangeRequest.vendor_id == vendor_id,
                    VendorChangeRequest.change_type == "bank_details",
                    VendorChangeRequest.status == "pending",
                )
            )
        ).scalar_one()
    assert pending == 1, results
    assert second_queued, "the second staging did not wait on a lock"
    assert results[0][0] == "ok", results[0]
    expected = _AP_BANK_PENDING_DETAIL if parked_side == "portal" else _PORTAL_PENDING_DETAIL
    assert results[1] == ("http", 409, expected)


@pytest.mark.asyncio
async def test_company_get_masks_bank_and_tax(realdb):
    org_id = realdb.info(TENANT).org_id
    mk = realdb.sessionmaker(TENANT)
    vendor_id, vu_id = await _seed_vendor_and_user(mk, org_id)
    async with mk() as s:
        v = (await s.execute(select(Vendor).where(Vendor.id == vendor_id))).scalar_one()
        v.tax_id = "12-3456789"
        v.bank_details = {"account_last4": "6789"}
        await s.commit()

    async with _portal_client(realdb, vu_id, vendor_id) as client:
        resp = await client.get("/api/portal/company")
    assert resp.status_code == 200
    body = resp.json()
    assert body["tax_id_last4"] == "6789"
    assert body["has_bank_details"] is True
    # The full tax id must never appear in the payload.
    assert "12-3456789" not in resp.text


@pytest.mark.asyncio
async def test_portal_bank_change_names_the_field_without_echoing_banking_data(realdb):
    """The 4xx must name the offending field and nothing else.

    This ran as a Pydantic `field_validator`, and FastAPI renders a
    ValidationError as a 422 whose body echoes the rejected `input` — here the
    whole `bank_details` dict, account number included. So "your routing number
    has a typo" answered with banking data. Invariant: PII/banking data stays
    out of logs and error bodies."""
    org_id = realdb.info(TENANT).org_id
    mk = realdb.sessionmaker(TENANT)
    vendor_id, vu_id = await _seed_vendor_and_user(mk, org_id, name="Routing Echo Co")

    async with _portal_client(realdb, vu_id, vendor_id) as client:
        resp = await client.post(
            "/api/portal/company/bank-change",
            json={
                "bank_details": {
                    "country": "US",
                    "account_number": "987654321098",
                    "routing_number": "123456789",  # fails the ABA checksum
                    "bank_name": "Test Bank",
                }
            },
        )
    assert resp.status_code == 400, resp.text
    body = resp.text
    assert "routing_number" in body
    assert "987654321098" not in body
    assert "123456789" not in body


@pytest.mark.asyncio
async def test_portal_bank_change_validates_the_wire_routing_number_too(realdb):
    """The portal path was narrower than the AP one: it checked only
    `routing_number`, so a malformed wire ABA reached staging unvalidated and
    failed only at approve. Both paths now share one helper."""
    org_id = realdb.info(TENANT).org_id
    mk = realdb.sessionmaker(TENANT)
    vendor_id, vu_id = await _seed_vendor_and_user(mk, org_id, name="Wire Echo Co")

    async with _portal_client(realdb, vu_id, vendor_id) as client:
        resp = await client.post(
            "/api/portal/company/bank-change",
            json={
                "bank_details": {
                    "country": "US",
                    "routing_number": "021000021",
                    "account_number": "987654321098",
                    "wire_routing_number": "123456789",  # fails the ABA checksum
                }
            },
        )
    assert resp.status_code == 400, resp.text
    assert "wire_routing_number" in resp.text
    assert "987654321098" not in resp.text


@pytest.mark.asyncio
async def test_po_flip_refuses_a_po_whose_total_the_erp_no_longer_vouches_for(realdb):
    """The flip bills `po.total`. A PO the ERP's last sync could not price
    (decisions §323) carries a figure nobody vouches for, so no invoice is
    minted at it — the supplier submits their own instead."""
    org_id = realdb.info(TENANT).org_id
    mk = realdb.sessionmaker(TENANT)
    vendor_id, vu_id = await _seed_vendor_and_user(mk, org_id)

    po_id = uuid.uuid4()
    async with mk() as s:
        s.add(
            PurchaseOrder(
                id=po_id,
                po_number="PO-FLIP-UNV",
                vendor_id=vendor_id,
                total=Decimal("100.00"),
                currency="USD",
                status="open",
                total_unverifiable_reason="unpriceable",
                organization_id=org_id,
            )
        )
        await s.commit()

    async with _portal_client(realdb, vu_id, vendor_id) as client:
        resp = await client.post(f"/api/portal/purchase-orders/{po_id}/flip")
    assert resp.status_code == 409, resp.text

    async with mk() as s:
        count = (
            await s.execute(
                select(func.count()).select_from(Invoice).where(Invoice.po_number == "PO-FLIP-UNV")
            )
        ).scalar_one()
    assert count == 0


@pytest.mark.asyncio
async def test_portal_hides_a_po_the_erp_has_not_issued(realdb):
    """A draft or unapproved ERP order (decisions §394) has not been sent to
    the supplier: the portal does not list, show or flip it, and the issued
    PO beside it is unaffected."""
    org_id = realdb.info(TENANT).org_id
    mk = realdb.sessionmaker(TENANT)
    vendor_id, vu_id = await _seed_vendor_and_user(mk, org_id)

    draft_id, issued_id = uuid.uuid4(), uuid.uuid4()
    async with mk() as s:
        for po_id, number, status in (
            (draft_id, "PO-PORTAL-DRAFT", UNISSUED_PO_STATUS),
            (issued_id, "PO-PORTAL-ISSUED", "open"),
        ):
            s.add(
                PurchaseOrder(
                    id=po_id,
                    po_number=number,
                    vendor_id=vendor_id,
                    total=Decimal("100.00"),
                    currency="USD",
                    status=status,
                    organization_id=org_id,
                )
            )
        await s.commit()

    async with _portal_client(realdb, vu_id, vendor_id) as client:
        listing = (await client.get("/api/portal/purchase-orders")).json()
        detail = await client.get(f"/api/portal/purchase-orders/{draft_id}")
        flip = await client.post(f"/api/portal/purchase-orders/{draft_id}/flip")
        issued = await client.get(f"/api/portal/purchase-orders/{issued_id}")

    ids = {p["id"] for p in listing["items"]}
    assert str(draft_id) not in ids and str(issued_id) in ids
    assert listing["total"] == len(listing["items"])
    assert detail.status_code == 404
    assert flip.status_code == 404
    assert issued.status_code == 200, issued.text
    async with mk() as s:
        count = (
            await s.execute(
                select(func.count())
                .select_from(Invoice)
                .where(Invoice.po_number == "PO-PORTAL-DRAFT")
            )
        ).scalar_one()
    assert count == 0


@pytest.mark.asyncio
async def test_portal_po_list_and_detail_withhold_a_total_the_erp_no_longer_vouches_for(realdb):
    """The supplier saw a marked PO's stale total as its own (decisions §323).
    List and detail now send `null` for the total and the line money, plus a
    `total_unverifiable` flag — never the buyer's internal reason code."""
    org_id = realdb.info(TENANT).org_id
    mk = realdb.sessionmaker(TENANT)
    vendor_id, vu_id = await _seed_vendor_and_user(mk, org_id)

    po_id = uuid.uuid4()
    async with mk() as s:
        s.add(
            PurchaseOrder(
                id=po_id,
                po_number="PO-PORTAL-UNV",
                vendor_id=vendor_id,
                total=Decimal("100.00"),
                currency="USD",
                status="open",
                total_unverifiable_reason="unpriceable",
                organization_id=org_id,
            )
        )
        s.add(
            POLineItem(
                po_id=po_id,
                description="Widget",
                quantity=Decimal("2"),
                unit_price=Decimal("50.00"),
                total=Decimal("100.00"),
            )
        )
        await s.commit()

    async with _portal_client(realdb, vu_id, vendor_id) as client:
        listed = (await client.get("/api/portal/purchase-orders")).json()["items"]
        detail = (await client.get(f"/api/portal/purchase-orders/{po_id}")).json()

    row = next(p for p in listed if p["id"] == str(po_id))
    for body in (row, detail):
        assert body["total"] is None
        assert body["total_unverifiable"] is True
        assert "total_unverifiable_reason" not in body
    line = detail["line_items"][0]
    assert line["unit_price"] is None and line["total"] is None
    assert Decimal(str(line["quantity"])) == Decimal("2")


@pytest.mark.asyncio
@pytest.mark.parametrize("dead_status", ["cancelled", "voided", "closed"])
async def test_po_flip_refuses_a_po_that_no_longer_commits_spend(realdb, dead_status):
    """A cancelled, voided or closed PO was offered "Create invoice" and the
    flip minted a payable from it. The flip now refuses with a coded 409, the
    list and detail carry the same refusal as `flip_verdict` (one gate, issue
    #575), and nothing is created. `closed` is refused although the matcher
    accepts it: a flip bills the whole total again (decisions §467)."""
    org_id = realdb.info(TENANT).org_id
    mk = realdb.sessionmaker(TENANT)
    vendor_id, vu_id = await _seed_vendor_and_user(mk, org_id)

    dead_id, open_id = uuid.uuid4(), uuid.uuid4()
    dead_number = f"PO-DEAD-{dead_status}-{dead_id.hex[:6]}"
    async with mk() as s:
        for po_id, number, po_status in (
            (dead_id, dead_number, dead_status),
            (open_id, f"PO-LIVE-{open_id.hex[:6]}", "open"),
        ):
            s.add(
                PurchaseOrder(
                    id=po_id,
                    po_number=number,
                    vendor_id=vendor_id,
                    total=Decimal("100.00"),
                    currency="USD",
                    status=po_status,
                    organization_id=org_id,
                )
            )
        await s.commit()

    async with _portal_client(realdb, vu_id, vendor_id) as client:
        listed = (await client.get("/api/portal/purchase-orders")).json()["items"]
        detail = (await client.get(f"/api/portal/purchase-orders/{dead_id}")).json()
        flip = await client.post(f"/api/portal/purchase-orders/{dead_id}/flip")

    expected = {
        "code": "po_not_invoiceable",
        "message": f"This purchase order is {dead_status} and can no longer be invoiced.",
        "params": {"status": dead_status},
    }
    assert flip.status_code == 409, flip.text
    assert flip.json()["detail"] == expected
    by_id = {p["id"]: p for p in listed}
    assert by_id[str(dead_id)]["flip_verdict"] == expected
    assert detail["flip_verdict"] == expected
    assert by_id[str(open_id)]["flip_verdict"] is None

    async with mk() as s:
        count = (
            await s.execute(
                select(func.count()).select_from(Invoice).where(Invoice.po_number == dead_number)
            )
        ).scalar_one()
    assert count == 0


@pytest.mark.asyncio
async def test_po_flip_replay_after_the_po_closed_returns_the_flipped_invoice(realdb):
    """The flip that billed a PO can be what closes it in the ERP. A retry of
    that flip is a replay, not a new bill: it still gets its invoice back
    rather than the dead-PO refusal."""
    org_id = realdb.info(TENANT).org_id
    mk = realdb.sessionmaker(TENANT)
    vendor_id, vu_id = await _seed_vendor_and_user(mk, org_id)

    po_id = uuid.uuid4()
    async with mk() as s:
        s.add(
            PurchaseOrder(
                id=po_id,
                po_number=f"PO-REPLAY-{po_id.hex[:6]}",
                vendor_id=vendor_id,
                total=Decimal("75.00"),
                currency="USD",
                status="open",
                organization_id=org_id,
            )
        )
        await s.commit()

    async with _portal_client(realdb, vu_id, vendor_id) as client:
        first = await client.post(f"/api/portal/purchase-orders/{po_id}/flip")
        assert first.status_code == 202, first.text
        async with mk() as s:
            po = (
                await s.execute(select(PurchaseOrder).where(PurchaseOrder.id == po_id))
            ).scalar_one()
            po.status = "closed"
            await s.commit()
        replay = await client.post(f"/api/portal/purchase-orders/{po_id}/flip")

    assert replay.status_code == 202, replay.text
    assert replay.json()["id"] == first.json()["id"]


@pytest.mark.asyncio
async def test_portal_po_flip_verdict_states_an_unvouched_total(realdb):
    """The unvouched-total 409 (decisions §323) is the same gate's second
    refusal, so its row carries it as `flip_verdict` too."""
    org_id = realdb.info(TENANT).org_id
    mk = realdb.sessionmaker(TENANT)
    vendor_id, vu_id = await _seed_vendor_and_user(mk, org_id)

    po_id = uuid.uuid4()
    async with mk() as s:
        s.add(
            PurchaseOrder(
                id=po_id,
                po_number=f"PO-UNV-V-{po_id.hex[:6]}",
                vendor_id=vendor_id,
                total=Decimal("100.00"),
                currency="USD",
                status="open",
                total_unverifiable_reason="unpriceable",
                organization_id=org_id,
            )
        )
        await s.commit()

    async with _portal_client(realdb, vu_id, vendor_id) as client:
        listed = (await client.get("/api/portal/purchase-orders")).json()["items"]
        flip = await client.post(f"/api/portal/purchase-orders/{po_id}/flip")

    row = next(p for p in listed if p["id"] == str(po_id))
    assert row["flip_verdict"]["code"] == "po_total_unverifiable"
    assert flip.status_code == 409
    # The endpoint's answer keeps its plain-string detail (clients read it as text).
    assert flip.json()["detail"] == row["flip_verdict"]["message"]


async def _seed_open_po(mk, org_id, vendor_id, *, prefix: str) -> tuple[uuid.UUID, str]:
    po_id = uuid.uuid4()
    number = f"{prefix}-{po_id.hex[:6]}"
    async with mk() as s:
        s.add(
            PurchaseOrder(
                id=po_id,
                po_number=number,
                vendor_id=vendor_id,
                total=Decimal("500.00"),
                currency="USD",
                status="open",
                organization_id=org_id,
            )
        )
        await s.commit()
    return po_id, number


async def _seed_citing_invoice(
    mk,
    org_id,
    vendor_id,
    *,
    po_number: str | None,
    status: InvoiceStatus = InvoiceStatus.ready_for_review,
    split_po_ids: list[str] | None = None,
) -> None:
    async with mk() as s:
        s.add(
            Invoice(
                invoice_number=f"INV-{uuid.uuid4().hex[:8]}",
                vendor_name="Acme",
                vendor_id=vendor_id,
                amount=Decimal("500.00"),
                currency="USD",
                status=status,
                po_number=po_number,
                split_po_ids=split_po_ids,
                organization_id=org_id,
            )
        )
        await s.commit()


async def _invoices_citing(mk, number: str) -> int:
    async with mk() as s:
        return (
            await s.execute(
                select(func.count()).select_from(Invoice).where(Invoice.po_number == number)
            )
        ).scalar_one()


_ALREADY_INVOICED = {
    "code": "po_already_invoiced",
    "message": "You have already invoiced this purchase order. "
    "Submit an invoice for any remaining amount instead.",
    "params": {},
}


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "live_status",
    [InvoiceStatus.ready_for_review, InvoiceStatus.approved, InvoiceStatus.paid],
)
async def test_po_flip_refuses_an_open_po_this_vendor_already_invoiced(realdb, live_status):
    """An open PO the supplier billed through a normal submit (or AP keyed)
    before the ERP closed it: the flip minted a SECOND invoice for the whole
    total, under an empty number the duplicate detector cannot match. It now
    refuses with a coded 409, the list and detail say so as `flip_verdict`,
    and nothing is created (decisions §468)."""
    org_id = realdb.info(TENANT).org_id
    mk = realdb.sessionmaker(TENANT)
    vendor_id, vu_id = await _seed_vendor_and_user(mk, org_id)
    po_id, number = await _seed_open_po(mk, org_id, vendor_id, prefix="PO-BILLED")
    await _seed_citing_invoice(mk, org_id, vendor_id, po_number=number, status=live_status)

    async with _portal_client(realdb, vu_id, vendor_id) as client:
        listed = (await client.get("/api/portal/purchase-orders")).json()["items"]
        detail = (await client.get(f"/api/portal/purchase-orders/{po_id}")).json()
        flip = await client.post(f"/api/portal/purchase-orders/{po_id}/flip")

    assert flip.status_code == 409, flip.text
    assert flip.json()["detail"] == _ALREADY_INVOICED
    row = next(p for p in listed if p["id"] == str(po_id))
    assert row["flip_verdict"] == _ALREADY_INVOICED
    assert detail["flip_verdict"] == _ALREADY_INVOICED
    assert await _invoices_citing(mk, number) == 1


@pytest.mark.asyncio
async def test_po_flip_refuses_a_po_billed_as_a_split_leg(realdb):
    """A multi-PO split cites its legs by id (`split_po_ids`), not by the
    combined number, so a leg it billed is already invoiced too."""
    org_id = realdb.info(TENANT).org_id
    mk = realdb.sessionmaker(TENANT)
    vendor_id, vu_id = await _seed_vendor_and_user(mk, org_id)
    po_id, number = await _seed_open_po(mk, org_id, vendor_id, prefix="PO-LEG")
    await _seed_citing_invoice(
        mk,
        org_id,
        vendor_id,
        po_number=f"{number},PO-OTHER",
        split_po_ids=[str(po_id), str(uuid.uuid4())],
    )

    async with _portal_client(realdb, vu_id, vendor_id) as client:
        flip = await client.post(f"/api/portal/purchase-orders/{po_id}/flip")

    assert flip.status_code == 409, flip.text
    assert flip.json()["detail"]["code"] == "po_already_invoiced"
    assert await _invoices_citing(mk, number) == 0


@pytest.mark.asyncio
async def test_po_flip_is_not_blocked_by_a_rejected_or_foreign_invoice(realdb):
    """A rejected invoice bills nothing, so the supplier told to re-bill can
    still flip. Another vendor's invoice citing the same number is not this
    supplier's billing, and the verdict must reveal nothing about it."""
    org_id = realdb.info(TENANT).org_id
    mk = realdb.sessionmaker(TENANT)
    vendor_id, vu_id = await _seed_vendor_and_user(mk, org_id)
    other_vendor_id, _ = await _seed_vendor_and_user(mk, org_id, name="Other Supply")
    po_id, number = await _seed_open_po(mk, org_id, vendor_id, prefix="PO-FREE")
    await _seed_citing_invoice(
        mk, org_id, vendor_id, po_number=number, status=InvoiceStatus.rejected
    )
    await _seed_citing_invoice(mk, org_id, other_vendor_id, po_number=number)

    async with _portal_client(realdb, vu_id, vendor_id) as client:
        listed = (await client.get("/api/portal/purchase-orders")).json()["items"]
        flip = await client.post(f"/api/portal/purchase-orders/{po_id}/flip")

    row = next(p for p in listed if p["id"] == str(po_id))
    assert row["flip_verdict"] is None
    assert flip.status_code == 202, flip.text


@pytest.mark.asyncio
async def test_a_flipped_po_reads_as_invoiced_but_its_replay_returns_the_invoice(realdb):
    """Once flipped, the PO's own invoice cites it: the row stops offering
    "Create invoice", yet a retry of that flip is still a replay that gets its
    invoice back rather than the already-invoiced refusal."""
    org_id = realdb.info(TENANT).org_id
    mk = realdb.sessionmaker(TENANT)
    vendor_id, vu_id = await _seed_vendor_and_user(mk, org_id)
    po_id, number = await _seed_open_po(mk, org_id, vendor_id, prefix="PO-SELF")

    async with _portal_client(realdb, vu_id, vendor_id) as client:
        first = await client.post(f"/api/portal/purchase-orders/{po_id}/flip")
        assert first.status_code == 202, first.text
        detail = (await client.get(f"/api/portal/purchase-orders/{po_id}")).json()
        replay = await client.post(f"/api/portal/purchase-orders/{po_id}/flip")

    assert detail["flip_verdict"] == _ALREADY_INVOICED
    assert replay.status_code == 202, replay.text
    assert replay.json()["id"] == first.json()["id"]
    assert await _invoices_citing(mk, number) == 1


async def _set_invoice_status(mk, invoice_id: str, status: InvoiceStatus) -> None:
    async with mk() as s:
        inv = await s.get(Invoice, uuid.UUID(invoice_id))
        inv.status = status
        await s.commit()


@pytest.mark.asyncio
async def test_a_rejected_flip_still_reads_as_invoiced_and_its_reopen_mints_nothing(realdb):
    """The PO's own flip, once rejected, still counts as invoiced (decisions
    §469). Its `po-flip:<po_id>` marker is unique in every status, so
    the endpoint replays the rejected invoice rather than mint a second, and
    the row must not offer a creation it never performs. A rejected flip is
    reopened instead, after which it is the one live bill on the PO."""
    org_id = realdb.info(TENANT).org_id
    mk = realdb.sessionmaker(TENANT)
    vendor_id, vu_id = await _seed_vendor_and_user(mk, org_id)
    po_id, number = await _seed_open_po(mk, org_id, vendor_id, prefix="PO-REJ")

    async with _portal_client(realdb, vu_id, vendor_id) as client:
        first = await client.post(f"/api/portal/purchase-orders/{po_id}/flip")
        assert first.status_code == 202, first.text
        flipped_id = first.json()["id"]

        await _set_invoice_status(mk, flipped_id, InvoiceStatus.rejected)
        rejected_detail = (await client.get(f"/api/portal/purchase-orders/{po_id}")).json()
        rejected_replay = await client.post(f"/api/portal/purchase-orders/{po_id}/flip")

        await _set_invoice_status(mk, flipped_id, InvoiceStatus.new)
        reopened_detail = (await client.get(f"/api/portal/purchase-orders/{po_id}")).json()
        reopened_replay = await client.post(f"/api/portal/purchase-orders/{po_id}/flip")

    assert rejected_detail["flip_verdict"] == _ALREADY_INVOICED
    assert rejected_replay.status_code == 202, rejected_replay.text
    assert rejected_replay.json()["id"] == flipped_id
    assert rejected_replay.json()["status"] == "rejected"
    assert reopened_detail["flip_verdict"] == _ALREADY_INVOICED
    assert reopened_replay.json()["id"] == flipped_id
    assert await _invoices_citing(mk, number) == 1


@pytest.mark.asyncio
async def test_a_rejected_flip_edited_to_cite_another_po_does_not_invoice_it(realdb):
    """A rejected flip counts as invoiced for its OWN PO only (its
    `po-flip:<po_id>` marker). Re-pointed at another PO's number while
    rejected, it bills nothing there, so that PO can still be flipped."""
    org_id = realdb.info(TENANT).org_id
    mk = realdb.sessionmaker(TENANT)
    vendor_id, vu_id = await _seed_vendor_and_user(mk, org_id)
    po_a, _ = await _seed_open_po(mk, org_id, vendor_id, prefix="PO-EDA")
    po_b, number_b = await _seed_open_po(mk, org_id, vendor_id, prefix="PO-EDB")

    async with _portal_client(realdb, vu_id, vendor_id) as client:
        first = await client.post(f"/api/portal/purchase-orders/{po_a}/flip")
        assert first.status_code == 202, first.text
        flipped_id = first.json()["id"]
        async with mk() as s:
            inv = await s.get(Invoice, uuid.UUID(flipped_id))
            inv.po_number = number_b
            inv.status = InvoiceStatus.rejected
            await s.commit()
        other_detail = (await client.get(f"/api/portal/purchase-orders/{po_b}")).json()

    assert other_detail["flip_verdict"] is None


# ---------- The bank form's fields follow the destination country ----------


async def _bank_change(realdb, mk, org_id, details: dict):
    vendor_id, vu_id = await _seed_vendor_and_user(mk, org_id)
    async with _portal_client(realdb, vu_id, vendor_id) as client:
        resp = await client.post("/api/portal/company/bank-change", json={"bank_details": details})
    return resp, vendor_id


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("details", "fields"),
    [
        # An account number with no routing number used to stage cleanly.
        ({"account_number": "12345678"}, {"country": "required"}),
        ({"country": "US", "account_number": "12345678"}, {"routing_number": "required"}),
        ({"country": "U1", "account_number": "1"}, {"country": "invalid"}),
        ({"country": "GB", "account_number": "12345678"}, {"sort_code": "required"}),
        (
            {"country": "GB", "sort_code": "200000", "account_number": "1234"},
            {"account_number": "invalid"},
        ),
        (
            {"country": "DE", "account_number": "12345678"},
            {"iban": "required", "swift_bic": "required"},
        ),
        (
            {"country": "DE", "iban": "DE89370400440532013001", "swift_bic": "DEUTDEFF"},
            {"iban": "invalid"},
        ),
        (
            {"country": "FR", "iban": "DE89370400440532013000", "swift_bic": "DEUTDEFF"},
            {"iban": "country_mismatch"},
        ),
        ({"country": "ZA", "account_number": "62000000000"}, {"swift_bic": "required"}),
    ],
)
async def test_bank_change_requires_the_fields_its_country_needs(realdb, details, fields):
    """Each failing field comes back coded, so the form shows it beside the
    field; no value is ever echoed, and nothing is staged."""
    org_id = realdb.info(TENANT).org_id
    mk = realdb.sessionmaker(TENANT)
    resp, vendor_id = await _bank_change(realdb, mk, org_id, details)
    assert resp.status_code == 400, resp.text
    detail = resp.json()["detail"]
    assert detail["code"] == "bank_details_invalid"
    assert detail["params"]["fields"] == fields
    for value in details.values():
        if len(value) > 3:
            assert value not in resp.text
    async with mk() as s:
        count = (
            await s.execute(
                select(func.count())
                .select_from(VendorChangeRequest)
                .where(VendorChangeRequest.vendor_id == vendor_id)
            )
        ).scalar_one()
    assert count == 0


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "details",
    [
        {"country": "us", "routing_number": "021000021", "account_number": "1234 5678"},
        {"country": "DE", "iban": "de89 3704 0044 0532 0130 00", "swift_bic": "deutdeff"},
        {"country": "ZA", "swift_bic": "SBZAZAJJ", "account_number": "62000000000"},
    ],
)
async def test_bank_change_stages_a_complete_change_normalized(realdb, details):
    org_id = realdb.info(TENANT).org_id
    mk = realdb.sessionmaker(TENANT)
    resp, vendor_id = await _bank_change(
        realdb, mk, org_id, {**details, "counterparty_id": "cp_attacker"}
    )
    assert resp.status_code == 202, resp.text
    async with mk() as s:
        req = (
            await s.execute(
                select(VendorChangeRequest).where(VendorChangeRequest.vendor_id == vendor_id)
            )
        ).scalar_one()
    staged = req.proposed_value["bank_details"]
    assert staged["country"] == details["country"].upper()
    # A key the supplier may not set never reaches AP review.
    assert "counterparty_id" not in staged
    if "iban" in details:
        assert staged["iban"] == "DE89370400440532013000"
        assert staged["swift_bic"] == "DEUTDEFF"


# ---------- "When will I be paid?" ----------


@pytest.mark.asyncio
async def test_expected_payment_date_follows_the_schedule_then_the_due_date(realdb):
    """An approved, unpaid invoice carries the date its current payment
    schedule names, else its due date; one not yet approved, or paid, carries
    none. An unsettled payment carries the same date; a settled one none."""
    from datetime import date

    from app.models.payment import PaymentSchedule

    org_id = realdb.info(TENANT).org_id
    mk = realdb.sessionmaker(TENANT)
    vendor_id, vu_id = await _seed_vendor_and_user(mk, org_id)

    def _inv(number, status, due):
        return Invoice(
            id=uuid.uuid4(),
            organization_id=org_id,
            vendor_id=vendor_id,
            vendor_name="Acme Supply",
            invoice_number=number,
            amount=Decimal("100.00"),
            currency="USD",
            status=status,
            due_date=due,
        )

    scheduled = _inv("EXP-SCHED", InvoiceStatus.payment_scheduled, date(2030, 1, 31))
    approved = _inv("EXP-DUE", InvoiceStatus.approved, date(2030, 2, 28))
    review = _inv("EXP-REVIEW", InvoiceStatus.ready_for_review, date(2030, 3, 31))
    paid = _inv("EXP-PAID", InvoiceStatus.paid, date(2030, 4, 30))
    async with mk() as s:
        s.add_all([scheduled, approved, review, paid])
        await s.flush()
        s.add(PaymentSchedule(invoice_id=scheduled.id, due_date=date(2030, 1, 15)))
        s.add(
            Payment(
                invoice_id=scheduled.id,
                amount=Decimal("100.00"),
                status="pending",
            )
        )
        s.add(
            Payment(
                invoice_id=paid.id,
                amount=Decimal("100.00"),
                status="completed",
            )
        )
        await s.commit()

    async with _portal_client(realdb, vu_id, vendor_id) as client:
        invoices = (await client.get("/api/portal/invoices?search=EXP-")).json()["items"]
        payments = (await client.get("/api/portal/payments?search=EXP-")).json()["items"]
        one = (await client.get(f"/api/portal/invoices/{scheduled.id}")).json()

    by_number = {i["invoice_number"]: i["expected_payment_date"] for i in invoices}
    assert by_number == {
        "EXP-SCHED": "2030-01-15",
        "EXP-DUE": "2030-02-28",
        "EXP-REVIEW": None,
        "EXP-PAID": None,
    }
    assert one["expected_payment_date"] == "2030-01-15"
    by_payment = {p["invoice_number"]: p["expected_payment_date"] for p in payments}
    assert by_payment == {"EXP-SCHED": "2030-01-15", "EXP-PAID": None}


@pytest.mark.asyncio
async def test_change_requests_carry_the_outcome_and_supplier_message_only(realdb):
    """The Company page reads the latest request's status and the reviewer's
    supplier message from here; never who reviewed it, and never the internal
    review note (decisions §671)."""
    org_id = realdb.info(TENANT).org_id
    mk = realdb.sessionmaker(TENANT)
    vendor_id, vu_id = await _seed_vendor_and_user(mk, org_id)
    async with mk() as s:
        s.add(
            VendorChangeRequest(
                vendor_id=vendor_id,
                organization_id=org_id,
                requested_by_vendor_user_id=vu_id,
                change_type="bank_details",
                status="rejected",
                proposed_value={"bank_details": {"account_number": "12345678"}},
                reviewed_by_user_id=uuid.uuid4(),
                reviewed_at=datetime.now(UTC),
                review_note="Phone number on the letter did not match; suspect BEC.",
                supplier_message="Send a bank letter.",
            )
        )
        await s.commit()
    async with _portal_client(realdb, vu_id, vendor_id) as client:
        resp = await client.get("/api/portal/company/change-requests")
    assert resp.status_code == 200, resp.text
    [row] = resp.json()
    assert row["status"] == "rejected"
    assert row["supplier_message"] == "Send a bank letter."
    assert "review_note" not in row
    assert "suspect BEC" not in resp.text
    assert row["reviewed_at"] is not None
    assert "reviewed_by" not in str(row)
    assert "12345678" not in resp.text

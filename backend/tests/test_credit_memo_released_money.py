"""A credit cannot be applied once the invoice's money has been released, and
one supplier credit cannot be recorded twice (decisions §1026).

A credit works only by being subtracted when a payment is built or dispatched.
Applied after the payment left (or beside a spendable card minted at the full
figure) it reduces nothing, and an applied memo can never be voided or applied
again: the supplier's credit is lost while the invoice is paid in full.

Runs against the opt-in `realdb` fixture (skips without `pnpm db:up`).
"""

from __future__ import annotations

import asyncio
import uuid
from datetime import UTC, datetime
from decimal import Decimal

import pytest
from sqlalchemy import func, select, update

from app.models.credit_memo import CreditMemo
from app.models.invoice import Invoice, InvoiceStatus
from app.models.payment import Payment, PaymentRun
from app.models.vendor import Vendor
from app.models.virtual_card import VirtualCard

pytestmark = pytest.mark.asyncio

NOW = datetime(2026, 12, 1, 12, 0, tzinfo=UTC)


async def _seed(realdb, *, status=InvoiceStatus.payment_scheduled) -> tuple[str, str]:
    async with realdb.sessionmaker("a")() as s:
        vendor = Vendor(organization_id=realdb.info("a").org_id, name="Released Money Ltd")
        s.add(vendor)
        await s.flush()
        invoice = Invoice(
            organization_id=realdb.info("a").org_id,
            invoice_number=f"REL-{uuid.uuid4().hex[:8]}",
            vendor_name=vendor.name,
            vendor_id=vendor.id,
            amount=Decimal("1000.00"),
            currency="USD",
            status=status,
        )
        s.add(invoice)
        await s.commit()
        return str(vendor.id), str(invoice.id)


async def _add_payment(realdb, invoice_id: str, *, run_status: str | None = None, **values) -> None:
    async with realdb.sessionmaker("a")() as s:
        run_id = None
        if run_status is not None:
            run = PaymentRun(
                organization_id=realdb.info("a").org_id,
                status=run_status,
                total_amount=Decimal("1000.00"),
            )
            s.add(run)
            await s.flush()
            run_id = run.id
        s.add(
            Payment(
                invoice_id=uuid.UUID(invoice_id),
                payment_run_id=run_id,
                amount=Decimal("1000.00"),
                method="ach",
                correlation_id=uuid.uuid4(),
                **values,
            )
        )
        await s.commit()


async def _add_card(realdb, vendor_id: str, invoice_id: str, *, status: str) -> None:
    async with realdb.sessionmaker("a")() as s:
        s.add(
            VirtualCard(
                organization_id=realdb.info("a").org_id,
                invoice_id=uuid.UUID(invoice_id),
                vendor_id=uuid.UUID(vendor_id),
                card_provider="mock",
                provider_card_id=f"card_{uuid.uuid4().hex}",
                last_four="4242",
                amount_limit=Decimal("1000.00"),
                currency="USD",
                status=status,
            )
        )
        await s.commit()


def _memo(vendor_id: str, number: str = "CN-1", amount: str = "300.00", **extra) -> dict:
    return {"memo_number": number, "vendor_id": vendor_id, "amount": amount, **extra}


async def _three_doors(c, vendor_id: str, invoice_id: str):
    """What the picker lists, and what apply and a linked create answer."""
    memo = await c.post("/api/credit-memos", json=_memo(vendor_id, "CN-OPEN"))
    assert memo.status_code == 201, memo.text
    memo_id = memo.json()["id"]
    listed = await c.get(f"/api/credit-memos/{memo_id}/eligible-invoices")
    new_listed = await c.get("/api/credit-memos/eligible-invoices", params={"vendor_id": vendor_id})
    applied = await c.post(f"/api/credit-memos/{memo_id}/apply", json={"invoice_id": invoice_id})
    linked = await c.post(
        "/api/credit-memos", json=_memo(vendor_id, "CN-LINK", invoice_id=invoice_id)
    )
    offered = {i["id"] for r in (listed, new_listed) for i in r.json()["items"]}
    return offered, applied, linked


@pytest.mark.parametrize(
    ("run_status", "values"),
    [
        ("submitted", {"status": "processing", "submitted_at": NOW, "provider_payment_id": "p1"}),
        # Settled, the invoice not yet walked to `paid` by the ERP sync-back.
        ("completed", {"status": "completed", "submitted_at": NOW, "completed_at": NOW}),
        # The bank has the NACHA file; the payment row still reads `pending`.
        ("exported", {"status": "pending"}),
        # A dispatch that crashed after its stamp may have reached the processor.
        ("executing", {"status": "pending", "dispatch_attempted_at": NOW}),
    ],
    ids=["processing", "completed", "nacha-exported", "in-doubt"],
)
async def test_no_credit_lands_on_an_invoice_whose_payment_was_released(realdb, run_status, values):
    vendor_id, invoice_id = await _seed(realdb)
    await _add_payment(realdb, invoice_id, run_status=run_status, **values)
    async with realdb.client(key="a", role="admin") as c:
        offered, applied, linked = await _three_doors(c, vendor_id, invoice_id)
    for resp in (applied, linked):
        assert resp.status_code == 409, resp.text
        assert resp.json()["detail"]["code"] == "credit_memo_payment_released"
    assert invoice_id not in offered
    async with realdb.sessionmaker("a")() as s:
        # The credit is still there for the vendor's next invoice.
        assert (await s.execute(select(CreditMemo.status))).scalars().all() == ["open"]


@pytest.mark.parametrize(
    ("run_status", "values"),
    [
        ("draft", {"status": "pending"}),
        ("submitted", {"status": "pending_compliance"}),
        ("failed", {"status": "failed", "submitted_at": NOW, "provider_payment_id": "p2"}),
        ("completed", {"status": "voided", "submitted_at": NOW, "completed_at": NOW}),
    ],
    ids=["staged", "held", "failed", "voided"],
)
async def test_a_payment_that_released_nothing_leaves_the_invoice_creditable(
    realdb, run_status, values
):
    """Dispatch re-nets a staged or held payment (`net_amount_changed`, §202)."""
    vendor_id, invoice_id = await _seed(realdb, status=InvoiceStatus.approved)
    await _add_payment(realdb, invoice_id, run_status=run_status, **values)
    async with realdb.client(key="a", role="admin") as c:
        offered, applied, linked = await _three_doors(c, vendor_id, invoice_id)
    assert applied.status_code == 200, applied.text
    assert linked.status_code == 201, linked.text
    assert invoice_id in offered


@pytest.mark.parametrize("status", ["active", "charged"])
async def test_no_credit_lands_beside_a_live_card(realdb, status):
    vendor_id, invoice_id = await _seed(realdb, status=InvoiceStatus.approved)
    await _add_card(realdb, vendor_id, invoice_id, status=status)
    async with realdb.client(key="a", role="admin") as c:
        offered, applied, linked = await _three_doors(c, vendor_id, invoice_id)
    for resp in (applied, linked):
        assert resp.status_code == 409, resp.text
        assert resp.json()["detail"]["code"] == "credit_memo_live_card"
    assert invoice_id not in offered


async def test_a_cancelled_card_leaves_the_invoice_creditable(realdb):
    vendor_id, invoice_id = await _seed(realdb, status=InvoiceStatus.approved)
    await _add_card(realdb, vendor_id, invoice_id, status="cancelled")
    async with realdb.client(key="a", role="admin") as c:
        offered, applied, _ = await _three_doors(c, vendor_id, invoice_id)
    assert applied.status_code == 200, applied.text
    assert invoice_id in offered


# ---------------------------------------------------------------------------
# One supplier credit, recorded once
# ---------------------------------------------------------------------------


async def test_the_same_credit_cannot_reduce_an_invoice_twice(realdb):
    """A retried or double-clicked linked create took the credit off twice."""
    vendor_id, invoice_id = await _seed(realdb, status=InvoiceStatus.approved)
    async with realdb.client(key="a", role="admin") as c:
        body = _memo(vendor_id, "CN-77", invoice_id=invoice_id)
        first = await c.post("/api/credit-memos", json=body)
        again = await c.post("/api/credit-memos", json={**body, "memo_number": " cn-77 "})
    assert first.status_code == 201, first.text
    assert again.status_code == 409, again.text
    detail = again.json()["detail"]
    assert detail["code"] == "credit_memo_duplicate_number"
    assert detail["params"] == {"memo_number": "CN-77"}
    async with realdb.sessionmaker("a")() as s:
        total = (await s.execute(select(func.sum(CreditMemo.amount)))).scalar_one()
    assert total == Decimal("300.00")


async def test_two_concurrent_creates_of_one_credit_record_it_once(realdb):
    vendor_id, invoice_id = await _seed(realdb, status=InvoiceStatus.approved)
    async with realdb.client(key="a", role="admin") as c:
        answers = await asyncio.gather(
            *(c.post("/api/credit-memos", json=_memo(vendor_id, "CN-RACE")) for _ in range(4))
        )
    assert sorted(r.status_code for r in answers) == [201, 409, 409, 409]


async def test_an_edit_cannot_take_a_number_the_vendor_already_used(realdb):
    vendor_id, _ = await _seed(realdb)
    other_vendor, _ = await _seed(realdb)
    async with realdb.client(key="a", role="admin") as c:
        await c.post("/api/credit-memos", json=_memo(vendor_id, "CN-A"))
        second = (await c.post("/api/credit-memos", json=_memo(vendor_id, "CN-B"))).json()["id"]
        # Another vendor numbers its own credits.
        moved = await c.post("/api/credit-memos", json=_memo(other_vendor, "CN-A"))
        assert moved.status_code == 201, moved.text

        renumber = await c.patch(f"/api/credit-memos/{second}", json={"memo_number": "cn-a"})
        revendor = await c.patch(
            f"/api/credit-memos/{moved.json()['id']}", json={"vendor_id": vendor_id}
        )
        # Its own number is not a duplicate of itself.
        recase = await c.patch(f"/api/credit-memos/{second}", json={"memo_number": "cn-b"})
        # A credit note spread over two invoices: its number, another amount.
        part = await c.post("/api/credit-memos", json=_memo(vendor_id, "CN-A", "50.00"))
        assert part.status_code == 201, part.text
        reprice = await c.patch(f"/api/credit-memos/{part.json()['id']}", json={"amount": "300.00"})
    for resp in (renumber, revendor, reprice):
        assert resp.status_code == 409, resp.text
        assert resp.json()["detail"]["code"] == "credit_memo_duplicate_number"
    assert recase.status_code == 200, recase.text


async def test_a_void_memo_frees_its_number_and_an_old_duplicate_stays_editable(realdb):
    vendor_id, _ = await _seed(realdb)
    async with realdb.client(key="a", role="admin") as c:
        first = (await c.post("/api/credit-memos", json=_memo(vendor_id, "CN-V"))).json()["id"]
        assert (await c.post(f"/api/credit-memos/{first}/void")).status_code == 200
        again = await c.post("/api/credit-memos", json=_memo(vendor_id, "CN-V"))
        assert again.status_code == 201, again.text

        # Two live rows recorded before the rule: an edit that leaves what
        # identifies the credit alone is not judged, and telling them apart is.
        twin = (await c.post("/api/credit-memos", json=_memo(vendor_id, "CN-W"))).json()["id"]
        async with realdb.sessionmaker("a")() as s:
            await s.execute(
                update(CreditMemo)
                .where(CreditMemo.id == uuid.UUID(twin))
                .values(memo_number="CN-V")
            )
            await s.commit()
        edit = await c.patch(f"/api/credit-memos/{twin}", json={"reason": "Damaged"})
        renumbered = await c.patch(f"/api/credit-memos/{twin}", json={"memo_number": "CN-W"})
    assert renumbered.status_code == 200, renumbered.text
    assert edit.status_code == 200, edit.text

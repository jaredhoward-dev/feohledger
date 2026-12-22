"""Extraction REPLACES an invoice's line items — it never appends to them.

`POST /api/invoices/{id}/extract` is re-runnable on any `new` or `failed`
invoice, and `PUT /api/invoices/{id}/line-items` stays open until approval. So a
clerk can hand-key lines onto a manually-created (or extraction-disabled)
invoice and then hit "Extract" — the modal offers the button for exactly that
state. The insert loop in `services/extraction.run_extraction` used to `db.add`
the extracted lines with no delete, leaving BOTH sets on the row.

That is not a cosmetic duplication. Nothing recomputes the header `amount` from
the lines (deliberately — see `docs/line-total-reconciliation.md`), so the
doubled sum stops reconciling, `refresh_warnings` raises a `line_total_mismatch`
exception, and that type is in `PAYMENT_BLOCKING_EXCEPTION_TYPES`: the invoice
silently cannot enter a payment run. Any ERP push carries the duplicated lines
too.

The replace is guarded on a NON-EMPTY extraction: a run that found no lines is
not evidence there are none, and wiping a human's work on that basis would just
trade one data bug for another.

Runs against the opt-in `realdb` fixture (needs Postgres + MinIO).
"""

from __future__ import annotations

import io
from unittest.mock import patch

import pytest
from sqlalchemy import func, select

from app.models.invoice import Invoice, InvoiceLineItem

_HAND_KEYED = [
    {
        "description": "Hand-keyed A",
        "quantity": "1",
        "unit_price": "750.00",
        "total": "750.00",
    },
    {
        "description": "Hand-keyed B",
        "quantity": "1",
        "unit_price": "750.00",
        "total": "750.00",
    },
]

_MOCK_CONFIG = {"extraction": {"program_type": "byok", "provider": "mock"}}


async def _seed_invoice_with_hand_keyed_lines(realdb, *, number: str) -> str:
    """Manual invoice at `new`, with a file attached and two hand-keyed lines."""
    async with realdb.client(key="a", role="admin") as c:
        created = await c.post(
            "/api/invoices",
            json={
                "invoice_number": number,
                "vendor": "Line Replace Vendor",
                "amount": "1500.00",
                "currency": "USD",
            },
        )
        assert created.status_code == 201, created.text
        inv_id = created.json()["id"]

        attached = await c.post(
            f"/api/invoices/{inv_id}/file",
            files={"file": ("doc.pdf", io.BytesIO(b"%PDF-1.4 fixture"), "application/pdf")},
        )
        assert attached.status_code == 201, attached.text

        saved = await c.put(f"/api/invoices/{inv_id}/line-items", json=_HAND_KEYED)
        assert saved.status_code == 200, saved.text
    return inv_id


async def _line_items(mk, inv_id) -> list[InvoiceLineItem]:
    async with mk() as s:
        return list(
            (await s.execute(select(InvoiceLineItem).where(InvoiceLineItem.invoice_id == inv_id)))
            .scalars()
            .all()
        )


async def _run_extraction(mk, inv_id) -> None:
    from app.services.extraction import run_extraction

    async with mk() as s:
        inv = (await s.execute(select(Invoice).where(Invoice.id == inv_id))).scalar_one()
        await run_extraction(s, inv, org_settings=_MOCK_CONFIG)


@pytest.mark.asyncio
async def test_extraction_replaces_hand_keyed_line_items(realdb):
    mk = realdb.sessionmaker("a")
    inv_id = await _seed_invoice_with_hand_keyed_lines(realdb, number="LIREPL-1")

    await _run_extraction(mk, inv_id)

    rows = await _line_items(mk, inv_id)
    assert len(rows) == 1, "extraction must replace the invoice's line items, not append"
    assert rows[0].description == "Professional services"

    # And the surviving set reconciles with the header the payment run pays.
    async with mk() as s:
        summed = (
            await s.execute(
                select(func.sum(InvoiceLineItem.total)).where(InvoiceLineItem.invoice_id == inv_id)
            )
        ).scalar_one()
        inv = (await s.execute(select(Invoice).where(Invoice.id == inv_id))).scalar_one()
    assert summed == inv.amount


@pytest.mark.asyncio
async def test_extraction_with_no_line_items_keeps_the_hand_keyed_ones(realdb):
    """The guard: a run that extracted nothing must not delete a human's work."""
    from app.services.extraction_adapters.base import ExtractedField, ExtractionResult

    mk = realdb.sessionmaker("a")
    inv_id = await _seed_invoice_with_hand_keyed_lines(realdb, number="LIREPL-2")

    class _NoLinesAdapter:
        provider_name = "mock"

        async def extract(self, **_kwargs):
            return ExtractionResult(
                success=True,
                overall_confidence=0.9,
                vendor_name=ExtractedField("Line Replace Vendor", 0.9),
                invoice_number=ExtractedField("LIREPL-2", 0.9),
                amount=ExtractedField("1500.00", 0.9),
                line_items=[],
                provider="mock",
            )

    with patch(
        "app.services.extraction_adapters.get_extraction_adapter",
        return_value=_NoLinesAdapter(),
    ):
        await _run_extraction(mk, inv_id)

    rows = await _line_items(mk, inv_id)
    assert len(rows) == 2, "an empty extraction must not wipe hand-keyed line items"
    assert {r.description for r in rows} == {"Hand-keyed A", "Hand-keyed B"}


@pytest.mark.asyncio
async def test_a_re_read_that_re_codes_the_invoice_re_rounds_the_kept_lines(realdb):
    """A read that finds no lines keeps the hand-keyed ones; when it changes the
    invoice's currency, those lines (never loaded into the read's session) are
    put on the new grid too: a KWD 10.005 line must not stay 10.005 under USD
    (decisions §823)."""
    from decimal import Decimal

    from sqlalchemy import update

    from app.services.extraction_adapters.base import ExtractedField, ExtractionResult

    mk = realdb.sessionmaker("a")
    inv_id = await _seed_invoice_with_hand_keyed_lines(realdb, number="LIREPL-3")
    async with mk() as s:
        await s.execute(update(Invoice).where(Invoice.id == inv_id).values(currency="KWD"))
        await s.execute(
            update(InvoiceLineItem)
            .where(InvoiceLineItem.invoice_id == inv_id)
            .values(unit_price=Decimal("750.005"), total=Decimal("750.005"))
        )
        await s.commit()

    class _UsdNoLinesAdapter:
        provider_name = "mock"

        async def extract(self, **_kwargs):
            return ExtractionResult(
                success=True,
                overall_confidence=0.95,
                vendor_name=ExtractedField("Line Replace Vendor", 0.95),
                invoice_number=ExtractedField("LIREPL-3", 0.95),
                amount=ExtractedField("1500.01", 0.95),
                currency=ExtractedField("USD", 0.95),
                line_items=[],
                provider="mock",
            )

    with patch(
        "app.services.extraction_adapters.get_extraction_adapter",
        return_value=_UsdNoLinesAdapter(),
    ):
        await _run_extraction(mk, inv_id)

    async with mk() as s:
        inv = (await s.execute(select(Invoice).where(Invoice.id == inv_id))).scalar_one()
    assert inv.currency == "USD"
    rows = await _line_items(mk, inv_id)
    assert len(rows) == 2
    assert {(r.unit_price, r.total) for r in rows} == {(Decimal("750.01"), Decimal("750.01"))}


class _EuroDocumentAdapter:
    """A read of a different document: another currency, amount and lines. A
    test that must never reach the provider asserts ``calls`` stays 0."""

    provider_name = "mock"

    def __init__(self) -> None:
        self.calls = 0

    async def extract(self, **_kwargs):
        from app.services.extraction_adapters.base import (
            ExtractedField,
            ExtractedLineItem,
            ExtractionResult,
        )

        self.calls += 1
        return ExtractionResult(
            success=True,
            overall_confidence=0.95,
            vendor_name=ExtractedField("Line Replace Vendor", 0.95),
            invoice_number=ExtractedField("LIREPL-EUR", 0.95),
            amount=ExtractedField("999.00", 0.95),
            currency=ExtractedField("EUR", 0.95),
            line_items=[
                ExtractedLineItem(
                    description=ExtractedField("Euro line", 0.95),
                    quantity=ExtractedField("1", 0.95),
                    unit_price=ExtractedField("999.00", 0.95),
                    total=ExtractedField("999.00", 0.95),
                )
            ],
            provider="mock",
        )


@pytest.mark.parametrize("start", ["pending", "new"])
@pytest.mark.asyncio
async def test_an_invoice_with_a_voided_payment_is_not_read_again(realdb, start):
    """A voided payment keeps its row as the record of what was sent, so a
    read of the invoice it paid writes nothing: amount, currency and lines stay
    the paid ones, the provider is not called, and one audit row says why.
    From `pending` the invoice goes on to review, never left mid-read; a direct
    call on any other status keeps it (decisions §849, §853)."""
    from decimal import Decimal

    from sqlalchemy import update

    from app.models.invoice import InvoiceStatus
    from app.models.payment import Payment
    from app.models.workflow import AuditLog
    from app.services.extraction import run_extraction

    mk = realdb.sessionmaker("a")
    inv_id = await _seed_invoice_with_hand_keyed_lines(realdb, number=f"LIREPL-PAID-{start}")
    async with mk() as s:
        inv = await s.get(Invoice, inv_id)
        s.add(
            Payment(
                invoice_id=inv_id,
                entity_id=inv.entity_id,
                amount=Decimal("1500.00"),
                status="voided",
            )
        )
        await s.execute(
            update(Invoice).where(Invoice.id == inv_id).values(status=InvoiceStatus(start))
        )
        await s.commit()

    adapter = _EuroDocumentAdapter()
    async with mk() as s:
        inv = (await s.execute(select(Invoice).where(Invoice.id == inv_id))).scalar_one()
        with patch("app.services.extraction_adapters.get_extraction_adapter", return_value=adapter):
            await run_extraction(s, inv, org_settings=_MOCK_CONFIG)

    assert adapter.calls == 0, "no provider read is spent on an invoice that cannot take it"
    async with mk() as s:
        inv = (await s.execute(select(Invoice).where(Invoice.id == inv_id))).scalar_one()
        audit = (
            (
                await s.execute(
                    select(AuditLog)
                    .where(AuditLog.entity_id == inv_id)
                    .where(AuditLog.action == "invoice.extraction_skipped")
                )
            )
            .scalars()
            .all()
        )
    assert (inv.amount, inv.currency, inv.invoice_number) == (
        Decimal("1500.00"),
        "USD",
        "LIREPL-PAID-" + start,
    )
    rows = await _line_items(mk, inv_id)
    assert sorted((r.description, r.total) for r in rows) == [
        ("Hand-keyed A", Decimal("750.00")),
        ("Hand-keyed B", Decimal("750.00")),
    ]
    expected = "ready_for_review" if start == "pending" else "new"
    assert inv.status.value == expected
    assert len(audit) == 1
    assert audit[0].details["reason"] == "invoice_has_payment"


@pytest.mark.asyncio
async def test_the_same_read_without_a_payment_is_applied(realdb):
    """The control: the same document read onto the same invoice with no payment
    row replaces the figures, the currency and the lines."""
    from decimal import Decimal

    mk = realdb.sessionmaker("a")
    inv_id = await _seed_invoice_with_hand_keyed_lines(realdb, number="LIREPL-UNPAID")

    adapter = _EuroDocumentAdapter()
    with patch("app.services.extraction_adapters.get_extraction_adapter", return_value=adapter):
        await _run_extraction(mk, inv_id)

    assert adapter.calls == 1
    async with mk() as s:
        inv = (await s.execute(select(Invoice).where(Invoice.id == inv_id))).scalar_one()
    assert (inv.amount, inv.currency) == (Decimal("999.00"), "EUR")
    rows = await _line_items(mk, inv_id)
    assert [(r.description, r.total) for r in rows] == [("Euro line", Decimal("999.00"))]


@pytest.mark.asyncio
async def test_a_superseded_read_of_a_paid_invoice_does_nothing(realdb):
    """A worker whose read was superseded (the row re-entered `pending` for a
    newer read) finds the payment row too, but the decision is re-made under the
    row lock and this pass is no longer the read: no transition, no audit row,
    no provider call (decisions §853)."""
    from datetime import UTC, datetime, timedelta
    from decimal import Decimal

    from sqlalchemy import update

    from app.models.invoice import InvoiceStatus
    from app.models.payment import Payment
    from app.models.workflow import AuditLog
    from app.services.extraction import run_extraction

    mk = realdb.sessionmaker("a")
    inv_id = await _seed_invoice_with_hand_keyed_lines(realdb, number="LIREPL-PAID-STALE")
    first_entry = datetime(2026, 1, 1, tzinfo=UTC)
    async with mk() as s:
        inv = await s.get(Invoice, inv_id)
        s.add(
            Payment(
                invoice_id=inv_id,
                entity_id=inv.entity_id,
                amount=Decimal("1500.00"),
                status="voided",
            )
        )
        await s.execute(
            update(Invoice)
            .where(Invoice.id == inv_id)
            .values(status=InvoiceStatus.pending, pending_since=first_entry)
        )
        await s.commit()

    adapter = _EuroDocumentAdapter()
    async with mk() as s:
        stale = (await s.execute(select(Invoice).where(Invoice.id == inv_id))).scalar_one()
        # A newer read took the row over while this worker waited.
        async with mk() as other:
            await other.execute(
                update(Invoice)
                .where(Invoice.id == inv_id)
                .values(pending_since=first_entry + timedelta(minutes=5))
            )
            await other.commit()
        with patch("app.services.extraction_adapters.get_extraction_adapter", return_value=adapter):
            await run_extraction(s, stale, org_settings=_MOCK_CONFIG)

    assert adapter.calls == 0
    async with mk() as s:
        inv = (await s.execute(select(Invoice).where(Invoice.id == inv_id))).scalar_one()
        skipped = (
            (
                await s.execute(
                    select(AuditLog)
                    .where(AuditLog.entity_id == inv_id)
                    .where(AuditLog.action == "invoice.extraction_skipped")
                )
            )
            .scalars()
            .all()
        )
    assert inv.status is InvoiceStatus.pending, "a superseded pass never transitions"
    assert skipped == []


@pytest.mark.asyncio
async def test_a_payment_written_during_the_read_keeps_it_off_the_invoice(realdb):
    """No payment when the pass begins (a direct call on a `new` invoice), one
    written while the model reads: the check under the row lock before the
    read is applied finds it, so nothing the document says is written and one
    audit row says why (decisions §853)."""
    from decimal import Decimal

    from app.models.payment import Payment
    from app.models.workflow import AuditLog

    mk = realdb.sessionmaker("a")
    inv_id = await _seed_invoice_with_hand_keyed_lines(realdb, number="LIREPL-PAID-MIDREAD")

    class _PaidDuringTheRead(_EuroDocumentAdapter):
        async def extract(self, **kwargs):
            async with mk() as other:
                inv = await other.get(Invoice, inv_id)
                other.add(
                    Payment(
                        invoice_id=inv_id,
                        entity_id=inv.entity_id,
                        amount=Decimal("1500.00"),
                        status="voided",
                    )
                )
                await other.commit()
            return await super().extract(**kwargs)

    adapter = _PaidDuringTheRead()
    with patch("app.services.extraction_adapters.get_extraction_adapter", return_value=adapter):
        await _run_extraction(mk, inv_id)

    assert adapter.calls == 1
    async with mk() as s:
        inv = (await s.execute(select(Invoice).where(Invoice.id == inv_id))).scalar_one()
        skipped = (
            (
                await s.execute(
                    select(AuditLog)
                    .where(AuditLog.entity_id == inv_id)
                    .where(AuditLog.action == "invoice.extraction_skipped")
                )
            )
            .scalars()
            .all()
        )
    assert (inv.amount, inv.currency, inv.status.value) == (Decimal("1500.00"), "USD", "new")
    rows = await _line_items(mk, inv_id)
    assert sorted(r.description for r in rows) == ["Hand-keyed A", "Hand-keyed B"]
    assert len(skipped) == 1

"""An itemised delivery charge is not also stored as header shipping (issue #804).

The DB-free rule lives in `tests/test_extraction_self_correction.py`; this
pins its wiring: `run_extraction` applies it BEFORE the invoice row is written
and before the self-correction pass reads the result, so the sandbox bill that
reported "subtotal (695.00) + tax (0) + shipping (15.00) − discount (0) =
710.00, but total is 695.00" stores no shipping and carries no warning.

Runs against the opt-in `realdb` fixture (needs Postgres + MinIO).
"""

from __future__ import annotations

import io
from decimal import Decimal
from unittest.mock import patch

import pytest
from sqlalchemy import select

from app.models.invoice import Invoice

_MOCK_CONFIG = {"extraction": {"program_type": "byok", "provider": "mock"}}


def _f(value, confidence=0.95):
    from app.services.extraction_adapters.base import ExtractedField

    return ExtractedField(value, confidence)


def _line(n, description, qty, price, total):
    from app.services.extraction_adapters.base import ExtractedLineItem

    return ExtractedLineItem(
        line_number=n,
        description=_f(description),
        quantity=_f(qty),
        unit_price=_f(price),
        total=_f(total),
    )


class _DeliveryBillAdapter:
    provider_name = "mock"

    def __init__(self, shipping: str = "15.00"):
        self.shipping = shipping

    async def extract(self, **_kwargs):
        from app.services.extraction_adapters.base import ExtractionResult

        return ExtractionResult(
            success=True,
            overall_confidence=0.95,
            vendor_name=_f("Delivery Fee Vendor"),
            invoice_number=_f("DELIV-1"),
            amount=_f("695.00"),
            currency=_f("USD"),
            subtotal=_f("695.00"),
            tax_amount=_f("0"),
            discount_amount=_f("0"),
            shipping_amount=_f(self.shipping),
            line_items=[
                _line(1, "Pallet racking", "4", "120.00", "480.00"),
                _line(2, "Installation", "1", "200.00", "200.00"),
                _line(3, "Delivery fee", "1", "15.00", "15.00"),
            ],
            provider="mock",
        )


async def _seed_invoice(realdb, *, number: str) -> str:
    async with realdb.client(key="a", role="admin") as c:
        created = await c.post(
            "/api/invoices",
            json={
                "invoice_number": number,
                "vendor": "Delivery Fee Vendor",
                "amount": "695.00",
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
    return inv_id


async def _extract(mk, inv_id) -> Invoice:
    from app.services.extraction import run_extraction

    async with mk() as s:
        inv = (await s.execute(select(Invoice).where(Invoice.id == inv_id))).scalar_one()
        with patch(
            "app.services.extraction_adapters.get_extraction_adapter",
            return_value=_DeliveryBillAdapter(),
        ):
            await run_extraction(s, inv, org_settings=_MOCK_CONFIG)
    async with mk() as s:
        return (await s.execute(select(Invoice).where(Invoice.id == inv_id))).scalar_one()


def _warning_codes(inv: Invoice) -> set[str]:
    return {w.get("code") or w.get("type") for w in (inv.warnings or [])}


@pytest.mark.asyncio
async def test_an_itemised_delivery_fee_is_not_stored_as_shipping(realdb):
    mk = realdb.sessionmaker("a")
    inv_id = await _seed_invoice(realdb, number="DELIV-1")

    inv = await _extract(mk, inv_id)

    assert inv.amount == Decimal("695.00")
    assert inv.subtotal == Decimal("695.00")
    assert inv.shipping_amount == Decimal("0")
    codes = _warning_codes(inv)
    assert "self_correction_total_reconciliation" not in codes
    assert "line_total_mismatch" not in codes


@pytest.mark.asyncio
async def test_a_reread_clears_a_double_count_an_earlier_read_stored(realdb):
    """Zero, not empty: `_apply_extraction` leaves a column alone for an empty
    field, so a stale 15.00 from a read before the fix must be overwritten."""
    mk = realdb.sessionmaker("a")
    inv_id = await _seed_invoice(realdb, number="DELIV-2")
    async with mk() as s:
        inv = (await s.execute(select(Invoice).where(Invoice.id == inv_id))).scalar_one()
        inv.shipping_amount = Decimal("15.00")
        await s.commit()

    inv = await _extract(mk, inv_id)

    assert inv.shipping_amount == Decimal("0")

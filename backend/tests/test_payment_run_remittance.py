"""`GET /api/payments/runs/{run_id}/remittance`: every sent payment's
remittance advice in one zip, the same per-payment PDF the single download
serves. Requires the dev Postgres (`pnpm db:up`).
"""

from __future__ import annotations

import io
import uuid
import zipfile
from decimal import Decimal

import pytest
from sqlalchemy import select

from app.models.entity import Entity
from app.models.invoice import Invoice, InvoiceStatus
from app.models.payment import Payment, PaymentRun

pytestmark = pytest.mark.asyncio

TENANT = "a"


async def _run(realdb, legs: list[tuple[str, str]]) -> uuid.UUID:
    """A run with one payment per ``(invoice_number, payment_status)``."""
    mk = realdb.sessionmaker(TENANT)
    org_id = realdb.info(TENANT).org_id
    run_id = uuid.uuid4()
    async with mk() as s:
        ent = (await s.execute(select(Entity.id).where(Entity.is_default))).scalar_one()
        s.add(
            PaymentRun(
                id=run_id,
                organization_id=org_id,
                entity_id=ent,
                status="completed",
                total_amount=Decimal("25.00") * len(legs),
            )
        )
        await s.flush()
        for number, pay_status in legs:
            inv_id = uuid.uuid4()
            s.add(
                Invoice(
                    id=inv_id,
                    organization_id=org_id,
                    entity_id=ent,
                    invoice_number=number,
                    vendor_name="Remit Payee",
                    amount=Decimal("25.00"),
                    currency="USD",
                    status=(
                        InvoiceStatus.paid if pay_status == "completed" else InvoiceStatus.approved
                    ),
                    correlation_id=uuid.uuid4(),
                )
            )
            await s.flush()
            s.add(
                Payment(
                    invoice_id=inv_id,
                    payment_run_id=run_id,
                    entity_id=ent,
                    amount=Decimal("25.00"),
                    method="ach",
                    status=pay_status,
                    provider="mock",
                    correlation_id=uuid.uuid4(),
                )
            )
        await s.commit()
    return run_id


async def test_the_run_bundle_holds_one_advice_per_sent_payment(realdb):
    tag = uuid.uuid4().hex[:6]
    run_id = await _run(
        realdb,
        [
            (f"RR-{tag}-1", "completed"),
            (f"RR-{tag}-2", "submitted"),
            (f"RR-{tag}-3", "failed"),
        ],
    )
    async with realdb.client(key=TENANT, role="ap_manager") as c:
        resp = await c.get(f"/api/payments/runs/{run_id}/remittance")
    assert resp.status_code == 200, resp.text
    assert resp.headers["content-type"] == "application/zip"
    assert ".zip" in resp.headers["content-disposition"]
    with zipfile.ZipFile(io.BytesIO(resp.content)) as zf:
        names = sorted(zf.namelist())
        assert names == [f"remittance-RR-{tag}-1.pdf", f"remittance-RR-{tag}-2.pdf"]
        for name in names:
            assert zf.read(name).startswith(b"%PDF")


async def test_a_run_that_sent_nothing_is_refused_with_a_code(realdb):
    run_id = await _run(realdb, [(f"RR-{uuid.uuid4().hex[:6]}", "pending")])
    async with realdb.client(key=TENANT, role="admin") as c:
        resp = await c.get(f"/api/payments/runs/{run_id}/remittance")
    assert resp.status_code == 409, resp.text
    assert resp.json()["detail"]["code"] == "payment_run_no_remittance"


async def test_the_run_bundle_is_role_gated_and_tenant_scoped(realdb):
    run_id = await _run(realdb, [(f"RR-{uuid.uuid4().hex[:6]}", "completed")])
    async with realdb.client(key=TENANT, role="ap_clerk") as c:
        clerk = await c.get(f"/api/payments/runs/{run_id}/remittance")
    async with realdb.client(key="b", role="admin") as c:
        other = await c.get(f"/api/payments/runs/{run_id}/remittance")
    assert clerk.status_code == 403, clerk.text
    assert other.status_code == 404, other.text

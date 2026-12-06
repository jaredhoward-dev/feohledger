"""The dashboard's "Total billed" adds up bills someone owes (decisions §692).

Production sandbox finding F06: the money KPI summed EVERY invoice, so a
duplicate upload of a $896.17 bill and a failed $0 draft both landed in the
headline a bookkeeper reads as "what we've been billed". The figure now leaves
out a rejected invoice, a failed read nobody approved, and a suspected
duplicate (an open or escalated `duplicate` flag). An invoice that failed AFTER
approval (its ERP push) is still an approved bill and still counts, as does a
duplicate flag someone cleared. `total_invoices` still counts every row.

Requires the dev Postgres (`pnpm db:up`).
"""

from __future__ import annotations

import uuid
from datetime import date
from decimal import Decimal

import pytest
from sqlalchemy import select

from app.models.exception import Exception as APException
from app.models.invoice import Invoice, InvoiceStatus

pytestmark = pytest.mark.asyncio

TENANT = "a"


async def test_total_billed_leaves_out_what_nobody_owes(realdb):
    from app.models.entity import Entity

    org_id = realdb.info(TENANT).org_id
    mk = realdb.sessionmaker(TENANT)
    tag = uuid.uuid4().hex[:6]

    def invoice(number: str, amount: str, status: InvoiceStatus, **extra) -> Invoice:
        return Invoice(
            id=uuid.uuid4(),
            organization_id=org_id,
            entity_id=ent,
            invoice_number=f"TB-{tag}-{number}",
            vendor_name="Total Billed Co",
            amount=Decimal(amount),
            currency="USD",
            status=status,
            invoice_date=date.today(),
            **extra,
        )

    async with mk() as s:
        ent = (await s.execute(select(Entity.id).where(Entity.is_default))).scalar_one()
        approved = invoice("OK", "100.00", InvoiceStatus.approved)
        in_review = invoice("REVIEW", "40.00", InvoiceStatus.ready_for_review)
        rejected = invoice("REJ", "50.00", InvoiceStatus.rejected)
        unread = invoice("UNREAD", "30.00", InvoiceStatus.failed)
        push_failed = invoice("PUSH", "20.00", InvoiceStatus.failed, approval_date=date.today())
        suspected_dup = invoice("DUP", "896.17", InvoiceStatus.ready_for_review)
        cleared_dup = invoice("CLEARED", "10.00", InvoiceStatus.ready_for_review)
        escalated_dup = invoice("ESC", "7.00", InvoiceStatus.ready_for_review)
        rows = [
            approved,
            in_review,
            rejected,
            unread,
            push_failed,
            suspected_dup,
            cleared_dup,
            escalated_dup,
        ]
        s.add_all(rows)
        await s.flush()
        for inv, status in (
            (suspected_dup, "open"),
            (cleared_dup, "dismissed"),
            (escalated_dup, "escalated"),
        ):
            s.add(
                APException(
                    invoice_id=inv.id,
                    exception_type="duplicate",
                    status=status,
                    organization_id=org_id,
                    entity_id=ent,
                )
            )
        await s.commit()

    async with realdb.client(key=TENANT, role="admin") as c:
        body = (await c.get("/api/dashboard")).json()

    # 100 approved + 40 in review + 20 failed-after-approval + 10 cleared dup.
    expected = Decimal("170.00")
    assert Decimal(str(body["total_amount"])) == expected
    assert Decimal(str(body["reporting"]["total_amount"])) == expected
    # The reporting rollup's count is the same set the total adds.
    assert body["reporting"]["total_count"] == 4
    # The book's size still counts every row.
    assert body["total_invoices"] == len(rows)

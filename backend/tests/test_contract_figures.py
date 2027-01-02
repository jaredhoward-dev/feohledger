"""What a contract's figures come out as elsewhere (decisions §1015).

A PO drawn from a contract line that states a quantity and a price but no total
is measured at quantity x price; a renewal's audit row names the figures it
changed; and the list carries the same spend the contract's own page shows.
"""

import uuid
from decimal import Decimal

import pytest
from sqlalchemy import select

from app.models.invoice import Invoice, InvoiceStatus
from app.models.procurement import PurchaseOrder
from app.models.vendor import Vendor
from app.models.workflow import AuditLog
from tests.query_counter import QueryCounter

TENANT = "a"


async def _vendor(realdb) -> str:
    async with realdb.sessionmaker(TENANT)() as s:
        v = Vendor(organization_id=realdb.info(TENANT).org_id, name="Figures Vendor")
        s.add(v)
        await s.commit()
        return str(v.id)


async def _contract(c, vendor_id, **overrides) -> dict:
    body = {
        "contract_number": f"FIG-{uuid.uuid4().hex[:8]}",
        "vendor_id": vendor_id,
        "currency": "USD",
        "end_date": "2027-01-01",
        **overrides,
    }
    resp = await c.post("/api/contracts", json=body)
    assert resp.status_code == 201, resp.text
    return resp.json()


async def _invoice(realdb, vendor_id, contract_id, amount, *, currency="USD", status="approved"):
    async with realdb.sessionmaker(TENANT)() as s:
        s.add(
            Invoice(
                organization_id=realdb.info(TENANT).org_id,
                invoice_number=f"INV-{uuid.uuid4().hex[:8]}",
                vendor_name="Figures Vendor",
                vendor_id=uuid.UUID(vendor_id),
                contract_id=uuid.UUID(contract_id),
                amount=Decimal(amount),
                currency=currency,
                status=InvoiceStatus(status),
            )
        )
        await s.commit()


# ── A PO drawn from lines that state no total ───────────────────────────────


@pytest.mark.asyncio
async def test_a_line_without_a_total_is_ordered_at_quantity_times_price(realdb):
    """The form leaves a line's total blank unless it is typed. Such a line
    counted as nothing, so the PO said 500 and ordered 1,500 of goods."""
    vendor_id = await _vendor(realdb)
    async with realdb.client(key=TENANT, role="ap_manager") as c:
        contract = await _contract(
            c,
            vendor_id,
            line_items=[
                {"description": "Setup", "quantity": "1", "unit_price": "500", "total": "500"},
                {"description": "Seats", "quantity": "10", "unit_price": "100"},
            ],
        )
        resp = await c.post(f"/api/contracts/{contract['id']}/create-po", json={})
    assert resp.status_code == 201, resp.text
    po = resp.json()
    assert Decimal(str(po["total"])) == Decimal("1500")
    assert [Decimal(str(li["total"])) for li in po["line_items"]] == [
        Decimal("500"),
        Decimal("1000"),
    ]


@pytest.mark.asyncio
async def test_a_line_without_a_total_counts_against_the_not_to_exceed_cap(realdb):
    vendor_id = await _vendor(realdb)
    async with realdb.client(key=TENANT, role="ap_manager") as c:
        contract = await _contract(
            c,
            vendor_id,
            spend_limit="1000",
            not_to_exceed=True,
            line_items=[
                {"description": "Setup", "quantity": "1", "unit_price": "500", "total": "500"},
                {"description": "Seats", "quantity": "10", "unit_price": "100"},
            ],
        )
        resp = await c.post(f"/api/contracts/{contract['id']}/create-po", json={})
        assert resp.status_code == 409, resp.text
        detail = resp.json()["detail"]
        assert detail["code"] == "contract_po_cap_exceeded"
        assert Decimal(detail["params"]["requested"]) == Decimal("1500")

        # Naming that line under a smaller stated total is refused too.
        line_id = next(li["id"] for li in contract["line_items"] if li["description"] == "Seats")
        named = await c.post(
            f"/api/contracts/{contract['id']}/create-po",
            json={"line_item_ids": [line_id], "total": "600"},
        )
        assert named.status_code == 422, named.text
        assert named.json()["detail"]["code"] == "contract_po_lines_exceed_total"
    async with realdb.sessionmaker(TENANT)() as s:
        drawn = await s.execute(
            select(PurchaseOrder.id).where(PurchaseOrder.contract_id == uuid.UUID(contract["id"]))
        )
        assert drawn.all() == []


@pytest.mark.asyncio
async def test_naming_only_a_credit_line_does_not_order_the_whole_contract(realdb):
    """The named lines set the PO's total (decisions §831). A set summing to
    nothing or less fell through to the contract's whole value."""
    vendor_id = await _vendor(realdb)
    async with realdb.client(key=TENANT, role="ap_manager") as c:
        contract = await _contract(
            c,
            vendor_id,
            total_value="9000",
            line_items=[{"description": "Credit", "total": "-50"}],
        )
        resp = await c.post(
            f"/api/contracts/{contract['id']}/create-po",
            json={"line_item_ids": [contract["line_items"][0]["id"]]},
        )
    assert resp.status_code == 201, resp.text
    assert Decimal(str(resp.json()["total"])) == Decimal("0")


# ── A renewal that moves the cap says so ────────────────────────────────────


async def _renewed_details(realdb, contract_id) -> dict:
    async with realdb.sessionmaker(TENANT)() as s:
        return (
            await s.execute(
                select(AuditLog.details).where(
                    AuditLog.action == "contract.renewed",
                    AuditLog.entity_id == uuid.UUID(contract_id),
                )
            )
        ).scalar_one()


@pytest.mark.asyncio
async def test_a_renewal_that_raises_the_cap_records_it(realdb):
    """The edit form's save names `spend_limit` when it changes; the renewal
    raised the same cap and recorded only the new end date."""
    vendor_id = await _vendor(realdb)
    async with realdb.client(key=TENANT, role="ap_manager") as c:
        contract = await _contract(c, vendor_id, total_value="5000", spend_limit="1000")
        resp = await c.post(
            f"/api/contracts/{contract['id']}/renew",
            json={"end_date": "2028-01-01", "total_value": "5000.00", "spend_limit": "9000"},
        )
    assert resp.status_code == 200, resp.text
    details = await _renewed_details(realdb, contract["id"])
    assert details["end_date"] == "2028-01-01"
    # The resent, unchanged total_value is not a change.
    assert details["fields"] == ["end_date", "spend_limit"]
    before, after = details["spend_limit"]["old"], details["spend_limit"]["new"]
    assert (Decimal(before), Decimal(after)) == (Decimal("1000"), Decimal("9000"))
    assert "total_value" not in details


@pytest.mark.asyncio
async def test_a_plain_renewal_records_only_the_date(realdb):
    vendor_id = await _vendor(realdb)
    async with realdb.client(key=TENANT, role="ap_manager") as c:
        contract = await _contract(c, vendor_id, spend_limit="1000")
        resp = await c.post(
            f"/api/contracts/{contract['id']}/renew", json={"end_date": "2028-01-01"}
        )
    assert resp.status_code == 200, resp.text
    assert await _renewed_details(realdb, contract["id"]) == {
        "end_date": "2028-01-01",
        "fields": ["end_date"],
    }


@pytest.mark.asyncio
async def test_the_list_reads_every_contracts_spend_in_one_query(realdb):
    vendor_id = await _vendor(realdb)
    async with realdb.client(key=TENANT, role="ap_manager") as c:
        for _ in range(6):
            contract = await _contract(c, vendor_id)
            await _invoice(realdb, vendor_id, contract["id"], "10")
        await c.get("/api/contracts", params={"page_size": 1})  # warm per-process setup
        with QueryCounter() as small:
            await c.get("/api/contracts", params={"page_size": 2})
        with QueryCounter() as big:
            resp = await c.get("/api/contracts", params={"page_size": 6})
    assert len(resp.json()["items"]) == 6
    assert len(big) == len(small), big.statements


# ── The list's Spend column ─────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_the_list_carries_the_spend_the_detail_shows(realdb):
    """The list's Spend column read "—" and never flagged a contract past its
    limit, because the list response left `spend` out."""
    vendor_id = await _vendor(realdb)
    async with realdb.client(key=TENANT, role="ap_manager") as c:
        over = await _contract(c, vendor_id, spend_limit="1000")
        euro = await _contract(c, vendor_id, currency="EUR", spend_limit="1000")
        unused = await _contract(c, vendor_id)
        await _invoice(realdb, vendor_id, over["id"], "700.10")
        await _invoice(realdb, vendor_id, over["id"], "600.20")
        await _invoice(realdb, vendor_id, over["id"], "5000", status="rejected")
        await _invoice(realdb, vendor_id, over["id"], "5000", currency="EUR")
        await _invoice(realdb, vendor_id, euro["id"], "250", currency="EUR")

        listed = await c.get("/api/contracts", params={"page_size": 100})
        assert listed.status_code == 200, listed.text
        rows = {r["id"]: r for r in listed.json()["items"]}
        for contract in (over, euro, unused):
            detail = await c.get(f"/api/contracts/{contract['id']}")
            assert rows[contract["id"]]["spend"] == detail.json()["spend"]

    spend = rows[over["id"]]["spend"]
    assert Decimal(str(spend["invoiced_total"])) == Decimal("1300.30")
    assert spend["invoice_count"] == 2
    assert spend["over_limit"] is True
    assert rows[unused["id"]]["spend"]["invoice_count"] == 0


@pytest.mark.asyncio
async def test_an_upload_answers_with_the_spend(realdb):
    """The open contract is replaced by the upload's answer, so an answer
    without `spend` took the spend panel off the screen."""
    vendor_id = await _vendor(realdb)
    async with realdb.client(key=TENANT, role="ap_manager") as c:
        contract = await _contract(c, vendor_id, spend_limit="1000")
        await _invoice(realdb, vendor_id, contract["id"], "300")
        resp = await c.post(
            f"/api/contracts/{contract['id']}/upload",
            files={"file": ("contract.pdf", b"%PDF-1.4 fake", "application/pdf")},
        )
    assert resp.status_code == 200, resp.text
    assert Decimal(str(resp.json()["spend"]["invoiced_total"])) == Decimal("300")

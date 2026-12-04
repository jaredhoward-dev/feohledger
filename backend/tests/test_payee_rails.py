"""`services/payee_rails`: which rail a payee can be paid on, read from the
vendor's own details, and the surfaces that state it before a run exists —
the queue rows' `suggested_method` / `rail_gaps` and `POST /runs/precheck`.

Requires the dev Postgres (`pnpm db:up`) for the API half.
"""

from __future__ import annotations

import uuid
from decimal import Decimal
from types import SimpleNamespace

import pytest
from sqlalchemy import select

from app.models.entity import Entity
from app.models.invoice import Invoice, InvoiceStatus
from app.models.vendor import Vendor
from app.services.payee_rails import (
    GAP_ADDRESS_MISSING,
    GAP_BANK_MISSING,
    GAP_CARDS_NOT_ACCEPTED,
    rail_detail_gap,
    rail_gaps,
    suggested_method,
)

TENANT = "a"
ABA = "021000021"  # a valid ABA routing number
US_BANK = {"routing_number": ABA, "account_number": "123456789"}
EU_BANK = {"iban": "DE89370400440532013000", "swift_bic": "COBADEFFXXX"}


def _vendor(bank=None, *, address=None, cards=False):
    return SimpleNamespace(bank_details=bank, address=address, accepts_virtual_cards=cards)


# ── Pure verdicts ────────────────────────────────────────────────────────


def test_a_us_bank_account_starts_on_ach_with_no_gap():
    v = _vendor(US_BANK, address="1 Main St")
    assert suggested_method(v) == "ach"
    assert rail_detail_gap("ach", v) is None
    assert rail_detail_gap("wire", v) is None
    assert rail_gaps(v) == {"virtual_card": GAP_CARDS_NOT_ACCEPTED}


def test_an_iban_only_vendor_starts_on_wire_and_ach_is_flagged():
    v = _vendor(EU_BANK)
    assert suggested_method(v) == "wire"
    assert rail_detail_gap("ach", v) == GAP_BANK_MISSING


def test_a_card_accepting_vendor_without_bank_details_starts_on_card():
    v = _vendor(None, address="1 Main St", cards=True)
    assert suggested_method(v) == "virtual_card"
    assert rail_detail_gap("ach", v) == GAP_BANK_MISSING


def test_an_address_only_vendor_starts_on_check():
    v = _vendor({}, address="1 Main St")
    assert suggested_method(v) == "check"


def test_the_invoice_remit_to_address_is_enough_for_a_check():
    inv = SimpleNamespace(remit_to_address="PO Box 9")
    assert rail_detail_gap("check", _vendor(None), inv) is None
    assert rail_detail_gap("check", _vendor(None), SimpleNamespace(remit_to_address=" ")) == (
        GAP_ADDRESS_MISSING
    )


def test_nothing_usable_falls_back_to_ach_and_says_so():
    for v in (None, _vendor(None), _vendor({"routing_number": "123", "account_number": "x"})):
        assert suggested_method(v) == "ach"
        assert rail_detail_gap("ach", v) == GAP_BANK_MISSING


def test_an_invalid_routing_number_is_not_usable():
    v = _vendor({"routing_number": "021000022", "account_number": "123456789"})
    assert rail_detail_gap("ach", v) == GAP_BANK_MISSING


def test_an_unknown_rail_is_never_flagged():
    assert rail_detail_gap("sepa", _vendor(None)) is None


# ── API: the queue rows and the pre-create check ─────────────────────────


async def _seed(realdb, *, bank, address=None, cards=False) -> tuple[uuid.UUID, str]:
    mk = realdb.sessionmaker(TENANT)
    org_id = realdb.info(TENANT).org_id
    vendor_id, inv_id = uuid.uuid4(), uuid.uuid4()
    number = f"RAIL-{inv_id.hex[:8]}"
    async with mk() as s:
        ent = (await s.execute(select(Entity.id).where(Entity.is_default))).scalar_one()
        s.add(
            Vendor(
                id=vendor_id,
                organization_id=org_id,
                name=f"Rail Payee {number}",
                status="active",
                bank_details=bank,
                address=address,
                accepts_virtual_cards=cards,
            )
        )
        await s.flush()
        s.add(
            Invoice(
                id=inv_id,
                organization_id=org_id,
                entity_id=ent,
                invoice_number=number,
                vendor_id=vendor_id,
                vendor_name=f"Rail Payee {number}",
                amount=Decimal("50.00"),
                currency="USD",
                status=InvoiceStatus.approved,
                correlation_id=uuid.uuid4(),
            )
        )
        await s.commit()
    return inv_id, number


@pytest.mark.asyncio
async def test_queue_rows_carry_the_vendor_rail_and_its_gaps(realdb):
    eu_id, _ = await _seed(realdb, bank=EU_BANK)
    us_id, _ = await _seed(realdb, bank=US_BANK)
    async with realdb.client(key=TENANT, role="admin") as c:
        resp = await c.get("/api/payments/queue", params={"page_size": 100})
        ids = await c.get("/api/payments/queue/ids")
    assert resp.status_code == 200, resp.text
    rows = {r["id"]: r for r in resp.json()["items"]}
    assert rows[str(eu_id)]["suggested_method"] == "wire"
    assert rows[str(eu_id)]["rail_gaps"]["ach"] == GAP_BANK_MISSING
    assert rows[str(us_id)]["suggested_method"] == "ach"
    assert "ach" not in rows[str(us_id)]["rail_gaps"]
    suggested = ids.json()["suggested_methods"]
    assert suggested[str(eu_id)] == "wire" and suggested[str(us_id)] == "ach"


@pytest.mark.asyncio
async def test_precheck_names_each_row_missing_details_for_its_rail(realdb):
    eu_id, eu_number = await _seed(realdb, bank=EU_BANK)
    us_id, _ = await _seed(realdb, bank=US_BANK)
    bare_id, _ = await _seed(realdb, bank=None)
    items = [
        {"invoice_id": str(eu_id), "method": "ach"},
        {"invoice_id": str(us_id), "method": "ach"},
        {"invoice_id": str(bare_id), "method": "check"},
        {"invoice_id": str(uuid.uuid4()), "method": "ach"},
    ]
    async with realdb.client(key=TENANT, role="admin") as c:
        resp = await c.post("/api/payments/runs/precheck", json={"items": items})
    assert resp.status_code == 200, resp.text
    got = resp.json()["items"]
    assert [r["gap"] for r in got] == [
        GAP_BANK_MISSING,
        None,
        GAP_ADDRESS_MISSING,
        "not_found",
    ]
    assert got[0]["invoice_number"] == eu_number
    # Nothing in the answer is a bank number.
    assert "0532013000" not in resp.text and "123456789" not in resp.text


@pytest.mark.asyncio
async def test_precheck_is_gated_like_creating_a_run(realdb):
    inv_id, _ = await _seed(realdb, bank=US_BANK)
    body = {"items": [{"invoice_id": str(inv_id), "method": "ach"}]}
    async with realdb.client(key=TENANT, role="ap_clerk") as c:
        resp = await c.post("/api/payments/runs/precheck", json=body)
    assert resp.status_code == 403, resp.text

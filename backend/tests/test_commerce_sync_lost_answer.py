"""A push whose answer was lost, and rows nobody would pick up (decisions §1021). Real Postgres.

A timeout does not say whether the platform applied the change. Pinned here:

  * cancelling a receipt whose push timed out AFTER landing takes the stock back
    off (the push is settled under its own key first, then reversed), and one
    that never landed nets to zero too;
  * a retry of such a push goes to the item and location the first one named,
    whatever the mapping says now; a plain refusal still follows the new mapping;
  * a push that fails while its receipt is being cancelled is not left where a
    retry would put a cancelled receipt's stock on the shelf;
  * a reversal that waited for its receive is pushed when the receive settles,
    without the sweep (off by default);
  * a row left ``pending`` or ``in_flight`` by a push that died can be retried by
    hand, and a reversal with no platform connected says so.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest
from sqlalchemy import update

from app.models.commerce import CommerceInventorySync
from app.services import commerce_sync
from app.services.commerce_adapters import mock_adapter
from app.services.commerce_adapters.base import (
    CommerceRejectedError,
    CommerceTransientError,
    InventoryAdjustmentResult,
)
from app.services.post_commit import drain_post_commit
from tests.test_commerce_sync import (  # noqa: F401
    TENANT,
    _connect,
    _line_id,
    _po,
    _receive,
    _rows,
    _wire,
)

SKU = "WPS-97"
ITEM = f"mock-item-{SKU}"


class Shelf:
    """A platform that finds an earlier write by item, location and key, as
    Square, Lightspeed and WooCommerce do."""

    def __init__(self) -> None:
        self.applied: dict[tuple[str, str, str], Decimal] = {}
        #: One entry per call: ``None`` works; ``(error, landed)`` raises, after
        #: applying the change when ``landed``.
        self.script: list[tuple[Exception, bool] | None] = []
        self.before = None

    def level(self, item: str = ITEM, location: str | None = None) -> Decimal:
        return sum(
            (
                qty
                for (i, loc, _), qty in self.applied.items()
                if i == item and location in (None, loc)
            ),
            Decimal("0"),
        )

    async def adjust(self, adjustment) -> InventoryAdjustmentResult:
        step = self.script.pop(0) if self.script else None
        if self.before is not None:
            hook, self.before = self.before, None
            await hook()
        if step is None or step[1]:
            slot = (adjustment.item_id, adjustment.location_id, adjustment.idempotency_key)
            self.applied.setdefault(slot, adjustment.delta)
        if step is not None:
            raise step[0]
        return InventoryAdjustmentResult(provider_reference="shelf-1")


@pytest.fixture
def shelf(monkeypatch) -> Shelf:
    fake = Shelf()

    async def _adjust(self, adjustment):
        return await fake.adjust(adjustment)

    monkeypatch.setattr(mock_adapter.MockCommerceAdapter, "adjust_available", _adjust)
    return fake


def _timeout() -> CommerceTransientError:
    return CommerceTransientError("Shelf adjustment failed (ReadTimeout)")


async def _received(realdb, qty="6"):
    po_id, (li,) = await _po(realdb, [("Racket", "10", SKU)])
    receipt = await _receive(realdb, po_id, [li], [qty])
    return receipt, _line_id(receipt, li)


async def _cancel(realdb, receipt, *, drain=True):
    async with realdb.client(key=TENANT, role="ap_clerk") as c:
        resp = await c.post(f"/api/goods-receipts/{receipt['id']}/cancel")
    assert resp.status_code == 200, resp.text
    if drain:
        await drain_post_commit()


async def _retry(realdb, sync_id):
    async with realdb.client(key=TENANT, role="ap_clerk") as c:
        resp = await c.post(f"/api/commerce/syncs/{sync_id}/retry")
    await drain_post_commit()
    return resp


async def _map(realdb, location):
    async with realdb.client(key=TENANT, role="admin") as c:
        resp = await c.put("/api/commerce/locations", json={"location_id": location})
    assert resp.status_code == 200, resp.text


async def _set(realdb, sync_id, **values):
    async with realdb.sessionmaker(TENANT)() as s:
        await s.execute(
            update(CommerceInventorySync)
            .where(CommerceInventorySync.id == sync_id)
            .values(**values)
        )
        await s.commit()


@pytest.mark.parametrize("landed", [True, False])
async def test_cancelling_after_a_timed_out_push_leaves_no_stock(realdb, shelf, landed):
    await _connect(realdb)
    shelf.script = [(_timeout(), landed)]
    receipt, line = await _received(realdb)
    assert (await _rows(realdb, receipt["id"]))[(line, "receive")].status == "failed"
    assert shelf.level() == (Decimal("6") if landed else Decimal("0"))

    await _cancel(realdb, receipt)
    rows = await _rows(realdb, receipt["id"])
    assert shelf.level() == Decimal("0")
    assert rows[(line, "receive")].status == "synced"
    assert rows[(line, "reverse")].status == "synced"


async def test_a_reversal_waits_while_the_platform_is_still_down(realdb, shelf):
    await _connect(realdb)
    shelf.script = [(_timeout(), True), (_timeout(), False)]
    receipt, line = await _received(realdb)
    await _cancel(realdb, receipt)
    rows = await _rows(realdb, receipt["id"])
    assert rows[(line, "receive")].status == "failed"
    assert rows[(line, "reverse")].status == "pending"

    # The platform is back: settling the receive takes its reversal with it.
    assert (await _retry(realdb, rows[(line, "receive")].id)).status_code == 200
    rows = await _rows(realdb, receipt["id"])
    assert rows[(line, "reverse")].status == "synced"
    assert shelf.level() == Decimal("0")


async def test_a_retry_after_a_timeout_goes_where_the_first_push_went(realdb, shelf):
    await _connect(realdb)
    shelf.script = [(_timeout(), True)]
    receipt, line = await _received(realdb)
    row = (await _rows(realdb, receipt["id"]))[(line, "receive")]

    await _map(realdb, "mock-warehouse")
    async with realdb.client(key=TENANT, role="admin") as c:
        resp = await c.put(
            "/api/commerce/sku-mappings", json={"sku": SKU, "provider_item_id": "other-item"}
        )
    assert resp.status_code == 200, resp.text
    assert (await _retry(realdb, row.id)).status_code == 200

    row = (await _rows(realdb, receipt["id"]))[(line, "receive")]
    assert row.status == "synced"
    assert (row.provider_item_id, row.provider_location_id) == (ITEM, "mock-main")
    assert sum(shelf.applied.values()) == Decimal("6")


async def test_a_refused_push_is_retried_to_the_new_mapping(realdb, shelf):
    await _connect(realdb)
    shelf.script = [(CommerceRejectedError("not stocked there"), False)]
    receipt, line = await _received(realdb)
    row = (await _rows(realdb, receipt["id"]))[(line, "receive")]
    assert row.status == "failed" and row.provider_location_id is None

    await _map(realdb, "mock-warehouse")
    assert (await _retry(realdb, row.id)).status_code == 200
    assert shelf.level(location="mock-warehouse") == Decimal("6")
    assert shelf.level() == Decimal("6")


async def test_a_refusal_after_a_timeout_does_not_forget_the_first_push(realdb, shelf):
    await _connect(realdb)
    shelf.script = [(_timeout(), True), (CommerceRejectedError("no"), False)]
    receipt, line = await _received(realdb)
    row = (await _rows(realdb, receipt["id"]))[(line, "receive")]
    await _retry(realdb, row.id)
    row = (await _rows(realdb, receipt["id"]))[(line, "receive")]
    assert (row.status, row.provider_location_id) == ("failed", "mock-main")
    await _cancel(realdb, receipt)
    assert shelf.level() == Decimal("0")
    assert (await _rows(realdb, receipt["id"]))[(line, "reverse")].status == "synced"


async def test_a_push_refused_during_the_cancel_can_never_be_retried(realdb, shelf):
    await _connect(realdb)
    receipt_ref: dict = {}

    async def _cancel_now():
        # The receipt is found through its in-flight row: the POST has returned.
        await _cancel(realdb, receipt_ref["receipt"], drain=False)

    po_id, (li,) = await _po(realdb, [("Racket", "10", SKU)])
    async with realdb.client(key=TENANT, role="ap_clerk") as c:
        resp = await c.post(
            "/api/goods-receipts",
            json={
                "po_id": str(po_id),
                "received_date": datetime.now(UTC).date().isoformat(),
                "lines": [{"po_line_item_id": str(li), "quantity_received": "6"}],
            },
        )
        assert resp.status_code in (200, 201), resp.text
        receipt_ref["receipt"] = receipt = resp.json()
        await drain_post_commit()
    line = _line_id(receipt, li)
    row = (await _rows(realdb, receipt["id"]))[(line, "receive")]
    # Put the row back to where a push finds it, then cancel in mid-call.
    shelf.applied.clear()
    await _set(
        realdb,
        row.id,
        status="pending",
        attempts=0,
        provider_item_id=None,
        provider_location_id=None,
        provider_reference=None,
        synced_at=None,
    )
    shelf.before = _cancel_now
    shelf.script = [(CommerceRejectedError("not stocked there"), False)]
    await commerce_sync.push_syncs(
        org_id=realdb.info(TENANT).org_id,
        tenant_db_name=realdb.info(TENANT).db_name,
        config={"provider": "mock", "location_id": "mock-main"},
        sync_ids=[row.id],
    )
    await drain_post_commit()

    rows = await _rows(realdb, receipt["id"])
    assert (rows[(line, "reverse")].status, rows[(line, "reverse")].reason) == (
        "skipped",
        "nothing_to_reverse",
    )
    voided = rows[(line, "receive")]
    assert (voided.status, voided.reason) == ("cancelled", "receipt_cancelled")
    assert (await _retry(realdb, voided.id)).status_code == 409
    assert shelf.level() == Decimal("0")


async def test_a_push_that_lands_during_the_cancel_is_reversed_without_the_sweep(realdb, shelf):
    await _connect(realdb)
    receipt, line = await _received(realdb)
    row = (await _rows(realdb, receipt["id"]))[(line, "receive")]
    # The receive is still in the platform's hands when the receipt is cancelled.
    await _set(realdb, row.id, status="in_flight", last_attempt_at=datetime.now(UTC))
    await _cancel(realdb, receipt)
    assert (await _rows(realdb, receipt["id"]))[(line, "reverse")].status == "pending"

    # Its push finishes (here: starts again as a stale claim) and lands.
    await _set(realdb, row.id, last_attempt_at=datetime.now(UTC) - timedelta(hours=1))
    await commerce_sync.push_syncs(
        org_id=realdb.info(TENANT).org_id,
        tenant_db_name=realdb.info(TENANT).db_name,
        config={"provider": "mock", "location_id": "mock-main"},
        sync_ids=[row.id],
    )
    rows = await _rows(realdb, receipt["id"])
    assert rows[(line, "reverse")].status == "synced"
    assert shelf.level() == Decimal("0")


@pytest.mark.parametrize("status", ["pending", "in_flight"])
async def test_a_row_its_push_abandoned_can_be_retried_by_hand(realdb, shelf, status):
    await _connect(realdb)
    receipt, line = await _received(realdb)
    row = (await _rows(realdb, receipt["id"]))[(line, "receive")]
    shelf.applied.clear()

    async def _listed():
        async with realdb.client(key=TENANT, role="ap_clerk") as c:
            resp = await c.get(f"/api/commerce/syncs?goods_receipt_id={receipt['id']}")
        return resp.json()["items"][0]

    # A push may still be coming for a fresh row: not offered, and refused.
    now = datetime.now(UTC)
    await _set(realdb, row.id, status=status, last_attempt_at=now, updated_at=now)
    assert (await _listed())["can_retry"] is False
    assert (await _retry(realdb, row.id)).status_code == 409

    old = now - timedelta(hours=1)
    await _set(realdb, row.id, status=status, last_attempt_at=old, updated_at=old)
    assert (await _listed())["can_retry"] is True
    resp = await _retry(realdb, row.id)
    assert resp.status_code == 200, resp.text
    assert (await _rows(realdb, receipt["id"]))[(line, "receive")].status == "synced"
    assert shelf.level() == Decimal("6")


async def test_a_reversal_after_a_disconnect_says_why_and_waits_for_a_retry(realdb, shelf):
    await _connect(realdb)
    receipt, line = await _received(realdb)
    async with realdb.client(key=TENANT, role="admin") as c:
        assert (await c.delete("/api/commerce/settings")).status_code == 204
    await _cancel(realdb, receipt)
    row = (await _rows(realdb, receipt["id"]))[(line, "reverse")]
    assert (row.status, row.reason) == ("failed", "not_configured")

    # Retried while still disconnected it says so again, rather than hanging.
    assert (await _retry(realdb, row.id)).status_code == 200
    row = (await _rows(realdb, receipt["id"]))[(line, "reverse")]
    assert (row.status, row.reason) == ("failed", "not_configured")

    await _connect(realdb)
    assert (await _retry(realdb, row.id)).status_code == 200
    assert (await _rows(realdb, receipt["id"]))[(line, "reverse")].status == "synced"
    assert shelf.level() == Decimal("0")


async def test_a_push_that_lost_its_claim_does_not_send(realdb, shelf, monkeypatch):
    """Re-claimed as stale while we looked the SKU up: only the new holder sends."""
    await _connect(realdb)
    receipt, line = await _received(realdb)
    row = (await _rows(realdb, receipt["id"]))[(line, "receive")]
    shelf.applied.clear()
    await _set(realdb, row.id, status="pending", provider_item_id=None, provider_location_id=None)
    resolve = mock_adapter.MockCommerceAdapter.resolve_sku

    async def _slow(self, sku):
        await _set(realdb, row.id, attempts=9)
        return await resolve(self, sku)

    monkeypatch.setattr(mock_adapter.MockCommerceAdapter, "resolve_sku", _slow)
    await commerce_sync.push_syncs(
        org_id=realdb.info(TENANT).org_id,
        tenant_db_name=realdb.info(TENANT).db_name,
        config={"provider": "mock", "location_id": "mock-main"},
        sync_ids=[row.id],
    )
    assert shelf.applied == {}
    assert (await _rows(realdb, receipt["id"]))[(line, "receive")].status == "in_flight"

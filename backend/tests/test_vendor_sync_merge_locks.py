"""An ERP vendor sync and a vendor merge beside it (decisions §987).

The sync used to lock vendors one at a time in the ERP's listing order; the
merge locks in id order. Each could hold what the other waited for. Real
Postgres, two sessions: every hand-off waits on a real signal (an event, or
``pg_stat_activity`` showing the other backend blocked), never on time.
"""

from __future__ import annotations

import asyncio
import uuid
from decimal import Decimal

import pytest
from sqlalchemy import func, select, text
from sqlalchemy.exc import DBAPIError

from app.models.vendor import Vendor, VendorErpLink
from app.models.vendor_change_request import VendorChangeRequest
from app.models.workflow import AuditLog
from app.services import vendor_row_locks, vendor_sync
from app.services.vendor_merge import (
    VENDOR_MERGE_ERP_LINK_CONFLICT,
    VendorMergeError,
    merge_vendors,
)
from app.services.vendor_sync import sync_vendors_from_erp

TENANT = "a"


@pytest.fixture
def mk(realdb):
    return realdb.sessionmaker(TENANT)


@pytest.fixture
def org_id(realdb):
    return realdb.info(TENANT).org_id


@pytest.fixture
def realm():
    return f"xero:{uuid.uuid4().hex[:12]}"


async def _pair(mk, org_id, low: dict, high: dict) -> tuple[uuid.UUID, uuid.UUID]:
    """Two vendors, the first with the lower id."""
    ids = sorted([uuid.uuid4(), uuid.uuid4()])
    async with mk() as s:
        for vendor_id, columns in zip(ids, (low, high), strict=True):
            s.add(
                Vendor(
                    id=vendor_id,
                    organization_id=org_id,
                    status="active",
                    source="manual",
                    **columns,
                )
            )
        await s.commit()
    return ids[0], ids[1]


async def _pid(session) -> int:
    return (await session.execute(text("SELECT pg_backend_pid()"))).scalar_one()


async def _wait_until_blocked(mk, pid: int) -> None:
    """Return once backend ``pid`` waits on a lock; fail if it never does."""
    async with asyncio.timeout(15):
        while True:
            async with mk() as s:
                waiting = (
                    await s.execute(
                        text("SELECT wait_event_type FROM pg_stat_activity WHERE pid = :pid"),
                        {"pid": pid},
                    )
                ).scalar_one_or_none()
            if waiting == "Lock":
                return
            await asyncio.sleep(0.02)


def _pause_after_first_vendor(monkeypatch) -> tuple[asyncio.Event, asyncio.Event]:
    """Hold the sync once it has written and staged its first vendor."""
    reached, go_on = asyncio.Event(), asyncio.Event()
    stage = vendor_sync._EmailChanges.stage

    async def paused(self, *args):
        await stage(self, *args)
        if not reached.is_set():
            reached.set()
            await go_on.wait()

    monkeypatch.setattr(vendor_sync._EmailChanges, "stage", paused)
    return reached, go_on


async def _merge(session, canonical, duplicate):
    return await merge_vendors(
        session,
        canonical_vendor_id=canonical,
        duplicate_vendor_ids=[duplicate],
        merged_by_user_id=uuid.uuid4(),
    )


async def _sync_rows(mk, vendor_id) -> list[str]:
    """The ``change`` of every sync audit row on this vendor."""
    async with mk() as s:
        rows = await s.execute(
            select(AuditLog.details).where(
                AuditLog.entity_id == vendor_id, AuditLog.action == "vendor.synced_from_erp"
            )
        )
        return [details["change"] for details in rows.scalars()]


@pytest.mark.parametrize("how", ["linked", "page", "by_name", "other_company"])
async def test_a_merge_beside_a_running_sync_does_not_deadlock(mk, org_id, realm, monkeypatch, how):
    """The ERP lists the higher id first. The sync has written that vendor when
    the merge of both starts; the merge must be waiting with neither of them
    held, so the sync can go on to the lower one. Before §987 the merge held the
    lower one and Postgres ended one of the two with an error."""
    tag = uuid.uuid4().hex[:6]
    low_name, high_name = f"Low {tag}", f"High {tag}"

    def link(erp_id: str) -> dict:
        if how == "by_name":
            return {}
        company = "xero:earlier-company" if how == "other_company" else realm
        # The merge refuses two different records of one company, so the
        return {"erp_vendor_id": f"{erp_id}-{tag}", "erp_link_realm": company}

    low, high = await _pair(
        mk,
        org_id,
        {"name": low_name, "phone": "1", **link("L")},
        {"name": high_name, "phone": "1", **link("H")},
    )
    pull = [
        {"erp_vendor_id": f"H-{tag}", "name": high_name, "phone": "2", "email": f"h{tag}@x.test"},
        {"erp_vendor_id": f"L-{tag}", "name": low_name, "phone": "2", "email": f"l{tag}@x.test"},
    ]
    # One id per statement: the order holds across statements too.
    monkeypatch.setattr(vendor_row_locks, "_CHUNK", 1)
    reached, go_on = _pause_after_first_vendor(monkeypatch)

    async with mk() as syncing, mk() as merging:
        sync = asyncio.create_task(
            sync_vendors_from_erp(syncing, org_id, pull, realm=realm, page_only=how == "page")
        )
        merge = None
        try:
            async with asyncio.timeout(15):
                await reached.wait()
            merge_pid = await _pid(merging)
            merge = asyncio.create_task(_merge(merging, low, high))
            await _wait_until_blocked(mk, merge_pid)
            go_on.set()
            result = await asyncio.wait_for(sync, timeout=30)
            await syncing.commit()
            # Both were linked in this company by the sync, so the merge now
            # has a conflict to refuse: it ran after the sync, on its result.
            with pytest.raises(VendorMergeError) as refused:
                await asyncio.wait_for(merge, timeout=30)
            await merging.rollback()
        finally:
            for task in (sync, merge):
                if task is not None and not task.done():
                    task.cancel()

    assert refused.value.code == VENDOR_MERGE_ERP_LINK_CONFLICT
    assert result["updated"] == 2
    async with mk() as s:
        for vendor_id in (low, high):
            vendor = await s.get(Vendor, vendor_id)
            assert (vendor.phone, vendor.erp_link_realm) == ("2", realm)
            assert vendor.merged_into_vendor_id is None
            staged = await s.scalar(
                select(func.count())
                .select_from(VendorChangeRequest)
                .where(VendorChangeRequest.vendor_id == vendor_id)
            )
            assert staged == 1


@pytest.mark.parametrize("canonical_is_low", [True, False])
@pytest.mark.parametrize("page_only", [False, True])
async def test_a_sync_that_waited_for_a_merge_updates_the_vendor_the_link_moved_to(
    mk, org_id, realm, monkeypatch, canonical_is_low, page_only
):
    """The merge is first and uncommitted: it moves the duplicate's link to a
    canonical the sync's first read did not name. Once it commits, the sync
    writes the canonical, once, and leaves the retired duplicate alone. It holds
    the canonical's row before it writes anything."""
    tag = uuid.uuid4().hex[:6]
    linked = {"name": f"Dup {tag}", "erp_vendor_id": f"E-{tag}", "erp_link_realm": realm}
    plain = {"name": f"Canonical {tag}"}
    low, high = await _pair(mk, org_id, *((plain, linked) if canonical_is_low else (linked, plain)))
    canonical, duplicate = (low, high) if canonical_is_low else (high, low)
    pull = [
        {
            "erp_vendor_id": f"E-{tag}",
            "name": f"Canonical {tag}",
            "phone": "2",
            "email": f"e{tag}@x.test",
        }
    ]
    held_first: list[bool] = []
    apply = vendor_sync._update_linked

    def before_the_first_write(existing, *args):
        held_first.append(existing.id == canonical)
        return apply(existing, *args)

    monkeypatch.setattr(vendor_sync, "_update_linked", before_the_first_write)
    reached, go_on = _pause_after_first_vendor(monkeypatch)

    async with mk() as merging, mk() as syncing:
        await _merge(merging, canonical, duplicate)
        sync_pid = await _pid(syncing)
        sync = asyncio.create_task(
            sync_vendors_from_erp(syncing, org_id, pull, realm=realm, page_only=page_only)
        )
        try:
            await _wait_until_blocked(mk, sync_pid)
            await merging.commit()
            async with asyncio.timeout(15):
                await reached.wait()
            async with mk() as probe:
                with pytest.raises(DBAPIError):
                    await probe.execute(
                        select(Vendor.id).where(Vendor.id == canonical).with_for_update(nowait=True)
                    )
                await probe.rollback()
            go_on.set()
            result = await asyncio.wait_for(sync, timeout=30)
            await syncing.commit()
        finally:
            if not sync.done():
                sync.cancel()

    assert held_first == [True]
    assert (result["created"], result["updated"]) == (0, 1)
    assert await _sync_rows(mk, canonical) == ["updated"]
    assert await _sync_rows(mk, duplicate) == []
    async with mk() as s:
        kept = await s.get(Vendor, canonical)
        retired = await s.get(Vendor, duplicate)
        assert (kept.erp_vendor_id, kept.phone) == (f"E-{tag}", "2")
        assert (retired.erp_vendor_id, retired.phone) == (None, None)
        assert (retired.status, retired.merged_into_vendor_id) == ("inactive", canonical)
        requests = (
            await s.execute(
                select(VendorChangeRequest.vendor_id).where(
                    VendorChangeRequest.vendor_id.in_([canonical, duplicate])
                )
            )
        ).scalars()
        assert list(requests) == [canonical]


async def test_a_merge_that_waited_for_a_sync_moves_the_link_the_sync_restored(mk, org_id, realm):
    """The other way round, and succeeding: the sync restores a kept link and
    updates the vendor, the merge waits, then moves the restored link. Each
    change lands once."""
    tag = uuid.uuid4().hex[:6]
    canonical, duplicate = await _pair(
        mk, org_id, {"name": f"Canonical {tag}"}, {"name": f"Dup {tag}"}
    )
    async with mk() as s:
        s.add(
            VendorErpLink(
                organization_id=org_id, vendor_id=duplicate, realm=realm, erp_vendor_id=f"K-{tag}"
            )
        )
        await s.commit()
    pull = [
        {"erp_vendor_id": f"K-{tag}", "name": f"Dup {tag}", "phone": "2", "email": f"k{tag}@x.test"}
    ]
    async with mk() as syncing, mk() as merging:
        result = await sync_vendors_from_erp(syncing, org_id, pull, realm=realm)
        merge_pid = await _pid(merging)
        merge = asyncio.create_task(_merge(merging, canonical, duplicate))
        try:
            await _wait_until_blocked(mk, merge_pid)
            await syncing.commit()
            merged = await asyncio.wait_for(merge, timeout=30)
            await merging.commit()
        finally:
            if not merge.done():
                merge.cancel()

    assert (result["restored"], result["updated"]) == (1, 1)
    assert [link["erp_vendor_id"] for link in merged.erp_links] == [f"K-{tag}"]
    assert sorted(await _sync_rows(mk, duplicate)) == ["restored", "updated"]
    async with mk() as s:
        assert (await s.get(Vendor, canonical)).erp_vendor_id == f"K-{tag}"
        assert (await s.get(Vendor, duplicate)).erp_vendor_id is None
        assert (
            await s.scalar(
                select(func.count())
                .select_from(VendorChangeRequest)
                .where(VendorChangeRequest.vendor_id == canonical)
            )
        ) == 1


async def test_an_invoice_being_added_for_a_vendor_does_not_hold_the_sync_up(mk, org_id, realm):
    """The foreign-key check of a new invoice holds its vendor's key. The sync's
    locks, the email staging's included, do not wait for it: waiting there, in
    the ERP's order, would be a second way to deadlock."""
    from app.models.invoice import Invoice

    tag = uuid.uuid4().hex[:6]
    vendor_id, _ = await _pair(
        mk,
        org_id,
        {"name": f"Busy {tag}", "erp_vendor_id": f"B-{tag}", "erp_link_realm": realm},
        {"name": f"Idle {tag}"},
    )
    pull = [{"erp_vendor_id": f"B-{tag}", "name": f"Busy {tag}", "email": f"b{tag}@x.test"}]
    async with mk() as adding, mk() as syncing:
        adding.add(
            Invoice(
                organization_id=org_id,
                vendor_id=vendor_id,
                vendor_name=f"Busy {tag}",
                invoice_number=f"INV-{tag}",
                status="new",
                amount=Decimal("10"),
                currency="USD",
            )
        )
        await adding.flush()
        await syncing.execute(text("SET LOCAL lock_timeout = '5s'"))
        result = await sync_vendors_from_erp(syncing, org_id, pull, realm=realm)
        await syncing.commit()
        await adding.rollback()
    assert result["email_changes_staged"] == 1

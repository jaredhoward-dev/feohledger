"""A change request keeps the vendor it was raised for (decisions §889).

A merge moves a duplicate's requests onto the canonical vendor. Approving one
then replaces the CANONICAL's details, so the approver must be told it was
raised against the duplicate: on the queue, in the detail, and in the audit
rows of the merge and of the decision. Real Postgres throughout.
"""

from __future__ import annotations

import asyncio
import uuid
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import select, text, update

from app.models.vendor import Vendor
from app.models.vendor_change_request import VendorChangeRequest
from app.models.workflow import AuditLog

TENANT = "a"
ACCOUNT = "987654321098"

PROPOSALS = {
    "bank_details": {"bank_details": {"account_number": ACCOUNT, "bank_name": "New Bank"}},
    "tax_id": {"tax_id": "98-7654321"},
    "email": {"email": "ap@new.example", "from_email": None},
}


@pytest.fixture
def mk(realdb):
    return realdb.sessionmaker(TENANT)


async def _vendor(realdb, mk, name: str, **kw) -> uuid.UUID:
    async with mk() as s:
        vendor = Vendor(
            name=name,
            organization_id=realdb.info(TENANT).org_id,
            status="active",
            source="manual",
            **kw,
        )
        s.add(vendor)
        await s.commit()
        return vendor.id


async def _stage(realdb, mk, vendor_id, change_type="bank_details", **kw) -> uuid.UUID:
    async with mk() as s:
        req = VendorChangeRequest(
            vendor_id=vendor_id,
            organization_id=realdb.info(TENANT).org_id,
            change_type=change_type,
            status=kw.pop("status", "pending"),
            proposed_value=PROPOSALS[change_type],
            **{"requested_by_vendor_user_id": uuid.uuid4(), **kw},
        )
        s.add(req)
        await s.commit()
        return req.id


async def _forget_origin(mk, request_id) -> None:
    """Make a request look like one staged before migration 0191."""
    async with mk() as s:
        await s.execute(
            update(VendorChangeRequest)
            .where(VendorChangeRequest.id == request_id)
            .values(raised_for_vendor_id=None)
        )
        await s.commit()


async def _merge(realdb, canonical, *dups) -> None:
    async with realdb.client(key=TENANT, role="ap_manager") as client:
        r = await client.post(
            "/api/enrichment/vendors/consolidation/merge",
            json={
                "canonical_vendor_id": str(canonical),
                "duplicate_vendor_ids": [str(d) for d in dups],
            },
        )
    assert r.status_code == 200, r.text


async def _request(mk, request_id) -> VendorChangeRequest:
    async with mk() as s:
        return await s.get(VendorChangeRequest, request_id)


async def _audit(mk, vendor_id, action) -> AuditLog:
    async with mk() as s:
        return (
            await s.execute(
                select(AuditLog).where(AuditLog.entity_id == vendor_id, AuditLog.action == action)
            )
        ).scalar_one()


async def _queue_row(client, request_id) -> dict:
    r = await client.get("/api/vendors/change-requests?status=all&page_size=100")
    assert r.status_code == 200, r.text
    return next(i for i in r.json()["items"] if i["id"] == str(request_id))


@pytest.mark.asyncio
@pytest.mark.parametrize("change_type", sorted(PROPOSALS))
async def test_a_moved_request_keeps_its_origin_through_two_merges(realdb, mk, change_type):
    a = await _vendor(realdb, mk, "Origin Corp")
    b = await _vendor(realdb, mk, "Origin Inc")
    c = await _vendor(realdb, mk, "Origin Ltd")
    req_id = await _stage(realdb, mk, a, change_type)
    assert (await _request(mk, req_id)).raised_for_vendor_id == a

    await _merge(realdb, b, a)
    await _merge(realdb, c, b)

    req = await _request(mk, req_id)
    assert (req.vendor_id, req.raised_for_vendor_id) == (c, a)
    # Each merge's audit row names the request it moved and whose it was.
    moved = {
        "request_id": str(req_id),
        "change_type": change_type,
        "raised_for_vendor_id": str(a),
    }
    for canonical, source in ((b, a), (c, b)):
        details = (await _audit(mk, canonical, "vendor.merged")).details
        assert details["pending_change_requests"] == [{**moved, "from_vendor_id": str(source)}]

    async with realdb.client(key=TENANT, role="admin") as client:
        row = await _queue_row(client, req_id)
        detail = (await client.get(f"/api/vendors/{c}/change-requests")).json()[0]
        assert ACCOUNT not in str(row)
        for shown in (row, detail):
            assert shown["vendor_name"] == "Origin Ltd"
            assert shown["raised_for_vendor_id"] == str(a)
            assert shown["raised_for_vendor_name"] == "Origin Corp"
        approved = await client.post(f"/api/vendors/change-requests/{req_id}/approve")
    assert approved.status_code == 200, approved.text
    assert approved.json()["raised_for_vendor_name"] == "Origin Corp"
    audit = await _audit(mk, c, f"vendor.{change_type}_change_approved")
    assert audit.details["raised_for_vendor_id"] == str(a)
    assert ACCOUNT not in str(audit.details)


@pytest.mark.asyncio
async def test_an_unmoved_request_names_its_own_vendor(realdb, mk):
    a = await _vendor(realdb, mk, "Stay Put Co")
    req_id = await _stage(realdb, mk, a)
    async with realdb.client(key=TENANT, role="admin") as client:
        row = await _queue_row(client, req_id)
        rejected = await client.post(f"/api/vendors/change-requests/{req_id}/reject")
    assert row["raised_for_vendor_id"] == row["vendor_id"] == str(a)
    assert row["raised_for_vendor_name"] == "Stay Put Co"
    assert rejected.json()["raised_for_vendor_id"] == str(a)
    audit = await _audit(mk, a, "vendor.bank_details_change_rejected")
    assert audit.details["raised_for_vendor_id"] == str(a)


@pytest.mark.asyncio
async def test_the_ap_staging_route_records_the_vendor(realdb, mk):
    a = await _vendor(realdb, mk, "Staged By AP Co")
    async with realdb.client(key=TENANT, role="ap_manager") as client:
        r = await client.post(
            f"/api/vendors/{a}/bank-change", json={"bank_details": {"bank_name": "New Bank"}}
        )
    assert r.status_code == 202, r.text
    assert r.json()["raised_for_vendor_id"] == str(a)


@pytest.mark.asyncio
async def test_the_requester_still_cannot_approve_a_moved_request(realdb, mk):
    """Dual control reads the requester, on both axes, and a merge changes neither."""
    a = await _vendor(realdb, mk, "Same Hands Corp")
    c = await _vendor(realdb, mk, "Same Hands Ltd")
    admin = realdb.info(TENANT).users["admin"]
    staged = await _stage(
        realdb, mk, a, requested_by_user_id=admin, requested_by_vendor_user_id=None
    )
    provisioned = await _stage(realdb, mk, a, "tax_id", requester_provisioned_by_user_id=admin)
    await _merge(realdb, c, a)
    async with realdb.client(key=TENANT, role="admin") as client:
        for req_id in (staged, provisioned):
            r = await client.post(f"/api/vendors/change-requests/{req_id}/approve")
            assert r.status_code == 403, r.text


@pytest.mark.asyncio
async def test_a_deleted_duplicate_still_reads_as_the_origin(realdb, mk):
    a = await _vendor(realdb, mk, "Gone Corp")
    c = await _vendor(realdb, mk, "Gone Ltd")
    req_id = await _stage(realdb, mk, a)
    await _merge(realdb, c, a)
    async with realdb.client(key=TENANT, role="admin") as client:
        deleted = await client.delete(f"/api/vendors/{a}")
        assert deleted.status_code in (200, 204), deleted.text
        row = await _queue_row(client, req_id)
    assert row["raised_for_vendor_id"] == str(a)
    assert row["raised_for_vendor_name"] is None


@pytest.mark.asyncio
async def test_a_request_moved_before_the_column_is_never_given_an_origin(realdb, mk):
    """Staged on A, moved to B with no record: B is where it sits, not where it
    was raised, so B → C must not stamp B."""
    a = await _vendor(realdb, mk, "Old Corp")
    b = await _vendor(realdb, mk, "Old Inc")
    c = await _vendor(realdb, mk, "Old Ltd")
    req_id = await _stage(realdb, mk, a)
    await _merge(realdb, b, a)
    await _forget_origin(mk, req_id)

    await _merge(realdb, c, b)

    req = await _request(mk, req_id)
    assert (req.vendor_id, req.raised_for_vendor_id) == (c, None)
    details = (await _audit(mk, c, "vendor.merged")).details
    assert details["pending_change_requests"][0]["raised_for_vendor_id"] is None
    async with realdb.client(key=TENANT, role="admin") as client:
        row = await _queue_row(client, req_id)
        assert row["raised_for_vendor_id"] is None
        assert row["raised_for_vendor_name"] is None
        r = await client.post(f"/api/vendors/change-requests/{req_id}/approve")
    assert r.status_code == 200, r.text
    audit = await _audit(mk, c, "vendor.bank_details_change_approved")
    assert audit.details["raised_for_vendor_id"] is None


@pytest.mark.asyncio
async def test_a_merge_known_only_from_its_audit_row_also_leaves_the_origin_unknown(realdb, mk):
    """A merge from before migration 0128 left no pointer on the duplicate."""
    a = await _vendor(realdb, mk, "Audit Corp")
    b = await _vendor(realdb, mk, "Audit Inc")
    c = await _vendor(realdb, mk, "Audit Ltd")
    req_id = await _stage(realdb, mk, a)
    await _merge(realdb, b, a)
    await _forget_origin(mk, req_id)
    async with mk() as s:
        await s.execute(
            update(Vendor)
            .where(Vendor.id == a)
            .values(merged_into_vendor_id=None, merged_by_user_id=None, merged_at=None)
        )
        await s.commit()
    await _merge(realdb, c, b)
    assert (await _request(mk, req_id)).raised_for_vendor_id is None


@pytest.mark.asyncio
async def test_an_old_request_that_no_merge_can_have_moved_is_recorded_when_it_moves(realdb, mk):
    """B took in A before B's request was even staged, so the request is B's own."""
    a = await _vendor(realdb, mk, "Known Corp")
    b = await _vendor(realdb, mk, "Known Inc")
    c = await _vendor(realdb, mk, "Known Ltd")
    await _merge(realdb, b, a)
    req_id = await _stage(realdb, mk, b, created_at=datetime.now(UTC) + timedelta(seconds=5))
    await _forget_origin(mk, req_id)
    await _merge(realdb, c, b)
    req = await _request(mk, req_id)
    assert (req.vendor_id, req.raised_for_vendor_id) == (c, b)


@pytest.mark.asyncio
async def test_only_pending_requests_are_listed_on_the_merge_but_decided_ones_keep_theirs(
    realdb, mk
):
    a = await _vendor(realdb, mk, "Decided Corp")
    c = await _vendor(realdb, mk, "Decided Ltd")
    decided = await _stage(realdb, mk, a, status="rejected")
    await _merge(realdb, c, a)
    req = await _request(mk, decided)
    assert (req.vendor_id, req.raised_for_vendor_id) == (c, a)
    assert (await _audit(mk, c, "vendor.merged")).details["pending_change_requests"] == []


@pytest.mark.asyncio
async def test_an_approval_from_a_page_older_than_the_merge_is_refused(realdb, mk):
    """The reviewer opened the queue while the request was still on the
    duplicate. Approving then would change the canonical, which they were never
    shown."""
    a = await _vendor(realdb, mk, "Stale Corp")
    c = await _vendor(realdb, mk, "Stale Ltd", bank_details={"bank_name": "Kept Bank"})
    req_id = await _stage(realdb, mk, a)
    await _merge(realdb, c, a)
    url = f"/api/vendors/change-requests/{req_id}/approve"
    async with realdb.client(key=TENANT, role="admin") as client:
        stale = await client.post(url, json={"vendor_id": str(a)})
        assert stale.status_code == 409, stale.text
        assert stale.json()["detail"]["code"] == "vendor_change_vendor_merged"
        async with mk() as s:
            assert (await s.get(Vendor, c)).bank_details == {"bank_name": "Kept Bank"}
        assert (await _request(mk, req_id)).status == "pending"
        looked_again = await client.post(url, json={"vendor_id": str(c)})
    assert looked_again.status_code == 200, looked_again.text


@pytest.mark.asyncio
@pytest.mark.parametrize("decision", ["approve", "reject"])
async def test_a_decision_that_waits_for_a_merge_finds_the_request_it_moved(realdb, mk, decision):
    """The merge has moved the request and not committed when the reviewer
    decides: the answer is about the moved request, never "not found"."""
    a = await _vendor(realdb, mk, "Racing Corp")
    c = await _vendor(realdb, mk, "Racing Ltd")
    req_id = await _stage(realdb, mk, a)
    async with mk() as merging, realdb.client(key=TENANT, role="admin") as client:
        pid = (await merging.execute(text("SELECT pg_backend_pid()"))).scalar_one()
        await merging.execute(
            update(VendorChangeRequest).where(VendorChangeRequest.id == req_id).values(vendor_id=c)
        )
        deciding = asyncio.create_task(
            client.post(
                f"/api/vendors/change-requests/{req_id}/{decision}", json={"vendor_id": str(a)}
            )
        )
        waiting = text(
            "SELECT count(*) FROM pg_stat_activity WHERE :pid = ANY(pg_blocking_pids(pid))"
        )
        async with asyncio.timeout(20), mk() as watcher:
            while not (await watcher.execute(waiting, {"pid": pid})).scalar_one():
                assert not deciding.done(), (await deciding).text
                await watcher.rollback()  # the view is read once per transaction
                await asyncio.sleep(0.02)
        await merging.commit()
        r = await deciding
    if decision == "approve":
        assert r.status_code == 409, r.text
        assert r.json()["detail"]["code"] == "vendor_change_vendor_merged"
        assert (await _request(mk, req_id)).status == "pending"
    else:
        assert r.status_code == 200, r.text
        assert r.json()["vendor_id"] == str(c)

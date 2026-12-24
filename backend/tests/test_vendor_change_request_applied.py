"""An approved change request keeps the vendor it was APPLIED to (decisions §917).

A merge moves a duplicate's decided requests onto the canonical vendor. They
never touched the canonical's account, so they must not stand in for the people
who did put it in place (sanctions segregation, the re-payment flag), and a
duplicate's personal data stays the duplicate's for an export or an erasure.
Also: approving a request and merging its vendor take their locks in one order.
Real Postgres throughout.
"""

from __future__ import annotations

import asyncio
import uuid
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import select, text, update

from app.models.vendor import Vendor
from app.models.vendor_change_request import VendorChangeRequest
from app.services.applied_bank_changes import (
    bank_change_approvers_since,
    bank_changes_behind_account,
)
from app.services.privacy_erasure import erase_subject
from app.services.privacy_export import build_dsar_bundle
from app.services.sanctions_adjudication import (
    latest_stored_screen,
    load_contexts,
    screened_inputs_hash,
    segregation_actors,
)
from app.services.vendor_merge import merge_vendors

TENANT = "a"
LONG_AGO = datetime.now(UTC) - timedelta(days=30)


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


async def _request(realdb, mk, vendor_id, *, account="111122223333", **kw) -> uuid.UUID:
    """A pending bank change, unless ``kw`` says otherwise."""
    async with mk() as s:
        req = VendorChangeRequest(
            **{
                "vendor_id": vendor_id,
                "organization_id": realdb.info(TENANT).org_id,
                "change_type": "bank_details",
                "status": "pending",
                "proposed_value": {"bank_details": {"account_number": account}},
                "requested_by_user_id": uuid.uuid4(),
                **kw,
            }
        )
        s.add(req)
        await s.commit()
        return req.id


async def _approved(realdb, mk, vendor_id, *, days_ago: int, recorded=True, **kw):
    """An approved bank change as the approval leaves it: ``recorded=False`` is
    one approved before migration 0197. Returns ``(id, its three people)``."""
    people = {
        "requested_by_user_id": uuid.uuid4(),
        "requester_provisioned_by_user_id": uuid.uuid4(),
        "reviewed_by_user_id": uuid.uuid4(),
    }
    at = datetime.now(UTC) - timedelta(days=days_ago)
    req_id = await _request(
        realdb,
        mk,
        vendor_id,
        status="approved",
        created_at=at,
        reviewed_at=at,
        applied_to_vendor_id=vendor_id if recorded else None,
        **people,
        **kw,
    )
    return req_id, set(people.values())


async def _get(mk, request_id) -> VendorChangeRequest:
    async with mk() as s:
        return await s.get(VendorChangeRequest, request_id)


async def _merge(mk, canonical, *duplicates) -> None:
    async with mk() as s:
        await merge_vendors(
            s,
            canonical_vendor_id=canonical,
            duplicate_vendor_ids=list(duplicates),
            merged_by_user_id=uuid.uuid4(),
        )
        await s.commit()


async def _forget(mk, *request_ids, **columns) -> None:
    """Make rows look as they did before a column existed."""
    async with mk() as s:
        await s.execute(
            update(VendorChangeRequest)
            .where(VendorChangeRequest.id.in_(request_ids))
            .values(**columns)
        )
        await s.commit()


async def _actors(mk, vendor_id) -> set[uuid.UUID]:
    """Who may not adjudicate, with the endpoint's and the queue's reading equal."""
    async with mk() as s:
        vendor = await s.get(Vendor, vendor_id)
        actors = await segregation_actors(s, vendor)
        ctx = (await load_contexts(s, [vendor]))[vendor_id]
        assert set().union(*(c.people for c in ctx.bank_changes)) == actors
        return actors


# ---------------------------------------------------------------------------
# Segregation
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_approval_records_the_vendor_it_changed_and_a_merge_keeps_it(realdb, mk):
    a = await _vendor(realdb, mk, "Applied Corp")
    c = await _vendor(realdb, mk, "Applied Ltd")
    before = await _request(realdb, mk, a)
    async with realdb.client(key=TENANT, role="admin") as client:
        r = await client.post(f"/api/vendors/change-requests/{before}/approve")
        assert r.status_code == 200, r.text
        # Raised for A, approved once it sat on C: applied to C.
        after = await _request(realdb, mk, a)
        await _merge(mk, c, a)
        r = await client.post(f"/api/vendors/change-requests/{after}/approve")
        assert r.status_code == 200, r.text
    first, second = await _get(mk, before), await _get(mk, after)
    assert (first.vendor_id, first.applied_to_vendor_id) == (c, a)
    assert (second.vendor_id, second.raised_for_vendor_id) == (c, a)
    assert second.applied_to_vendor_id == c


@pytest.mark.asyncio
async def test_a_rejected_request_records_no_applied_vendor(realdb, mk):
    a = await _vendor(realdb, mk, "Refused Corp")
    req_id = await _request(realdb, mk, a)
    async with realdb.client(key=TENANT, role="admin") as client:
        r = await client.post(f"/api/vendors/change-requests/{req_id}/reject")
    assert r.status_code == 200, r.text
    assert (await _get(mk, req_id)).applied_to_vendor_id is None


@pytest.mark.asyncio
@pytest.mark.parametrize("recorded", [True, False], ids=["recorded", "before-0197"])
async def test_a_duplicates_newer_change_does_not_replace_the_canonicals_people(
    realdb, mk, recorded
):
    """The gap: the duplicate's change is the newer of the two, and the people
    behind the canonical's account dropped out. Requests approved before the
    column are settled by the merge, for the canonical's own rows too."""
    dup = await _vendor(realdb, mk, "Newer Corp")
    canonical = await _vendor(realdb, mk, "Newer Ltd")
    own, own_people = await _approved(realdb, mk, canonical, days_ago=20, recorded=recorded)
    moved, moved_people = await _approved(realdb, mk, dup, days_ago=5, recorded=recorded)
    async with mk() as s:
        hash_before = await screened_inputs_hash(s, await s.get(Vendor, canonical))

    await _merge(mk, canonical, dup)

    assert (await _get(mk, own)).applied_to_vendor_id == canonical
    assert (await _get(mk, moved)).applied_to_vendor_id == dup
    assert await _actors(mk, canonical) == own_people
    # The retired vendor's own account keeps its people as well.
    assert await _actors(mk, dup) == moved_people
    async with mk() as s:
        # Nothing about the canonical's account changed, so a judgement on its
        # screen still stands.
        assert await screened_inputs_hash(s, await s.get(Vendor, canonical)) == hash_before
        assert await bank_change_approvers_since(s, canonical, since=LONG_AGO) == [
            (await _get(mk, own)).reviewed_by_user_id
        ]


@pytest.mark.asyncio
async def test_the_canonicals_approver_is_refused_the_clearing_after_a_merge(realdb, mk):
    """Through the endpoint: the CFO approved the canonical's account."""
    info = realdb.info(TENANT)
    ids = []
    async with realdb.client(key=TENANT, role="admin") as client:
        # Screened on create; the mock provider answers `review` for the first.
        for name in ("Adverse Media Test Co", "Plain Twin Co"):
            r = await client.post("/api/vendors", json={"name": name, "code": uuid.uuid4().hex[:8]})
            assert r.status_code == 201, r.text
            ids.append(uuid.UUID(r.json()["id"]))
    canonical, dup = ids
    own, _ = await _approved(realdb, mk, canonical, days_ago=20)
    await _forget(mk, own, reviewed_by_user_id=info.users["cfo"])
    await _approved(realdb, mk, dup, days_ago=5)
    await _merge(mk, canonical, dup)
    async with mk() as s:
        check = await latest_stored_screen(s, canonical)
    async with realdb.client(key=TENANT, role="cfo") as client:
        r = await client.post(
            f"/api/vendors/{canonical}/screening/adjudicate",
            json={
                "reason": "Different company, other registration number.",
                "sanctions_check_id": str(check.id),
            },
        )
    assert r.status_code == 403, r.text
    assert "put its current bank details in place" in r.json()["detail"]


@pytest.mark.asyncio
async def test_an_unknown_change_adds_its_people_and_drops_nobody(realdb, mk):
    """Approved and moved before the column: it may be the change behind the
    canonical's account or may not, so both sets of people are refused."""
    dup = await _vendor(realdb, mk, "Unknown Corp")
    canonical = await _vendor(realdb, mk, "Unknown Ltd")
    own, own_people = await _approved(realdb, mk, canonical, days_ago=20)
    moved, moved_people = await _approved(realdb, mk, dup, days_ago=5)
    await _merge(mk, canonical, dup)
    await _forget(mk, own, moved, applied_to_vendor_id=None, raised_for_vendor_id=None)

    assert await _actors(mk, canonical) == own_people | moved_people
    async with mk() as s:
        assert len(await bank_change_approvers_since(s, canonical, since=LONG_AGO)) == 2

    # Another merge cannot settle them: nothing says where they were applied.
    later = await _vendor(realdb, mk, "Unknown Inc")
    await _merge(mk, canonical, later)
    assert (await _get(mk, own)).applied_to_vendor_id is None
    assert (await _get(mk, moved)).applied_to_vendor_id is None

    # A change known to be the canonical's settles it: everything older is history.
    _, newest_people = await _approved(realdb, mk, canonical, days_ago=1)
    assert await _actors(mk, canonical) == newest_people


@pytest.mark.asyncio
async def test_a_vendor_never_merged_reads_its_latest_change_alone(realdb, mk):
    """No over-refusal: an unrecorded change that cannot have moved is certain."""
    vendor = await _vendor(realdb, mk, "Quiet Ltd")
    await _approved(realdb, mk, vendor, days_ago=20, recorded=False)
    latest, people = await _approved(realdb, mk, vendor, days_ago=5, recorded=False)
    assert await _actors(mk, vendor) == people
    async with mk() as s:
        [change] = (await bank_changes_behind_account(s, [vendor]))[vendor]
    assert change.id == latest


# ---------------------------------------------------------------------------
# Export and erasure
# ---------------------------------------------------------------------------


async def _export(realdb, mk, vendor_id) -> dict:
    async with mk() as tenant, realdb.control_sessionmaker()() as control:
        return await build_dsar_bundle(
            subject_type="vendor_contact",
            subject_id=vendor_id,
            organization_id=realdb.info(TENANT).org_id,
            control_db=control,
            tenant_db=tenant,
        )


async def _erase(realdb, mk, vendor_id):
    async with mk() as tenant, realdb.control_sessionmaker()() as control:
        result = await erase_subject(
            subject_type="vendor_contact",
            subject_id=vendor_id,
            organization_id=realdb.info(TENANT).org_id,
            control_db=control,
            tenant_db=tenant,
        )
        await tenant.commit()
        return result


def _ids(bundle) -> set[str]:
    return {r["id"] for r in bundle["vendor_change_requests"]}


@pytest.mark.asyncio
async def test_an_export_holds_the_requests_raised_for_or_applied_to_the_vendor(realdb, mk):
    dup = await _vendor(realdb, mk, "Export Corp")
    canonical = await _vendor(realdb, mk, "Export Ltd")
    own = await _request(realdb, mk, canonical, change_type="tax_id", proposed_value={})
    unrecorded = await _request(realdb, mk, canonical, status="rejected")
    await _forget(mk, unrecorded, raised_for_vendor_id=None)
    decided, _ = await _approved(realdb, mk, dup, days_ago=5)
    pending = await _request(realdb, mk, dup)
    await _merge(mk, canonical, dup)

    bundle = await _export(realdb, mk, canonical)
    assert _ids(bundle) == {str(own), str(unrecorded)}
    # What it leaves out is said, by the vendor whose export holds it.
    assert bundle["merged_vendor_change_requests"] == {str(dup): 2}
    bundle = await _export(realdb, mk, dup)
    assert _ids(bundle) == {str(decided), str(pending)}
    assert bundle["merged_vendor_change_requests"] == {}

    # Approved on the canonical: its account now, so in both exports.
    async with realdb.client(key=TENANT, role="admin") as client:
        r = await client.post(f"/api/vendors/change-requests/{pending}/approve")
        assert r.status_code == 200, r.text
    assert str(pending) in _ids(await _export(realdb, mk, canonical))
    assert str(pending) in _ids(await _export(realdb, mk, dup))

    # The duplicate is gone: no other export can hold them.
    async with mk() as s:
        await s.delete(await s.get(Vendor, dup))
        await s.commit()
    bundle = await _export(realdb, mk, canonical)
    assert _ids(bundle) == {str(i) for i in (own, unrecorded, decided, pending)}
    assert bundle["merged_vendor_change_requests"] == {}


@pytest.mark.asyncio
async def test_erasing_a_merged_duplicate_reaches_its_moved_requests(realdb, mk):
    dup = await _vendor(realdb, mk, "Erase Corp")
    canonical = await _vendor(realdb, mk, "Erase Ltd")
    own, _ = await _approved(realdb, mk, canonical, days_ago=9)
    decided, _ = await _approved(realdb, mk, dup, days_ago=5)
    pending = await _request(realdb, mk, dup)
    await _merge(mk, canonical, dup)

    result = await _erase(realdb, mk, dup)

    assert result.closed_change_requests == [(pending, canonical, "bank_details")]
    for req_id, status in ((decided, "approved"), (pending, "rejected")):
        req = await _get(mk, req_id)
        assert (req.proposed_value, req.status) == ({}, status)
    # The dual-control record stays, and the canonical's own request is untouched.
    assert (await _get(mk, decided)).applied_to_vendor_id == dup
    assert (await _get(mk, own)).proposed_value != {}


@pytest.mark.asyncio
async def test_erasing_the_canonical_still_reaches_every_request_on_it(realdb, mk):
    dup = await _vendor(realdb, mk, "Sweep Corp")
    canonical = await _vendor(realdb, mk, "Sweep Ltd")
    pending = await _request(realdb, mk, dup)
    await _merge(mk, canonical, dup)
    await _erase(realdb, mk, canonical)
    req = await _get(mk, pending)
    assert (req.proposed_value, req.status) == ({}, "rejected")


# ---------------------------------------------------------------------------
# Lock order
# ---------------------------------------------------------------------------


async def _until_blocked_by(mk, session, task) -> None:
    """Return once ``task``'s backend is waiting on a lock ``session`` holds."""
    pid = (await session.execute(text("SELECT pg_backend_pid()"))).scalar_one()
    waiting = text("SELECT count(*) FROM pg_stat_activity WHERE :pid = ANY(pg_blocking_pids(pid))")
    async with asyncio.timeout(20), mk() as watcher:
        while not (await watcher.execute(waiting, {"pid": pid})).scalar_one():
            assert not task.done(), await task
            await watcher.rollback()  # the view is read once per transaction
            await asyncio.sleep(0.02)


@pytest.mark.asyncio
@pytest.mark.parametrize("send_vendor", [True, False], ids=["page", "bare"])
async def test_an_approval_waits_for_a_merge_instead_of_deadlocking(realdb, mk, send_vendor):
    """The merge holds the vendors and has not moved the request yet. The old
    order took the request here and waited for the vendor, so the merge's next
    step waited for the approval and Postgres killed one of them."""
    dup = await _vendor(realdb, mk, "Deadlock Corp")
    canonical = await _vendor(realdb, mk, "Deadlock Ltd", bank_details={"bank_name": "Kept"})
    req_id = await _request(realdb, mk, dup)
    body = {"vendor_id": str(dup)} if send_vendor else None
    async with mk() as merging, realdb.client(key=TENANT, role="admin") as client:
        await merging.execute(
            select(Vendor.id).where(Vendor.id.in_([dup, canonical])).with_for_update()
        )
        approving = asyncio.create_task(
            client.post(f"/api/vendors/change-requests/{req_id}/approve", json=body)
        )
        await _until_blocked_by(mk, merging, approving)
        await merge_vendors(
            merging,
            canonical_vendor_id=canonical,
            duplicate_vendor_ids=[dup],
            merged_by_user_id=None,
        )
        await merging.commit()
        r = await approving
    assert r.status_code == 409, r.text
    assert r.json()["detail"]["code"] == "vendor_change_vendor_merged"
    req = await _get(mk, req_id)
    assert (req.vendor_id, req.status) == (canonical, "pending")
    async with mk() as s:
        assert (await s.get(Vendor, canonical)).bank_details == {"bank_name": "Kept"}


@pytest.mark.asyncio
async def test_a_merge_takes_the_requests_in_the_order_an_erasure_does(realdb, mk):
    """An erasure of a duplicate merged earlier locks its requests, by id, on a
    vendor it does not hold. The merge must queue behind the lowest one before
    it holds any other, or each could hold what the other waits for."""
    dup = await _vendor(realdb, mk, "Order Corp")
    canonical = await _vendor(realdb, mk, "Order Ltd")
    ids = [(await _approved(realdb, mk, dup, days_ago=9 - n))[0] for n in range(3)]
    # The merge writes these rows in the order they are stored; only the lock
    # taken first follows the ids.
    first, *rest = sorted(ids)
    async with mk() as erasing:
        await erasing.execute(
            select(VendorChangeRequest.id).where(VendorChangeRequest.id == first).with_for_update()
        )
        merging = asyncio.create_task(_merge(mk, canonical, dup))
        await _until_blocked_by(mk, erasing, merging)
        async with asyncio.timeout(10):
            await erasing.execute(
                select(VendorChangeRequest.id)
                .where(VendorChangeRequest.id.in_(rest))
                .order_by(VendorChangeRequest.id)
                .with_for_update()
            )
        await erasing.commit()
        await merging
    for req_id in ids:
        assert (await _get(mk, req_id)).vendor_id == canonical


@pytest.mark.asyncio
async def test_a_rejection_holding_the_request_lets_a_merge_wait_and_finish(realdb, mk):
    """Reject never locks a vendor, so it cannot close the circle."""
    dup = await _vendor(realdb, mk, "Decline Corp")
    canonical = await _vendor(realdb, mk, "Decline Ltd")
    req_id = await _request(realdb, mk, dup)
    async with mk() as merging, realdb.client(key=TENANT, role="admin") as client:
        await merging.execute(
            select(Vendor.id).where(Vendor.id.in_([dup, canonical])).with_for_update()
        )
        async with asyncio.timeout(20):
            r = await client.post(f"/api/vendors/change-requests/{req_id}/reject")
        assert r.status_code == 200, r.text
        await merge_vendors(
            merging,
            canonical_vendor_id=canonical,
            duplicate_vendor_ids=[dup],
            merged_by_user_id=None,
        )
        await merging.commit()
    req = await _get(mk, req_id)
    assert (req.vendor_id, req.status) == (canonical, "rejected")


@pytest.mark.asyncio
async def test_two_approvals_of_one_request_apply_it_once(realdb, mk):
    vendor = await _vendor(realdb, mk, "Twice Ltd")
    req_id = await _request(realdb, mk, vendor)
    url = f"/api/vendors/change-requests/{req_id}/approve"
    async with realdb.client(key=TENANT, role="admin") as client:
        answers = await asyncio.gather(client.post(url), client.post(url))
    assert sorted(r.status_code for r in answers) == [200, 409]

"""A merged duplicate's erasure lists what it could not attribute (decisions §954).

A change request staged before migration 0191 records no vendor it was raised
for, so once a merge moves it onto the canonical nothing says whether it was the
duplicate's. Erasing the duplicate leaves it, and names it (ids and codes only)
in the result, the response and the erasure's audit row, for a person to check.
The request history row keeps the same list (decisions §964), so an admin who
comes back to the page still sees which requests to check. Real Postgres, but
for the database-free cases on the helpers that store and read it.
"""

from __future__ import annotations

import json
import uuid
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import select, update

from app.models.data_subject_request import (
    REQUEST_ERASURE,
    SUBJECT_VENDOR_CONTACT,
    DataSubjectRequest,
)
from app.models.vendor import Vendor
from app.models.vendor_change_request import VendorChangeRequest
from app.models.workflow import AuditLog
from app.services.privacy_erasure import erase_subject
from app.services.unattributed_change_requests import (
    HISTORY_KEY,
    UnattributedChangeRequest,
    history_record_counts,
    merged_into_chain,
    recorded_on_history,
)
from app.services.vendor_merge import merge_vendors

TENANT = "a"
ACCOUNT = "999988887777"
LONG_AGO = datetime.now(UTC) - timedelta(days=30)


@pytest.fixture
def mk(realdb):
    return realdb.sessionmaker(TENANT)


async def _vendor(realdb, mk, name: str) -> uuid.UUID:
    async with mk() as s:
        vendor = Vendor(
            name=name,
            organization_id=realdb.info(TENANT).org_id,
            status="active",
            source="manual",
            email=f"{uuid.uuid4().hex[:8]}@example.com",
        )
        s.add(vendor)
        await s.commit()
        return vendor.id


async def _request(realdb, mk, vendor_id, **kw) -> uuid.UUID:
    async with mk() as s:
        req = VendorChangeRequest(
            **{
                "vendor_id": vendor_id,
                "organization_id": realdb.info(TENANT).org_id,
                "change_type": "bank_details",
                "status": "pending",
                "proposed_value": {"bank_details": {"account_number": ACCOUNT}},
                "requested_by_user_id": uuid.uuid4(),
                "created_at": LONG_AGO,
                **kw,
            }
        )
        s.add(req)
        await s.commit()
        return req.id


async def _merge(mk, canonical, *duplicates) -> None:
    async with mk() as s:
        await merge_vendors(
            s,
            canonical_vendor_id=canonical,
            duplicate_vendor_ids=list(duplicates),
            merged_by_user_id=uuid.uuid4(),
        )
        await s.commit()


async def _before_0191(mk, *request_ids) -> None:
    """Make rows look as a request staged before migration 0191 does."""
    async with mk() as s:
        await s.execute(
            update(VendorChangeRequest)
            .where(VendorChangeRequest.id.in_(request_ids))
            .values(raised_for_vendor_id=None)
        )
        await s.commit()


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


def _ids(result) -> list[uuid.UUID]:
    return [r.request_id for r in result.unattributed_change_requests]


@pytest.mark.asyncio
async def test_a_moved_request_with_no_origin_is_listed_and_left(realdb, mk):
    dup = await _vendor(realdb, mk, "Unknown Corp")
    canonical = await _vendor(realdb, mk, "Unknown Ltd")
    moved = await _request(realdb, mk, dup)
    canonicals_own = await _request(
        realdb, mk, canonical, change_type="tax_id", proposed_value={"tax_id": "12-3456789"}
    )
    await _merge(mk, canonical, dup)
    # Both staged before 0191: the merge could not have recorded either.
    await _before_0191(mk, moved, canonicals_own)
    # Staged on the canonical after the merge: no merge can have moved it.
    later = await _request(
        realdb,
        mk,
        canonical,
        change_type="email",
        proposed_value={"email": "later@example.com"},
        created_at=datetime.now(UTC) + timedelta(hours=1),
    )
    await _before_0191(mk, later)

    result = await _erase(realdb, mk, dup)

    # Either could have been the duplicate's: both are listed.
    assert sorted(_ids(result)) == sorted([moved, canonicals_own])
    assert {r.vendor_id for r in result.unattributed_change_requests} == {canonical}
    assert result.record_counts["change_requests_origin_unknown"] == 2
    # Listed, not cleared: the erasure cannot tell they were the duplicate's.
    for req_id in (moved, canonicals_own, later):
        req = await _get(mk, req_id)
        assert req.proposed_value != {}
        assert req.status == "pending"


async def _get(mk, request_id) -> VendorChangeRequest:
    async with mk() as s:
        return await s.get(VendorChangeRequest, request_id)


@pytest.mark.asyncio
async def test_a_recorded_origin_or_an_erased_request_is_not_listed(realdb, mk):
    dup = await _vendor(realdb, mk, "Recorded Corp")
    canonical = await _vendor(realdb, mk, "Recorded Ltd")
    recorded = await _request(realdb, mk, dup)
    erased = await _request(realdb, mk, dup, status="rejected", proposed_value={})
    await _merge(mk, canonical, dup)
    await _before_0191(mk, erased)

    result = await _erase(realdb, mk, dup)

    assert _ids(result) == []
    assert "change_requests_origin_unknown" not in result.record_counts
    # The recorded one was the duplicate's, and the erasure reached it (§917).
    req = await _get(mk, recorded)
    assert (req.proposed_value, req.status) == ({}, "rejected")


@pytest.mark.asyncio
async def test_a_vendor_never_merged_lists_nothing(realdb, mk):
    vendor = await _vendor(realdb, mk, "Alone Ltd")
    own = await _request(realdb, mk, vendor)
    await _before_0191(mk, own)
    result = await _erase(realdb, mk, vendor)
    assert _ids(result) == []
    assert "change_requests_origin_unknown" not in result.record_counts


@pytest.mark.asyncio
async def test_the_canonicals_later_merge_is_followed(realdb, mk):
    """D went into C, and C later into E: what D proposed may be on E now."""
    dup = await _vendor(realdb, mk, "Chain D")
    middle = await _vendor(realdb, mk, "Chain C")
    end = await _vendor(realdb, mk, "Chain E")
    moved = await _request(realdb, mk, dup)
    await _merge(mk, middle, dup)
    await _merge(mk, end, middle)
    await _before_0191(mk, moved)

    async with mk() as s:
        assert await merged_into_chain(s, dup) == [middle, end]
    result = await _erase(realdb, mk, dup)
    assert _ids(result) == [moved]
    assert result.unattributed_change_requests[0].vendor_id == end


@pytest.mark.asyncio
async def test_a_merge_known_only_from_its_audit_row_is_followed(realdb, mk):
    """A merge older than migration 0128 left no pointer on the vendor."""
    dup = await _vendor(realdb, mk, "Audited Corp")
    canonical = await _vendor(realdb, mk, "Audited Ltd")
    moved = await _request(realdb, mk, dup)
    await _merge(mk, canonical, dup)
    await _before_0191(mk, moved)
    async with mk() as s:
        await s.execute(
            update(Vendor)
            .where(Vendor.id == dup)
            .values(merged_into_vendor_id=None, merged_by_user_id=None, merged_at=None)
        )
        s.add(
            AuditLog(
                organization_id=realdb.info(TENANT).org_id,
                actor_id=uuid.uuid4(),
                action="vendor.merged",
                entity_type="vendor",
                entity_id=canonical,
                details={
                    "canonical_vendor_id": str(canonical),
                    "duplicate_vendor_ids": [str(dup)],
                    "total_reassigned": 1,
                },
            )
        )
        await s.commit()

    result = await _erase(realdb, mk, dup)
    assert _ids(result) == [moved]


@pytest.mark.asyncio
async def test_the_route_returns_and_audits_the_list_without_values(realdb, mk):
    dup = await _vendor(realdb, mk, "Route Corp")
    canonical = await _vendor(realdb, mk, "Route Ltd")
    moved = await _request(realdb, mk, dup)
    await _merge(mk, canonical, dup)
    await _before_0191(mk, moved)

    async with realdb.client(key=TENANT, role="admin") as client:
        r = await client.post(
            "/api/privacy/erasure",
            json={"subject_type": "vendor_contact", "identifier": str(dup), "confirm": True},
        )
    assert r.status_code == 200, r.text
    expected = {
        "request_id": str(moved),
        "vendor_id": str(canonical),
        "change_type": "bank_details",
        "status": "pending",
    }
    body = r.json()
    assert body["unattributed_change_requests"] == [expected]
    assert body["record_counts"]["change_requests_origin_unknown"] == 1
    assert ACCOUNT not in r.text

    async with mk() as s:
        (row,) = (
            (
                await s.execute(
                    select(AuditLog).where(
                        AuditLog.action == "privacy.erasure",
                        AuditLog.entity_id == uuid.UUID(body["request_id"]),
                    )
                )
            )
            .scalars()
            .all()
        )
    assert row.details["unattributed_change_requests"] == [expected]
    assert ACCOUNT not in json.dumps(row.details)


@pytest.mark.asyncio
async def test_the_history_keeps_the_list_after_the_page_is_left(realdb, mk):
    """Decisions §964: the history row names the requests, not only their count."""
    dup = await _vendor(realdb, mk, "History Corp")
    canonical = await _vendor(realdb, mk, "History Ltd")
    moved = await _request(realdb, mk, dup)
    await _merge(mk, canonical, dup)
    await _before_0191(mk, moved)

    async with realdb.client(key=TENANT, role="admin") as client:
        r = await client.post(
            "/api/privacy/erasure",
            json={"subject_type": "vendor_contact", "identifier": str(dup), "confirm": True},
        )
        assert r.status_code == 200, r.text
        # The response's counts stay counts: the list is its own field.
        assert HISTORY_KEY not in r.json()["record_counts"]
        listed = await client.get("/api/privacy/requests")
    assert listed.status_code == 200, listed.text
    (row,) = [q for q in listed.json()["requests"] if q["id"] == r.json()["request_id"]]
    assert row["unattributed_change_requests"] == [
        {
            "request_id": str(moved),
            "vendor_id": str(canonical),
            "change_type": "bank_details",
            "status": "pending",
        }
    ]
    assert row["record_counts"]["change_requests_origin_unknown"] == 1
    assert HISTORY_KEY not in row["record_counts"]
    assert ACCOUNT not in listed.text

    # Stored on the row itself, ids and codes only.
    async with mk() as s:
        stored = await s.get(DataSubjectRequest, uuid.UUID(row["id"]))
    assert stored.record_counts[HISTORY_KEY][0]["request_id"] == str(moved)
    assert ACCOUNT not in json.dumps(stored.record_counts)


@pytest.mark.asyncio
async def test_a_history_row_from_before_keeps_its_count_and_no_list(realdb, mk):
    async with mk() as s:
        row = DataSubjectRequest(
            organization_id=realdb.info(TENANT).org_id,
            request_type=REQUEST_ERASURE,
            subject_type=SUBJECT_VENDOR_CONTACT,
            subject_id=uuid.uuid4(),
            status="completed",
            completed_at=datetime.now(UTC),
            record_counts={"vendors": 1, "change_requests_origin_unknown": 2},
        )
        s.add(row)
        await s.commit()
        row_id = str(row.id)
    async with realdb.client(key=TENANT, role="admin") as client:
        listed = await client.get("/api/privacy/requests")
    assert listed.status_code == 200, listed.text
    (item,) = [q for q in listed.json()["requests"] if q["id"] == row_id]
    assert item["unattributed_change_requests"] is None
    assert item["record_counts"] == {"vendors": 1, "change_requests_origin_unknown": 2}


def test_history_record_counts_adds_the_list_only_when_there_is_one():
    counts = {"vendors": 1}
    assert history_record_counts(counts, []) is counts
    req = UnattributedChangeRequest(
        request_id=uuid.uuid4(), vendor_id=uuid.uuid4(), change_type="tax_id", status="approved"
    )
    stored = history_record_counts(counts, [req])
    assert stored == {"vendors": 1, HISTORY_KEY: [req.as_detail()]}
    assert counts == {"vendors": 1}  # the response's counts are not changed


def test_recorded_on_history_reads_back_only_the_named_fields():
    assert recorded_on_history(None) == (None, None)
    assert recorded_on_history({"vendors": 1}) == ({"vendors": 1}, None)
    request_id = str(uuid.uuid4())
    counts, listed = recorded_on_history(
        {
            "change_requests_origin_unknown": 1,
            HISTORY_KEY: [
                {
                    "request_id": request_id,
                    "vendor_id": "v",
                    "change_type": "email",
                    "status": "pending",
                    "extra": "dropped",
                },
                {"no_id": True},
                "not a dict",
            ],
        }
    )
    assert counts == {"change_requests_origin_unknown": 1}
    assert listed == [
        {"request_id": request_id, "vendor_id": "v", "change_type": "email", "status": "pending"}
    ]

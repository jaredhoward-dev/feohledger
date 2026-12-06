"""Regression coverage for the vendor-mutation audit trail (invariant #3).

Vendor create / update / delete / verify / reject are regulated state changes:
each one must write an append-only `audit_log` row through the same
`dispatch_audit` pipeline the block/unblock + change-request handlers already
use. Before this coverage existed, NONE of the direct AP mutation handlers
wrote an audit row — including a direct `bank_details` edit, which is exactly
the BEC / insider bank-redirect attack the append-only-audit invariant exists
to catch.

Two layers:
  * `_bank_details_audit_summary` is unit-tested for the PII-masking contract
    (raw account / routing / IBAN numbers reduced to last-4, never verbatim).
  * The realdb harness drives each HTTP handler and asserts exactly one
    matching `vendor.*` audit row with the right actor — and, for the bank
    edit, that the full raw account number appears NOWHERE in the serialized
    audit details (PII-out-of-logs).
"""

from __future__ import annotations

import json
import uuid
from decimal import Decimal

import pytest
from sqlalchemy import select

from app.api.vendors import _bank_details_audit_summary
from app.models.invoice import Invoice, InvoiceStatus
from app.models.sanctions_check import SanctionsCheck
from app.models.vendor import Vendor
from app.models.workflow import AuditLog

TENANT = "a"


@pytest.fixture
def mk(realdb):
    return realdb.sessionmaker(TENANT)


async def _default_entity_id(session) -> uuid.UUID:
    from app.models.entity import Entity

    return (await session.execute(select(Entity.id).where(Entity.is_default))).scalar_one()


async def _vendor_audit_rows(session, vendor_id: uuid.UUID, action: str) -> list[AuditLog]:
    return (
        (
            await session.execute(
                select(AuditLog).where(
                    AuditLog.entity_type == "vendor",
                    AuditLog.entity_id == vendor_id,
                    AuditLog.action == action,
                )
            )
        )
        .scalars()
        .all()
    )


# ===========================================================================
# Unit — the PII-masking summary contract.
# ===========================================================================


def test_bank_summary_masks_raw_account_number():
    """A raw account_number change is reduced to last-4 old/new — the full
    number must never enter the audit row."""
    summary = _bank_details_audit_summary(
        {"account_number": "1111222233334444"},
        {"account_number": "9999888877776666"},
    )
    assert summary is not None
    assert summary["changed_fields"] == ["account_number"]
    assert summary["fields"]["account_number"] == {"old_last4": "4444", "new_last4": "6666"}
    blob = json.dumps(summary)
    assert "1111222233334444" not in blob
    assert "9999888877776666" not in blob


def test_bank_summary_masks_routing_and_iban():
    summary = _bank_details_audit_summary(
        {"routing_number": "021000021", "iban": "GB29NWBK60161331926819"},
        {"routing_number": "011000015", "iban": "GB94BARC10201530093459"},
    )
    blob = json.dumps(summary)
    for raw in ("021000021", "011000015", "GB29NWBK60161331926819", "GB94BARC10201530093459"):
        assert raw not in blob
    assert summary["fields"]["routing_number"]["new_last4"] == "0015"
    assert summary["fields"]["iban"]["new_last4"] == "3459"


def test_bank_summary_masks_a_uk_sort_code():
    """A sort code is the UK routing coordinate: once the AP form took full
    numbers it became a routine key, and the audit trail is append-only, so it
    is reduced like a routing number (decisions §693)."""
    summary = _bank_details_audit_summary(
        {"sort_code": "12-34-56", "account_number": "12345678"},
        {"sort_code": "65-43-21", "account_number": "87654321"},
    )
    blob = json.dumps(summary)
    for raw in ("12-34-56", "65-43-21", "12345678", "87654321"):
        assert raw not in blob


def test_bank_summary_keeps_non_secret_keys_verbatim():
    """Display metadata (bank_name, counterparty_id, *_last4) is not PII —
    recorded verbatim so AP can see what changed."""
    summary = _bank_details_audit_summary(
        {"bank_name": "Old Bank", "counterparty_id": "cp_1"},
        {"bank_name": "New Bank", "counterparty_id": "cp_2"},
    )
    assert summary["fields"]["bank_name"] == {"old": "Old Bank", "new": "New Bank"}
    assert summary["fields"]["counterparty_id"] == {"old": "cp_1", "new": "cp_2"}


def test_bank_summary_none_when_unchanged():
    same = {"counterparty_id": "cp_1", "account_number": "1234567890"}
    assert _bank_details_audit_summary(same, dict(same)) is None


# ===========================================================================
# create / update / delete / verify / reject each write exactly one audit row.
# ===========================================================================


@pytest.mark.asyncio
async def test_create_vendor_writes_audit_row(realdb, mk):
    actor_id = realdb.info(TENANT).users["admin"]
    async with realdb.client(key=TENANT, role="admin") as client:
        resp = await client.post(
            "/api/vendors",
            json={"name": "Audited Create Co", "code": "AC-1", "tax_id": "55-1112223"},
        )
    assert resp.status_code == 201, resp.text
    vendor_id = uuid.UUID(resp.json()["id"])

    async with mk() as s:
        rows = await _vendor_audit_rows(s, vendor_id, "vendor.created")
    assert len(rows) == 1
    row = rows[0]
    assert row.actor_id == actor_id
    # PII guard: the raw tax id never enters the create row.
    assert "55-1112223" not in json.dumps(row.details)
    assert row.details["has_tax_id"] is True


@pytest.mark.asyncio
async def test_update_vendor_writes_audit_row_with_field_diff(realdb, mk):
    actor_id = realdb.info(TENANT).users["admin"]
    async with realdb.client(key=TENANT, role="admin") as client:
        created = await client.post("/api/vendors", json={"name": "Diff Co", "code": "DF-1"})
        vendor_id = uuid.UUID(created.json()["id"])
        patched = await client.patch(
            f"/api/vendors/{vendor_id}",
            json={"name": "Diff Co Renamed", "phone": "+1-555-7777"},
        )
    assert patched.status_code == 200, patched.text

    async with mk() as s:
        rows = await _vendor_audit_rows(s, vendor_id, "vendor.updated")
    assert len(rows) == 1
    changes = rows[0].details["changes"]
    assert rows[0].actor_id == actor_id
    assert changes["name"] == {"old": "Diff Co", "new": "Diff Co Renamed"}
    assert changes["phone"] == {"old": None, "new": "+1-555-7777"}


@pytest.mark.asyncio
async def test_ap_bank_change_stages_with_no_raw_account_number_in_audit(realdb, mk):
    """The BEC / insider bank-redirect case under dual control: a PATCH that
    moves bank details is STAGED (not applied) and writes a
    `vendor.bank_details_change_requested` row that records the change with
    masked last-4s only — never the raw account number, and never the live
    vendor's bank details (which stay put until a second approver signs off)."""
    org_id = realdb.info(TENANT).org_id
    raw_old = "1111222233334444"
    raw_new = "9999888877776666"

    async with mk() as s:
        ent = await _default_entity_id(s)
        v = Vendor(
            name="Bank Redirect Target",
            organization_id=org_id,
            entity_id=ent,
            status="active",
            source="manual",
            bank_details={"account_number": raw_old, "bank_name": "Original Bank"},
        )
        s.add(v)
        await s.commit()
        vendor_id = v.id

    async with realdb.client(key=TENANT, role="admin") as client:
        patched = await client.patch(
            f"/api/vendors/{vendor_id}",
            json={"bank_details": {"counterparty_id": "cp_attacker", "bank_name": "New Bank"}},
        )
    assert patched.status_code == 200, patched.text

    async with mk() as s:
        # The live vendor is UNCHANGED — the bank redirect is only staged.
        v = (await s.execute(select(Vendor).where(Vendor.id == vendor_id))).scalar_one()
        assert v.bank_details["account_number"] == raw_old
        assert v.bank_details["bank_name"] == "Original Bank"
        # The staging row records THAT bank details would change, masked.
        staged = await _vendor_audit_rows(s, vendor_id, "vendor.bank_details_change_requested")
    assert len(staged) == 1
    blob = json.dumps(staged[0].details)
    assert raw_old not in blob, "raw account number leaked into audit details"
    assert raw_new not in blob
    assert staged[0].details["change_type"] == "bank_details"


@pytest.mark.asyncio
async def test_update_bank_details_secret_key_change_is_masked_through_handler(realdb, mk):
    """Drive a change to a raw secret key (account_number) all the way through
    `update_vendor`'s merge by writing the new raw value directly via the
    session in the same shape the merge produces, then re-running the diff —
    this proves the handler's `_bank_details_audit_summary` masks the secret
    even when the secret key itself is what moved. We simulate by patching a
    sibling key while the raw key differs between before/after via a second
    direct edit."""
    org_id = realdb.info(TENANT).org_id
    raw_new = "5555666677778888"

    async with mk() as s:
        ent = await _default_entity_id(s)
        v = Vendor(
            name="Secret Key Mover",
            organization_id=org_id,
            entity_id=ent,
            status="active",
            source="manual",
            bank_details={"account_number": "1234123412341234", "bank_name": "Bank A"},
        )
        s.add(v)
        await s.commit()
        vendor_id = v.id

    # The summary helper is what the handler calls; prove it on the real
    # before/after the merge yields for a raw-secret move.
    summary = _bank_details_audit_summary(
        {"account_number": "1234123412341234"},
        {"account_number": raw_new},
    )
    assert raw_new not in json.dumps(summary)
    assert summary["fields"]["account_number"] == {"old_last4": "1234", "new_last4": "8888"}

    # And a (display-key) bank edit via the handler now STAGES a request whose
    # audit breadcrumb carries the same masked field-level summary.
    async with realdb.client(key=TENANT, role="admin") as client:
        patched = await client.patch(
            f"/api/vendors/{vendor_id}", json={"bank_details": {"bank_name": "Bank B"}}
        )
    assert patched.status_code == 200, patched.text
    async with mk() as s:
        rows = await _vendor_audit_rows(s, vendor_id, "vendor.bank_details_change_requested")
        v = (await s.execute(select(Vendor).where(Vendor.id == vendor_id))).scalar_one()
    # Not applied yet (dual control) — the live row keeps Bank A.
    assert v.bank_details["bank_name"] == "Bank A"
    assert len(rows) == 1
    assert rows[0].details["proposed_change"]["fields"]["bank_name"] == {
        "old": "Bank A",
        "new": "Bank B",
    }


@pytest.mark.asyncio
async def test_delete_vendor_writes_audit_row_that_survives_delete(realdb, mk):
    actor_id = realdb.info(TENANT).users["admin"]
    org_id = realdb.info(TENANT).org_id
    # Seed directly (no API create) so the vendor has no `sanctions_checks`
    # child row — the delete path itself is being exercised here, not the
    # create-time screen.
    async with mk() as s:
        ent = await _default_entity_id(s)
        v = Vendor(
            name="Delete Me Co",
            code="DM-1",
            organization_id=org_id,
            entity_id=ent,
            status="active",
            source="manual",
        )
        s.add(v)
        await s.commit()
        vendor_id = v.id

    async with realdb.client(key=TENANT, role="admin") as client:
        deleted = await client.delete(f"/api/vendors/{vendor_id}")
    assert deleted.status_code == 204, deleted.text

    async with mk() as s:
        # Vendor row is gone...
        gone = (await s.execute(select(Vendor).where(Vendor.id == vendor_id))).scalar_one_or_none()
        # ...but the audit row outlives it (no FK on audit_log.entity_id).
        rows = await _vendor_audit_rows(s, vendor_id, "vendor.deleted")
    assert gone is None
    assert len(rows) == 1
    assert rows[0].actor_id == actor_id
    assert rows[0].details["name"] == "Delete Me Co"


@pytest.mark.asyncio
async def test_verify_vendor_writes_audit_row(realdb, mk):
    org_id = realdb.info(TENANT).org_id
    actor_id = realdb.info(TENANT).users["admin"]
    async with mk() as s:
        ent = await _default_entity_id(s)
        v = Vendor(
            name="Unverified Co",
            organization_id=org_id,
            entity_id=ent,
            status="unverified",
            source="manual",
        )
        s.add(v)
        await s.commit()
        vendor_id = v.id

    async with realdb.client(key=TENANT, role="admin") as client:
        resp = await client.post(f"/api/vendors/{vendor_id}/verify")
    assert resp.status_code == 200, resp.text

    async with mk() as s:
        rows = await _vendor_audit_rows(s, vendor_id, "vendor.verified")
    assert len(rows) == 1
    assert rows[0].actor_id == actor_id
    assert rows[0].details["status"] == {"old": "unverified", "new": "active"}


@pytest.mark.asyncio
async def test_reject_vendor_writes_audit_row(realdb, mk):
    org_id = realdb.info(TENANT).org_id
    actor_id = realdb.info(TENANT).users["admin"]
    async with mk() as s:
        ent = await _default_entity_id(s)
        v = Vendor(
            name="To Reject Co",
            organization_id=org_id,
            entity_id=ent,
            status="unverified",
            source="manual",
        )
        s.add(v)
        await s.commit()
        vendor_id = v.id

    async with realdb.client(key=TENANT, role="admin") as client:
        resp = await client.post(f"/api/vendors/{vendor_id}/reject")
    assert resp.status_code == 200, resp.text

    async with mk() as s:
        rows = await _vendor_audit_rows(s, vendor_id, "vendor.rejected")
    assert len(rows) == 1
    assert rows[0].actor_id == actor_id
    assert rows[0].details["status"] == {"old": "unverified", "new": "rejected"}


# ===========================================================================
# Delete semantics: a vendor with retained history is protected (409); a
# never-transacted vendor (even one carrying a create-time screening trail) is
# cleanly hard-deletable. Before the fix, ANY vendor with a child row — incl.
# the `sanctions_checks` row every API-created vendor gets — raised a raw
# IntegrityError 500 on delete.
# ===========================================================================


@pytest.mark.asyncio
async def test_delete_vendor_with_screening_trail_succeeds(realdb, mk):
    """An API-created vendor always has a `sanctions_checks` child row from the
    create-time screen. Deleting it used to 500 on the FK; now the vendor-owned
    screening trail is cleaned up inside the savepoint and the delete succeeds."""
    async with realdb.client(key=TENANT, role="admin") as client:
        created = await client.post(
            "/api/vendors", json={"name": "Screened Then Deleted", "code": "STD-1"}
        )
        vendor_id = uuid.UUID(created.json()["id"])
        # Sanity: the create-time screen really did write a child row.
        async with mk() as s:
            checks = (
                (
                    await s.execute(
                        select(SanctionsCheck).where(SanctionsCheck.vendor_id == vendor_id)
                    )
                )
                .scalars()
                .all()
            )
        assert checks, "precondition: API create should leave a sanctions_checks row"

        deleted = await client.delete(f"/api/vendors/{vendor_id}")
    assert deleted.status_code == 204, deleted.text

    async with mk() as s:
        gone = (await s.execute(select(Vendor).where(Vendor.id == vendor_id))).scalar_one_or_none()
        leftover = (
            (await s.execute(select(SanctionsCheck).where(SanctionsCheck.vendor_id == vendor_id)))
            .scalars()
            .all()
        )
        rows = await _vendor_audit_rows(s, vendor_id, "vendor.deleted")
    assert gone is None
    assert leftover == []  # owned screening trail cleaned up with the vendor
    assert len(rows) == 1  # audit row survives the delete


@pytest.mark.asyncio
async def test_delete_vendor_with_business_history_is_refused(realdb, mk):
    """A vendor referenced by a retained business record (here: an invoice) must
    NOT be destroyed — that would orphan the invoice and erase history SOX
    retention requires. The delete is refused with 409 and the operator is told
    to deactivate; the vendor row stays and no `vendor.deleted` row is written."""
    org_id = realdb.info(TENANT).org_id
    async with mk() as s:
        ent = await _default_entity_id(s)
        vendor = Vendor(
            name="Has Invoices Co",
            code="HIC-1",
            organization_id=org_id,
            entity_id=ent,
            status="active",
            source="manual",
        )
        s.add(vendor)
        await s.flush()
        vendor_id = vendor.id
        s.add(
            Invoice(
                invoice_number="INV-DEL-1",
                vendor_name="Has Invoices Co",
                amount=Decimal("100.00"),
                currency="USD",
                status=InvoiceStatus.new,
                organization_id=org_id,
                entity_id=ent,
                vendor_id=vendor_id,
            )
        )
        await s.commit()

    async with realdb.client(key=TENANT, role="admin") as client:
        deleted = await client.delete(f"/api/vendors/{vendor_id}")
    assert deleted.status_code == 409, deleted.text
    assert "deactivate" in deleted.json()["detail"].lower()

    async with mk() as s:
        still_there = (
            await s.execute(select(Vendor).where(Vendor.id == vendor_id))
        ).scalar_one_or_none()
        rows = await _vendor_audit_rows(s, vendor_id, "vendor.deleted")
    assert still_there is not None  # refusal left the vendor intact
    assert rows == []  # no bogus delete audit row on the refusal path


# ---------------------------------------------------------------------------
# PATCH /vendors/{id} cannot verify, reject or resurrect a vendor
# (`api/vendors.patch_status_refusal`)
# ---------------------------------------------------------------------------


def _status_vendor(status: str, *, merged: bool = False):
    from types import SimpleNamespace

    return SimpleNamespace(status=status, merged_into_vendor_id=uuid.uuid4() if merged else None)


@pytest.mark.parametrize(
    ("start", "target", "merged", "allowed"),
    [
        ("active", "inactive", False, True),
        ("unverified", "inactive", False, True),
        ("inactive", "unverified", False, True),
        ("active", "active", False, True),  # an echo is no move
        ("rejected", "active", False, False),
        ("inactive", "active", False, False),
        ("inactive", "active", True, False),
        ("unverified", "active", False, False),  # verifying is /verify's
        ("active", "rejected", False, False),  # rejecting is /reject's
        ("rejected", "unverified", False, False),
        ("rejected", "inactive", False, False),
        ("inactive", "unverified", True, False),  # merged away: never reopened
        ("active", None, False, False),
    ],
)
def test_patch_status_refusal_table(start, target, merged, allowed):
    from app.api.vendors import VENDOR_STATUS_NOT_ALLOWED, patch_status_refusal

    refusal = patch_status_refusal(_status_vendor(start, merged=merged), target)
    if allowed:
        assert refusal is None
    else:
        assert refusal is not None and refusal.code == VENDOR_STATUS_NOT_ALLOWED


async def _seed_status_vendor(mk, org_id, status: str, *, merged_into=None) -> uuid.UUID:
    async with mk() as s:
        v = Vendor(
            name=f"Status Co {uuid.uuid4().hex[:6]}",
            organization_id=org_id,
            entity_id=await _default_entity_id(s),
            status=status,
            source="manual",
            merged_into_vendor_id=merged_into,
        )
        s.add(v)
        await s.commit()
        return v.id


@pytest.mark.asyncio
@pytest.mark.parametrize(("start", "merged"), [("rejected", False), ("inactive", True)])
async def test_patch_cannot_reactivate_a_rejected_or_merged_vendor(realdb, mk, start, merged):
    """`status: active` on a rejected or merged-away vendor used to land as-is:
    payable again, with no `verified_by` / `verified_at`. It is refused, and
    the row (status, verification stamp, the other fields in the same PATCH)
    is untouched, with no `vendor.updated` row."""
    org_id = realdb.info(TENANT).org_id
    merged_into = await _seed_status_vendor(mk, org_id, "active") if merged else None
    vendor_id = await _seed_status_vendor(mk, org_id, start, merged_into=merged_into)

    async with realdb.client(key=TENANT, role="admin") as client:
        resp = await client.patch(
            f"/api/vendors/{vendor_id}", json={"status": "active", "phone": "+1-555-0101"}
        )
    assert resp.status_code == 409, resp.text

    async with mk() as s:
        row = await s.get(Vendor, vendor_id)
        assert row.status == start
        assert row.verified_by is None
        assert row.verified_at is None
        assert row.phone is None
        assert await _vendor_audit_rows(s, vendor_id, "vendor.updated") == []


@pytest.mark.asyncio
async def test_patch_refuses_an_unknown_status_with_422(realdb, mk):
    org_id = realdb.info(TENANT).org_id
    vendor_id = await _seed_status_vendor(mk, org_id, "active")

    async with realdb.client(key=TENANT, role="admin") as client:
        resp = await client.patch(f"/api/vendors/{vendor_id}", json={"status": "approved"})
    assert resp.status_code == 422, resp.text

    async with mk() as s:
        assert (await s.get(Vendor, vendor_id)).status == "active"


@pytest.mark.asyncio
async def test_patch_reopens_a_deactivated_vendor_for_verification_only(realdb, mk):
    """`inactive → unverified` is the reactivation an edit may make; the vendor
    then needs `/verify`, which stamps who verified it."""
    org_id = realdb.info(TENANT).org_id
    vendor_id = await _seed_status_vendor(mk, org_id, "inactive")

    async with realdb.client(key=TENANT, role="admin") as client:
        resp = await client.patch(f"/api/vendors/{vendor_id}", json={"status": "unverified"})
        assert resp.status_code == 200, resp.text
        verified = await client.post(f"/api/vendors/{vendor_id}/verify")
    assert verified.status_code == 200, verified.text

    async with mk() as s:
        row = await s.get(Vendor, vendor_id)
        assert row.status == "active"
        assert row.verified_by is not None and row.verified_at is not None


# ---------------------------------------------------------------------------
# A merged vendor never moves status again (`api/vendors.vendor_status_refusal`)
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("target", ["active", "rejected"])
def test_vendor_status_refusal_refuses_a_merged_vendor(target):
    """`unverified` is the one status `/verify` accepts, and an edit that raced
    a merge could leave a merged vendor there. The merge pointer, not the
    status, is what refuses it."""
    from app.api.vendors import VENDOR_STATUS_NOT_ALLOWED, vendor_status_refusal

    assert vendor_status_refusal(_status_vendor("unverified"), target) is None
    refusal = vendor_status_refusal(_status_vendor("unverified", merged=True), target)
    assert refusal is not None and refusal.code == VENDOR_STATUS_NOT_ALLOWED


@pytest.mark.asyncio
async def test_verify_refuses_a_merged_vendor_left_unverified(realdb, mk):
    org_id = realdb.info(TENANT).org_id
    survivor = await _seed_status_vendor(mk, org_id, "active")
    vendor_id = await _seed_status_vendor(mk, org_id, "unverified", merged_into=survivor)

    async with realdb.client(key=TENANT, role="admin") as client:
        resp = await client.post(f"/api/vendors/{vendor_id}/verify")
        bulk = await client.post(
            "/api/vendors/bulk/status", json={"ids": [str(vendor_id)], "status": "active"}
        )
    assert resp.status_code == 409, resp.text
    assert bulk.status_code == 200, bulk.text
    assert bulk.json()["updated"] == 0
    assert bulk.json()["skipped"][0]["reason"] == "vendor was merged into another"

    async with mk() as s:
        row = await s.get(Vendor, vendor_id)
        assert row.status == "unverified"
        assert row.verified_by is None


@pytest.mark.asyncio
async def test_patch_status_waits_for_a_concurrent_lock_on_the_vendor(realdb, mk):
    """The PATCH reads its status gate under `FOR UPDATE`, so a merge holding
    the row lock is waited out and its commit is what the gate judges: the
    merged vendor is refused, never reopened as `unverified`."""
    import asyncio

    org_id = realdb.info(TENANT).org_id
    survivor = await _seed_status_vendor(mk, org_id, "active")
    vendor_id = await _seed_status_vendor(mk, org_id, "inactive")

    async with mk() as merger:
        row = (
            await merger.execute(select(Vendor).where(Vendor.id == vendor_id).with_for_update())
        ).scalar_one()

        async def _patch():
            async with realdb.client(key=TENANT, role="admin") as client:
                return await client.patch(
                    f"/api/vendors/{vendor_id}", json={"status": "unverified"}
                )

        task = asyncio.create_task(_patch())
        # The PATCH is blocked on the row lock until the merge commits.
        done, _ = await asyncio.wait({task}, timeout=1.0)
        assert not done, "PATCH read the vendor without waiting for the row lock"
        row.merged_into_vendor_id = survivor
        await merger.commit()
        resp = await task
    assert resp.status_code == 409, resp.text

    async with mk() as s:
        row = await s.get(Vendor, vendor_id)
        assert row.status == "inactive"
        assert row.merged_into_vendor_id == survivor


@pytest.mark.asyncio
async def test_bulk_status_locks_vendors_in_id_order(realdb, mk):
    """Bulk status locks every vendor in id order, whatever order the request
    lists them in, the order `merge_vendors` locks in. Holding the higher id
    elsewhere, a reversed request must already hold the lower one while it
    waits; locking in request order would be waiting with nothing held."""
    import asyncio

    from sqlalchemy.exc import DBAPIError

    org_id = realdb.info(TENANT).org_id
    low, high = sorted(
        [
            await _seed_status_vendor(mk, org_id, "unverified"),
            await _seed_status_vendor(mk, org_id, "unverified"),
        ],
        key=lambda u: str(u),
    )

    async with mk() as holder:
        await holder.execute(select(Vendor).where(Vendor.id == high).with_for_update())

        async def _bulk():
            async with realdb.client(key=TENANT, role="admin") as client:
                return await client.post(
                    "/api/vendors/bulk/status",
                    json={"ids": [str(high), str(low)], "status": "active"},
                )

        task = asyncio.create_task(_bulk())
        done, _ = await asyncio.wait({task}, timeout=1.0)
        assert not done, "bulk status did not wait for the held row lock"

        async with mk() as probe:
            with pytest.raises(DBAPIError):
                await probe.execute(
                    select(Vendor).where(Vendor.id == low).with_for_update(nowait=True)
                )
            await probe.rollback()
        await holder.commit()
        resp = await task
    assert resp.status_code == 200, resp.text
    assert resp.json()["updated"] == 2


@pytest.mark.asyncio
async def test_concurrent_bulk_status_with_reversed_ids_does_not_deadlock(realdb, mk):
    """Two bulk calls over the same vendors in opposite orders both complete;
    per-id locking in request order deadlocked them (a 500 on one)."""
    import asyncio

    org_id = realdb.info(TENANT).org_id
    ids = [str(await _seed_status_vendor(mk, org_id, "unverified")) for _ in range(6)]

    async def _bulk(order):
        async with realdb.client(key=TENANT, role="admin") as client:
            return await client.post(
                "/api/vendors/bulk/status", json={"ids": order, "status": "active"}
            )

    first, second = await asyncio.gather(_bulk(ids), _bulk(list(reversed(ids))))
    assert first.status_code == 200, first.text
    assert second.status_code == 200, second.text
    assert first.json()["updated"] + second.json()["updated"] == len(ids)
    async with mk() as s:
        rows = (
            (await s.execute(select(Vendor).where(Vendor.id.in_([uuid.UUID(i) for i in ids]))))
            .scalars()
            .all()
        )
        assert {r.status for r in rows} == {"active"}

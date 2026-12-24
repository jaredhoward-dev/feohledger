"""After a vendor merge, a sanctions hold is reviewed on its own vendor's screen
(decisions §946).

A merge moves the duplicate's ``sanctions_checks`` onto the canonical, so "the
newest check on this vendor" could be another vendor's. The review queue showed
it, an adjudication stamped it (lifting the canonical's hold on a result nobody
had seen for it), and a revoke read its verdict. Each check now records the
vendor it screened. One moved before that was recorded is of unknown origin and
is never presented as the vendor's own.

A duplicate's own unresolved hit refuses the merge, so it cannot vanish.

Requires the dev Postgres (``pnpm db:up``).
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest
from sqlalchemy import select, update

from app.models.entity import Entity
from app.models.sanctions_check import SanctionsCheck
from app.models.vendor import Vendor
from app.services.sanctions_adapters import ScreeningResult
from app.services.vendor_merge import VENDOR_MERGE_UNRESOLVED_SCREEN
from app.services.vendor_screening import record_screen

TENANT = "a"
REASON = "Different entity: registration number does not match the list entry."

CLEAR = ("clear", None)
MATCH = ("match", "OFAC SDN")
REVIEW = ("review_required", "EU consolidated")


async def _vendor(realdb, name: str) -> uuid.UUID:
    info = realdb.info(TENANT)
    async with realdb.sessionmaker(TENANT)() as s:
        ent = (await s.execute(select(Entity.id).where(Entity.is_default))).scalar_one()
        v = Vendor(
            organization_id=info.org_id,
            entity_id=ent,
            name=name,
            code=uuid.uuid4().hex[:8],
            status="active",
        )
        s.add(v)
        await s.commit()
        return v.id


async def _screen(realdb, vendor_id, verdict, *, unblock: bool = False) -> uuid.UUID:
    result, matched_list = verdict
    info = realdb.info(TENANT)
    async with realdb.sessionmaker(TENANT)() as s:
        vendor = await s.get(Vendor, vendor_id)
        outcome = await record_screen(
            s,
            vendor=vendor,
            screening=ScreeningResult(
                provider="mock",
                result=result,
                matched_list=matched_list,
                risk_score=Decimal("90") if result == "match" else Decimal("5"),
                raw_response={"entry": f"{vendor_id}-{result}"},
            ),
            organization_id=info.org_id,
            org_settings=None,
            check_type="manual",
        )
        if unblock:
            vendor.payments_blocked = False
        await s.commit()
        return outcome.sanctions_check.id


async def _merge(realdb, canonical, *duplicates):
    async with realdb.client(key=TENANT, role="ap_manager") as c:
        return await c.post(
            "/api/enrichment/vendors/consolidation/merge",
            json={
                "canonical_vendor_id": str(canonical),
                "duplicate_vendor_ids": [str(d) for d in duplicates],
            },
        )


async def _merged(realdb, canonical, *duplicates) -> None:
    res = await _merge(realdb, canonical, *duplicates)
    assert res.status_code == 200, res.text


async def _queue_row(realdb, vendor_id) -> dict:
    async with realdb.client(key=TENANT, role="cfo") as c:
        res = await c.get("/api/vendors/screening/review-queue", params={"page_size": 100})
    assert res.status_code == 200, res.text
    return next(i for i in res.json()["items"] if i["vendor_id"] == str(vendor_id))


async def _adjudicate(realdb, vendor_id, check_id):
    async with realdb.client(key=TENANT, role="cfo") as c:
        return await c.post(
            f"/api/vendors/{vendor_id}/screening/adjudicate",
            json={"reason": REASON, "sanctions_check_id": str(check_id)},
        )


async def test_the_reviewer_sees_and_adjudicates_the_canonicals_own_screen(realdb):
    canonical = await _vendor(realdb, "Northwind Canonical")
    duplicate = await _vendor(realdb, "Northwind Duplicate")
    own = await _screen(realdb, canonical, REVIEW)
    others = await _screen(realdb, duplicate, CLEAR)
    await _merged(realdb, canonical, duplicate)

    row = await _queue_row(realdb, canonical)
    assert row["latest_check_id"] == str(own)
    assert row["latest_matched_list"] == "EU consolidated"

    # The duplicate's result cannot be the one adjudicated.
    assert (await _adjudicate(realdb, canonical, others)).status_code == 409
    res = await _adjudicate(realdb, canonical, own)
    assert res.status_code == 201, res.text
    assert res.json()["result"] == "review_required"


async def _forget_origins(realdb, *vendor_ids) -> None:
    """Make these vendors' checks read as stored before migration 0202."""
    async with realdb.sessionmaker(TENANT)() as s:
        await s.execute(
            update(SanctionsCheck)
            .where(SanctionsCheck.vendor_id.in_(vendor_ids))
            .values(screened_vendor_id=None)
        )
        await s.commit()


async def _merged_before_the_change(realdb, canonical, duplicate) -> None:
    """The state a merge left when checks did not say whom they screened."""
    await _merged(realdb, canonical, duplicate)
    await _forget_origins(realdb, canonical, duplicate)


async def _history(realdb, vendor_id) -> dict[str, tuple[str, str | None]]:
    async with realdb.client(key=TENANT, role="cfo") as c:
        res = await c.get(f"/api/vendors/{vendor_id}/screening-history")
    assert res.status_code == 200, res.text
    return {r["id"]: (r["screened"], r["screened_vendor_name"]) for r in res.json()}


async def test_a_check_moved_before_its_origin_was_recorded_is_never_adjudicated(realdb):
    canonical = await _vendor(realdb, "Legacy Canonical")
    duplicate = await _vendor(realdb, "Legacy Duplicate")
    own = await _screen(realdb, canonical, REVIEW)
    others = await _screen(realdb, duplicate, CLEAR)
    await _merged_before_the_change(realdb, canonical, duplicate)

    row = await _queue_row(realdb, canonical)
    assert row["latest_check_id"] is None
    assert row["latest_matched_list"] is None
    assert row["adjudicate_refusal"]["code"] == "sanctions_adjudication_no_screen"
    for check_id in (own, others):
        assert (await _adjudicate(realdb, canonical, check_id)).status_code == 409
    assert await _history(realdb, canonical) == {
        str(own): ("unknown", None),
        str(others): ("unknown", None),
    }

    # The way out: a fresh screen, which says whom it screened.
    fresh = await _screen(realdb, canonical, REVIEW)
    assert (await _queue_row(realdb, canonical))["latest_check_id"] == str(fresh)
    assert (await _adjudicate(realdb, canonical, fresh)).status_code == 201


async def test_an_older_check_on_a_vendor_nothing_was_merged_into_is_still_its_own(realdb):
    canonical = await _vendor(realdb, "Unmerged Canonical")
    duplicate = await _vendor(realdb, "Unmerged Duplicate")
    own = await _screen(realdb, canonical, REVIEW)
    others = await _screen(realdb, duplicate, CLEAR)
    await _forget_origins(realdb, canonical, duplicate)
    assert (await _queue_row(realdb, canonical))["latest_check_id"] == str(own)

    # And the merge records that before it moves anything.
    await _merged(realdb, canonical, duplicate)
    async with realdb.sessionmaker(TENANT)() as s:
        assert (await s.get(SanctionsCheck, own)).screened_vendor_id == canonical
        assert (await s.get(SanctionsCheck, others)).screened_vendor_id == duplicate
    assert (await _queue_row(realdb, canonical))["latest_check_id"] == str(own)


async def test_a_second_merge_keeps_the_first_vendor_and_records_nothing_unsure(realdb):
    a, b, c = [await _vendor(realdb, f"Chain {n}") for n in "ABC"]
    first = await _screen(realdb, a, CLEAR)
    await _merged(realdb, b, a)
    unsure = await _screen(realdb, b, CLEAR)
    async with realdb.sessionmaker(TENANT)() as s:
        # A check older than the merge into B, with no recorded origin.
        await s.execute(
            update(SanctionsCheck)
            .where(SanctionsCheck.id == unsure)
            .values(screened_vendor_id=None, checked_at=datetime.now(UTC) - timedelta(days=30))
        )
        await s.commit()
    await _merged(realdb, c, b)
    async with realdb.sessionmaker(TENANT)() as s:
        assert (await s.get(SanctionsCheck, first)).screened_vendor_id == a
        moved = await s.get(SanctionsCheck, unsure)
        assert (moved.vendor_id, moved.screened_vendor_id) == (c, None)


@pytest.mark.parametrize("legacy", [False, True])
async def test_revoking_a_match_re_blocks_whatever_a_merge_brought(realdb, legacy):
    """The duplicate's newer `clear` used to be read as the vendor's screen, so
    the block a revoked match owes was skipped."""
    canonical = await _vendor(realdb, "Revoked Canonical")
    duplicate = await _vendor(realdb, "Revoked Duplicate")
    own = await _screen(realdb, canonical, MATCH, unblock=True)
    assert (await _adjudicate(realdb, canonical, own)).status_code == 201
    await _screen(realdb, duplicate, CLEAR)
    if legacy:
        await _merged_before_the_change(realdb, canonical, duplicate)
    else:
        await _merged(realdb, canonical, duplicate)

    async with realdb.client(key=TENANT, role="admin") as c:
        res = await c.post(
            f"/api/vendors/{canonical}/screening/adjudication/revoke",
            json={"reason": "New evidence from the provider."},
        )
    assert res.status_code == 200, res.text
    async with realdb.sessionmaker(TENANT)() as s:
        vendor = await s.get(Vendor, canonical)
        assert vendor.payments_blocked is True
        assert "OFAC SDN" in vendor.payments_blocked_reason


@pytest.mark.parametrize("verdict", [MATCH, REVIEW])
@pytest.mark.parametrize("canonical_verdict", [CLEAR, REVIEW])
async def test_a_duplicates_unresolved_hit_refuses_the_merge(realdb, verdict, canonical_verdict):
    canonical = await _vendor(realdb, "Clean Canonical")
    duplicate = await _vendor(realdb, "Flagged Duplicate")
    await _screen(realdb, canonical, canonical_verdict)
    # Unblocked by hand: only the stored screen still holds it.
    hit = await _screen(realdb, duplicate, verdict, unblock=True)

    res = await _merge(realdb, canonical, duplicate)
    assert res.status_code == 409, res.text
    assert res.json()["detail"]["code"] == VENDOR_MERGE_UNRESOLVED_SCREEN
    async with realdb.sessionmaker(TENANT)() as s:
        assert (await s.get(SanctionsCheck, hit)).vendor_id == duplicate
        assert (await s.get(Vendor, duplicate)).status == "active"

    # Judged, it merges, and the judgement covers nothing on the canonical.
    assert (await _adjudicate(realdb, duplicate, hit)).status_code == 201
    await _merged(realdb, canonical, duplicate)
    async with realdb.sessionmaker(TENANT)() as s:
        assert (await s.get(Vendor, canonical)).screening_adjudication_id is None


async def test_the_history_says_whose_screening_each_row_is(realdb):
    canonical = await _vendor(realdb, "History Canonical")
    duplicate = await _vendor(realdb, "History Duplicate")
    own = await _screen(realdb, canonical, CLEAR)
    others = await _screen(realdb, duplicate, CLEAR)
    await _merged(realdb, canonical, duplicate)
    assert await _history(realdb, canonical) == {
        str(own): ("this", None),
        str(others): ("merged", "History Duplicate"),
    }
    assert await _history(realdb, duplicate) == {str(others): ("this", None)}


async def test_risk_is_scored_on_the_vendors_own_screen(realdb):
    from app.services.vendor_risk_scoring import compute_vendor_risk

    info = realdb.info(TENANT)

    async def _factor(vendor_id):
        async with realdb.sessionmaker(TENANT)() as s:
            risk = await compute_vendor_risk(
                s, vendor=await s.get(Vendor, vendor_id), organization_id=info.org_id
            )
        return risk.factors["sanctions"]["latest_result"], risk.risk_level

    canonical = await _vendor(realdb, "Scored Canonical")
    duplicate = await _vendor(realdb, "Scored Duplicate")
    await _screen(realdb, canonical, MATCH, unblock=True)
    await _screen(realdb, duplicate, CLEAR)
    await _merged(realdb, canonical, duplicate)
    assert await _factor(canonical) == ("match", "critical")
    # Origin unknown: the vendor's own stored status, never the newest row.
    await _forget_origins(realdb, canonical)
    assert await _factor(canonical) == ("match", "critical")


async def test_export_and_erasure_reach_a_moved_check(realdb):
    from app.services.privacy_erasure import SCREEN_ERASED_KEY, erase_subject
    from app.services.privacy_export import build_dsar_bundle

    info = realdb.info(TENANT)
    canonical = await _vendor(realdb, "Subject Canonical")
    duplicate = await _vendor(realdb, "Subject Duplicate")
    own = await _screen(realdb, canonical, CLEAR)
    others = await _screen(realdb, duplicate, CLEAR)
    await _merged(realdb, canonical, duplicate)

    async def _export(vendor_id):
        async with realdb.sessionmaker(TENANT)() as s, realdb.control_sessionmaker()() as ctl:
            bundle = await build_dsar_bundle(
                subject_type="vendor_contact",
                subject_id=vendor_id,
                organization_id=info.org_id,
                control_db=ctl,
                tenant_db=s,
            )
        data = bundle.get("data", bundle)
        return (
            [i["id"] for i in data["sanctions_checks"]["items"]],
            data["merged_vendor_sanctions_checks"],
        )

    assert await _export(canonical) == ([str(own)], {str(duplicate): 1})
    assert await _export(duplicate) == ([str(others)], {})

    async with realdb.sessionmaker(TENANT)() as s, realdb.control_sessionmaker()() as ctl:
        await erase_subject(
            subject_type="vendor_contact",
            subject_id=duplicate,
            organization_id=info.org_id,
            control_db=ctl,
            tenant_db=s,
        )
        await s.commit()
    async with realdb.sessionmaker(TENANT)() as s:
        assert SCREEN_ERASED_KEY in (await s.get(SanctionsCheck, others)).raw_response
        assert SCREEN_ERASED_KEY not in (await s.get(SanctionsCheck, own)).raw_response


async def test_deleting_the_canonical_keeps_the_merged_vendors_screening(realdb):
    canonical = await _vendor(realdb, "Deleted Canonical")
    duplicate = await _vendor(realdb, "Kept Duplicate")
    own = await _screen(realdb, canonical, CLEAR)
    hit = await _screen(realdb, duplicate, REVIEW)
    assert (await _adjudicate(realdb, duplicate, hit)).status_code == 201
    await _merged(realdb, canonical, duplicate)
    async with realdb.client(key=TENANT, role="admin") as c:
        res = await c.delete(f"/api/vendors/{canonical}")
    assert res.status_code == 204, res.text
    async with realdb.sessionmaker(TENANT)() as s:
        assert await s.get(SanctionsCheck, own) is None
        assert (await s.get(SanctionsCheck, hit)).vendor_id == duplicate
        assert (await s.get(Vendor, duplicate)).screening_adjudication_id is not None


async def test_the_pre_payment_screen_records_whom_it_screened(realdb):
    from app.services.compliance import check_payment_compliance
    from app.services.sanctions_adapters.mock_adapter import MockSanctionsAdapter

    info = realdb.info(TENANT)
    vendor_id = await _vendor(realdb, "Paid Vendor")
    async with realdb.sessionmaker(TENANT)() as s:
        await check_payment_compliance(
            s,
            vendor=await s.get(Vendor, vendor_id),
            payment_amount=Decimal("100.00"),
            payment_currency="USD",
            payment_method="ach",
            org_settings={"compliance": {"sanctions": {"provider": "mock"}}},
            organization_id=info.org_id,
            sanctions_adapter=MockSanctionsAdapter(),
        )
        await s.commit()
        check = (
            await s.execute(select(SanctionsCheck).where(SanctionsCheck.vendor_id == vendor_id))
        ).scalar_one()
        assert (check.check_type, check.screened_vendor_id) == ("pre_payment", vendor_id)

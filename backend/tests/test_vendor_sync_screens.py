"""An ERP vendor sync, and a bulk screen, ask the sanctions provider with no
vendor locked (decisions §1012).

The sync commits first, with every vendor whose name or tax id changed marked
due, then screens them one at a time. So nothing waits on the provider, and a
vendor whose screen never happened, failed or was lost is still due and never
reads as cleared. Real Postgres; "meanwhile" runs in other sessions from inside
the provider call.

Requires the dev Postgres (``pnpm db:up``).
"""

from __future__ import annotations

import asyncio
import uuid
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from unittest.mock import AsyncMock, patch

import pytest
from sqlalchemy import select, update

from app.models.invoice import Invoice, InvoiceStatus
from app.models.vendor import Vendor
from app.services import vendor_rescreen
from app.services.compliance import check_payment_compliance
from app.services.erp_adapters.base import VendorPayload
from app.services.erp_link_realm import UNNAMED_REALM
from app.services.payment_runs import vendor_payability
from app.services.vendor_screening import record_screen
from app.services.vendor_sync import sync_vendors_from_erp
from tests.test_erp_streamed_listing import _PagedAdapter, _set_mock_erp
from tests.test_merged_vendor_screen_in_flight import (
    HITS,
    _audit_fails,
    _checks,
    _load,
    _merged_with_a_cleared_hit,
    _pair,
    _post,
    _Provider,
    _result,
)
from tests.test_merged_vendor_screening import (
    CLEAR,
    MATCH,
    REVIEW,
    TENANT,
    _adjudicate,
    _merged,
    _queue_row,
    _screen,
    _vendor,
)


class _ByName:
    """A provider that answers per name (``clear`` unless told otherwise), and
    runs ``meanwhile`` during its first call."""

    provider_name = "mock"

    def __init__(self, verdicts=None, meanwhile=None):
        self.verdicts = verdicts or {}
        self.meanwhile = meanwhile
        self.asked: list[str] = []

    async def screen_vendor(self, *, vendor_name, **_):
        self.asked.append(vendor_name)
        if self.meanwhile is not None and len(self.asked) == 1:
            await self.meanwhile()
        verdict = self.verdicts.get(vendor_name, CLEAR)
        if isinstance(verdict, Exception):
            raise verdict
        return _result(verdict)

    def installed(self):
        return patch("app.services.vendor_screening._adapter_for", AsyncMock(return_value=self))


async def _linked(realdb, name: str, erp_id: str, **columns) -> uuid.UUID:
    """A screened (``clear``) vendor linked to the mock ERP's ``erp_id``."""
    vendor_id = await _vendor(realdb, name)
    columns = {
        "screening_status": "clear",
        "last_screened_at": datetime.now(UTC),
        **columns,
    }
    async with realdb.sessionmaker(TENANT)() as s:
        await s.execute(
            update(Vendor)
            .where(Vendor.id == vendor_id)
            .values(erp_vendor_id=erp_id, erp_link_realm=UNNAMED_REALM, **columns)
        )
        await s.commit()
    return vendor_id


async def _sync(realdb, *pages: dict[str, str], fail_at=None):
    """``POST /sync-erp`` over a listing of ``{erp id: name}`` pages."""
    await _set_mock_erp(realdb)
    adapter = _PagedAdapter(
        [[VendorPayload(erp_vendor_id=i, name=n) for i, n in page.items()] for page in pages],
        fail_at=fail_at,
    )
    with patch("app.services.erp_adapters.get_erp_adapter", return_value=adapter):
        return await _post(realdb, "sync-erp")


async def _assert_unlocked(realdb, *vendor_ids) -> None:
    """Another session can lock every one of them at once."""
    async with realdb.sessionmaker(TENANT)() as s:
        await s.execute(
            select(Vendor.id).where(Vendor.id.in_(vendor_ids)).with_for_update(nowait=True)
        )
        await s.rollback()


def _due(vendor: Vendor) -> bool:
    return vendor.last_screened_at is None


async def _hold(realdb, vendor_id) -> str | None:
    """What the stored-screen gate (the ERP push) says of an invoice of it."""
    async with realdb.sessionmaker(TENANT)() as s:
        invoice = Invoice(
            organization_id=realdb.info(TENANT).org_id,
            invoice_number=f"GATE-{uuid.uuid4().hex[:8]}",
            vendor_name="Gate",
            vendor_id=vendor_id,
            amount=Decimal("10.00"),
            currency="USD",
            status=InvoiceStatus.approved,
            correlation_id=uuid.uuid4(),
        )
        s.add(invoice)
        await s.flush()
        hold = (await vendor_payability(s, [invoice]))[invoice.id].sanctions_hold
        await s.rollback()
        return hold


# --- nothing is locked while the provider is asked -----------------------------


@pytest.mark.parametrize("streamed", [False, True])
async def test_the_provider_is_asked_after_the_sync_with_no_vendor_locked(realdb, streamed):
    one = await _linked(realdb, "One", "V1")
    two = await _linked(realdb, "Two", "V2")
    seen: list[tuple] = []

    async def _meanwhile():
        await _assert_unlocked(realdb, one, two)
        for vendor_id in (one, two):
            vendor = await _load(realdb, vendor_id)
            seen.append((vendor.name, vendor.screening_status, _due(vendor)))

    first, second = {"V1": "One Renamed"}, {"V2": "Two Renamed"}
    provider = _ByName({"One Renamed": MATCH}, _meanwhile)
    with provider.installed():
        res = await _sync(realdb, *([first, second] if streamed else [first | second]))
    assert res.status_code == 200, res.text
    assert res.json()["rescreens_pending"] == 0
    # The rename is committed and no longer reads as cleared. On a stream the
    # first page's vendor is screened before the second page is read.
    assert seen == [
        ("One Renamed", "unscreened", True),
        ("Two", "clear", False) if streamed else ("Two Renamed", "unscreened", True),
    ]
    assert sorted(provider.asked) == ["One Renamed", "Two Renamed"]
    hit, clear = await _load(realdb, one), await _load(realdb, two)
    assert (hit.screening_status, hit.payments_blocked, _due(hit)) == ("match", True, False)
    assert (clear.screening_status, clear.payments_blocked, _due(clear)) == ("clear", False, False)


async def test_a_vendor_changed_on_a_page_is_screened_though_the_walk_then_fails(realdb):
    vendor_id = await _linked(realdb, "Page", "V1")
    with _ByName({"Page Renamed": MATCH}).installed():
        res = await _sync(realdb, {"V1": "Page Renamed"}, {"V2": "Never Read"}, fail_at=1)
    assert res.status_code == 502, res.text
    assert (await _load(realdb, vendor_id)).payments_blocked is True


async def test_a_merge_during_the_provider_call_does_not_wait_and_the_hit_follows(realdb):
    canonical, duplicate = await _pair(realdb, "Sync")
    async with realdb.sessionmaker(TENANT)() as s:
        await s.execute(
            update(Vendor)
            .where(Vendor.id == duplicate)
            .values(erp_vendor_id="V1", erp_link_realm=UNNAMED_REALM)
        )
        await s.commit()
    provider = _ByName({"Sync Renamed": MATCH}, lambda: _merged(realdb, canonical, duplicate))
    with provider.installed():
        async with asyncio.timeout(60):
            res = await _sync(realdb, {"V1": "Sync Renamed"})
    assert res.status_code == 200, res.text
    assert (await _load(realdb, duplicate)).screening_status == "match"
    assert (await _load(realdb, canonical)).payments_blocked is True


async def test_two_bulk_screens_in_opposite_orders_hold_nothing_during_a_call(realdb):
    """A guard: each result has been committed on its own since §988, so the
    order the request lists them in cannot matter."""
    one, two = await _vendor(realdb, "Bulk One"), await _vendor(realdb, "Bulk Two")
    both_asking, both_probed = asyncio.Barrier(2), asyncio.Barrier(2)
    probing = asyncio.Lock()

    class _Together(_ByName):
        async def screen_vendor(self, **kw):
            await both_asking.wait()
            async with probing:
                await _assert_unlocked(realdb, one, two)
            await both_probed.wait()
            return await super().screen_vendor(**kw)

    with _Together().installed():
        async with asyncio.timeout(60):
            answers = await asyncio.gather(
                _post(realdb, "bulk/screen", ids=[str(one), str(two)]),
                _post(realdb, "bulk/screen", ids=[str(two), str(one)]),
            )
    assert [a.json()["screened"] for a in answers] == [2, 2]


# --- between the commit and the screen -------------------------------------------


@HITS
async def test_an_adjudicated_hit_holds_again_from_the_syncs_commit(realdb, verdict):
    """The stamp was for the old name. Before the fresh result is in, the hit
    holds; a clear result then ends the hold, as for any edit."""
    vendor_id = await _linked(realdb, "Stamped", "V1")
    hit = await _screen(realdb, vendor_id, verdict, unblock=True)
    assert (await _adjudicate(realdb, vendor_id, hit)).status_code == 201
    assert await _hold(realdb, vendor_id) is None
    meanwhile: list = []

    async def _look():
        meanwhile.append(await _hold(realdb, vendor_id))

    with _ByName(meanwhile=_look).installed():
        assert (await _sync(realdb, {"V1": "Stamped Renamed"})).status_code == 200
    assert meanwhile == ["sanctions_match" if verdict is MATCH else "sanctions_review"]
    assert await _hold(realdb, vendor_id) is None


async def test_a_payment_in_between_is_screened_on_the_new_name(realdb):
    """No money leaves on the old result: dispatch and card issuance screen the
    committed vendor themselves."""
    vendor_id = await _linked(realdb, "Paid", "V1")
    verdicts: list[str] = []

    async def _pay():
        async with realdb.sessionmaker(TENANT)() as s:
            decision = await check_payment_compliance(
                s,
                vendor=await s.get(Vendor, vendor_id),
                payment_amount=Decimal("10"),
                payment_currency="USD",
                payment_method="ach",
                org_settings={},
                organization_id=realdb.info(TENANT).org_id,
                sanctions_adapter=_ByName({"Paid Renamed": MATCH}),
            )
            verdicts.append(decision.verdict)

    with _ByName(meanwhile=_pay).installed():
        assert (await _sync(realdb, {"V1": "Paid Renamed"})).status_code == 200
    assert verdicts == ["refuse"]


@pytest.mark.parametrize("answer", ["clear", "down", "screening_off"])
async def test_a_retired_vendors_hit_holds_the_canonical_from_the_syncs_commit(
    realdb, answer, monkeypatch
):
    """Its own hold is not where the invoices are, so nothing would stand between
    the commit and the screen, nor after no answer at all. The sync goes on, as
    the same edit by ``PATCH`` does; it used to refuse, on every run (§987)."""
    canonical, duplicate = await _merged_with_a_cleared_hit(realdb, "Retired", REVIEW)
    async with realdb.sessionmaker(TENANT)() as s:
        await s.execute(
            update(Vendor)
            .where(Vendor.id == duplicate)
            .values(erp_vendor_id="V1", erp_link_realm=UNNAMED_REALM)
        )
        await s.commit()
    if answer == "screening_off":
        monkeypatch.setattr("app.config.settings.vendor_screening_enabled", False)
    meanwhile: list[bool] = []

    async def _look():
        meanwhile.append((await _load(realdb, canonical)).payments_blocked)

    verdict = ConnectionError("down") if answer == "down" else CLEAR
    with _ByName({"Retired Renamed": verdict}, _look).installed():
        for _again in range(2):
            res = await _sync(realdb, {"V1": "Retired Renamed"})
            assert res.status_code == 200, res.text
    assert meanwhile == ([] if answer == "screening_off" else [True])
    assert (await _load(realdb, duplicate)).name == "Retired Renamed"
    assert (await _load(realdb, canonical)).payments_blocked is True


# --- a screen that did not happen is still owed -----------------------------------


@pytest.mark.parametrize("why", ["provider_down", "crashed"])
@pytest.mark.parametrize("next_up", ["sync", "sweep"])
async def test_a_vendor_left_unscreened_is_picked_up_again(realdb, why, next_up):
    vendor_id = await _linked(realdb, "Left", "V1")
    if why == "provider_down":
        with _ByName({"Left Renamed": ConnectionError("down")}).installed():
            res = await _sync(realdb, {"V1": "Left Renamed"})
        assert res.status_code == 200, res.text
        assert res.json()["rescreens_pending"] == 1
        assert "not screened for sanctions yet" in res.json()["message"]
    else:  # committed, and the process ended before it asked the provider
        async with realdb.sessionmaker(TENANT)() as s:
            await sync_vendors_from_erp(
                s,
                realdb.info(TENANT).org_id,
                [{"erp_vendor_id": "V1", "name": "Left Renamed"}],
            )
            await s.commit()
    left = await _load(realdb, vendor_id)
    assert (left.name, left.screening_status, _due(left)) == ("Left Renamed", "unscreened", True)

    provider = _ByName({"Left Renamed": MATCH})
    with provider.installed():
        if next_up == "sync":
            # Nothing changed this time. A vendor the sync creates has no screen
            # either, and is the sweep's.
            res = await _sync(realdb, {"V1": "Left Renamed", "V2": "Created"})
            assert (res.json()["created"], res.json()["rescreens_pending"]) == (1, 0)
        else:
            await vendor_rescreen._sweep_tenant(
                realdb.info(TENANT).db_name, None, datetime.now(UTC) - timedelta(days=30)
            )
    assert provider.asked == ["Left Renamed"]
    assert (await _load(realdb, vendor_id)).payments_blocked is True


async def test_an_answer_that_cannot_be_stored_fails_the_request_and_stays_due(realdb, caplog):
    """The answer may be a hit. The sync is kept, the other vendor is screened,
    the request fails, and syncing again asks again."""
    ids = [await _linked(realdb, "Lost A", "V1"), await _linked(realdb, "Lost B", "V2")]
    lost, other = sorted(ids)
    pull = {"V1": "Lost A2", "V2": "Lost B2"}
    provider = _ByName({"Lost A2": MATCH, "Lost B2": MATCH})
    with provider.installed(), _audit_fails(times=1):
        res = await _sync(realdb, pull)
    assert res.status_code == 503, res.text
    assert "vendors were synced" in res.json()["detail"]
    assert "Named Person" not in res.text + caplog.text
    vendor = await _load(realdb, lost)
    assert vendor.name in pull.values()
    assert (vendor.screening_status, _due(vendor)) == ("unscreened", True)
    assert await _checks(realdb, lost) == []
    assert (await _load(realdb, other)).payments_blocked is True

    with provider.installed():
        assert (await _sync(realdb, pull)).status_code == 200
    assert (await _load(realdb, lost)).payments_blocked is True
    assert len(provider.asked) == 3


# --- a screen in flight while the sync renames the vendor ------------------------


@pytest.mark.parametrize("how", ["screen", "bulk"])
@pytest.mark.parametrize("verdict", [CLEAR, MATCH], ids=["clear", "match"])
async def test_a_result_for_the_old_name_never_ends_the_screen_the_new_one_is_due(
    realdb, how, verdict
):
    vendor_id = await _linked(realdb, "Old", "V1")

    async def _rename():
        async with realdb.sessionmaker(TENANT)() as s:
            await sync_vendors_from_erp(
                s, realdb.info(TENANT).org_id, [{"erp_vendor_id": "V1", "name": "New"}]
            )
            await s.commit()

    with _Provider(verdict, _rename).installed():
        if how == "screen":
            res = await _post(realdb, f"{vendor_id}/screen")
        else:
            res = await _post(realdb, "bulk/screen", ids=[str(vendor_id)])
            assert (res.json()["screened"], len(res.json()["skipped"])) == (0, 1)
    assert res.status_code == 200, res.text
    vendor = await _load(realdb, vendor_id)
    assert _due(vendor)
    assert len(await _checks(realdb, vendor_id)) == 1
    # A hit still holds: the wrong name is no reason to pay it.
    assert vendor.payments_blocked is (verdict is MATCH)
    assert vendor.screening_status == ("match" if verdict is MATCH else "unscreened")


# --- judging a vendor whose old name's result landed last -------------------------


NO_SCREEN = "There is no recorded screen to adjudicate"
STALE = "screened again after you opened it"


async def _old_result_lands_last(realdb, how, old, new) -> uuid.UUID:
    """A screen of "Old" is asked for; the sync renames the vendor and stores
    ``new`` for "New"; then ``old``, for "Old", is stored."""
    vendor_id = await _linked(realdb, "Old", "V1")
    synced = _ByName({"New": new})

    async def _rename_and_screen():
        with synced.installed():
            assert (await _sync(realdb, {"V1": "New"})).status_code == 200

    if how == "service":
        # The storing transaction begins after the provider answered, too.
        async with realdb.sessionmaker(TENANT)() as s:
            vendor = await s.get(Vendor, vendor_id)
            await s.commit()
            await _rename_and_screen()
            await record_screen(
                s,
                vendor=vendor,
                screening=_result(old),
                organization_id=realdb.info(TENANT).org_id,
                org_settings=None,
                check_type="manual",
            )
            await s.commit()
    else:
        with _Provider(old, _rename_and_screen).installed():
            assert (await _post(realdb, f"{vendor_id}/screen")).status_code == 200
    return vendor_id


async def _own_check(realdb, vendor_id, result) -> uuid.UUID:
    """The id of the check that found ``result`` for the CURRENT name."""
    [check] = [
        c
        for c in await _checks(realdb, vendor_id)
        if c.result == result[0] and "_screened_inputs_superseded" not in c.raw_response
    ]
    return check.id


@pytest.mark.parametrize("how", ["service", "request"])
async def test_a_late_clear_for_the_old_name_is_not_what_an_adjudicator_judges(realdb, how):
    vendor_id = await _old_result_lands_last(realdb, how, CLEAR, REVIEW)
    checks = await _checks(realdb, vendor_id)
    assert sorted(c.result for c in checks) == ["clear", "review_required"]  # both on the trail
    review = await _own_check(realdb, vendor_id, REVIEW)
    row = await _queue_row(realdb, vendor_id)
    assert (row["latest_check_id"], row["latest_matched_list"]) == (str(review), REVIEW[1])

    [clear] = [c.id for c in checks if c.result == "clear"]
    refused = await _adjudicate(realdb, vendor_id, clear)
    assert (refused.status_code, STALE in refused.text) == (409, True), refused.text
    assert await _hold(realdb, vendor_id) == "sanctions_review"
    # The result of the current name can be judged, and lifts the hold.
    assert (await _adjudicate(realdb, vendor_id, review)).status_code == 201
    assert await _hold(realdb, vendor_id) is None


@pytest.mark.parametrize("how", ["service", "request"])
@pytest.mark.parametrize("new", [CLEAR, REVIEW, MATCH], ids=["clear", "review", "match"])
async def test_a_late_hit_for_the_old_name_holds_until_a_new_screen(realdb, how, new):
    """Neither that hit nor the current name's own result can be judged while it
    holds: stamping one would lift the other, which nobody looked at."""
    vendor_id = await _old_result_lands_last(realdb, how, REVIEW, new)
    held = "payments_blocked" if new is MATCH else "sanctions_review"
    assert await _hold(realdb, vendor_id) == held
    # It never softens a match on the current name.
    status = (await _load(realdb, vendor_id)).screening_status
    assert status == ("match" if new is MATCH else "review")
    row = await _queue_row(realdb, vendor_id)
    assert row["latest_check_id"] is None
    assert row["adjudicate_refusal"]["code"] == "sanctions_adjudication_no_screen"
    for check in await _checks(realdb, vendor_id):
        refused = await _adjudicate(realdb, vendor_id, check.id)
        assert (refused.status_code, NO_SCREEN in refused.text) == (409, True), refused.text
    assert await _hold(realdb, vendor_id) == held

    # The way out: screen the current name.
    with _ByName({"New": REVIEW}).installed():
        assert (await _post(realdb, f"{vendor_id}/screen")).status_code == 200
    latest = (await _queue_row(realdb, vendor_id))["latest_check_id"]
    assert (await _adjudicate(realdb, vendor_id, latest)).status_code == 201


async def test_a_clear_screen_is_never_adjudicated(realdb):
    """However a flagged vendor came to have one as its newest."""
    vendor_id = await _vendor(realdb, "Flagged")
    clear = await _screen(realdb, vendor_id, CLEAR)
    async with realdb.sessionmaker(TENANT)() as s:
        await s.execute(
            update(Vendor).where(Vendor.id == vendor_id).values(screening_status="review")
        )
        await s.commit()
    refused = await _adjudicate(realdb, vendor_id, clear)
    assert (refused.status_code, NO_SCREEN in refused.text) == (409, True), refused.text
    assert await _hold(realdb, vendor_id) == "sanctions_review"


async def test_a_hit_on_the_old_name_is_not_judged_for_a_vendor_the_sync_left_due(realdb):
    """The provider was down, so the new name has no screen. Stamping the old
    name's hit again would lift the hold of a name nobody has screened."""
    vendor_id = await _linked(realdb, "Owed", "V1")
    hit = await _screen(realdb, vendor_id, REVIEW)
    with _ByName({"Owed Renamed": ConnectionError("down")}).installed():
        assert (await _sync(realdb, {"V1": "Owed Renamed"})).status_code == 200
    refused = await _adjudicate(realdb, vendor_id, hit)
    assert (refused.status_code, NO_SCREEN in refused.text) == (409, True), refused.text
    assert await _hold(realdb, vendor_id) == "sanctions_review"


async def test_a_hit_on_the_old_name_is_not_judged_after_an_edit_nobody_screened(realdb):
    """The same rename made by hand while the provider was down."""
    vendor_id = await _vendor(realdb, "Typed")
    hit = await _screen(realdb, vendor_id, REVIEW)
    with _ByName({"Typed Renamed": ConnectionError("down")}).installed():
        async with realdb.client(key=TENANT, role="admin") as c:
            r = await c.patch(f"/api/vendors/{vendor_id}", json={"name": "Typed Renamed"})
    assert r.status_code == 200, r.text
    async with realdb.sessionmaker(TENANT)() as s:
        assert _due(await s.get(Vendor, vendor_id))
    refused = await _adjudicate(realdb, vendor_id, hit)
    assert (refused.status_code, NO_SCREEN in refused.text) == (409, True), refused.text
    assert await _hold(realdb, vendor_id) == "sanctions_review"

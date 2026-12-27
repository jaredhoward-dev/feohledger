"""A sanctions hit never stays only on a merged-away vendor (decisions §988).

A payment hold is read from the invoice's vendor, and a merge moves the invoices.
A screen that was waiting on its provider while the merge committed used to land
on the retired vendor, where it held nothing. It now blocks the vendor the
invoices went to, that block stays on until the hit is decided, and a new manual
screen of a retired vendor is refused.

Requires the dev Postgres (``pnpm db:up``).
"""

from __future__ import annotations

import asyncio
import uuid
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest
from sqlalchemy import select, text, update

from app.models.invoice import Invoice, InvoiceStatus
from app.models.sanctions_check import SanctionsCheck
from app.models.vendor import Vendor
from app.models.virtual_card import VirtualCard
from app.models.workflow import AuditLog
from app.services import segregation_holds, vendor_rescreen
from app.services.merged_screening_holds import merged_unresolved_screens
from app.services.merged_vendor_screen import merge_chain
from app.services.payment_runs import vendor_payability
from app.services.sanctions_adapters import ScreeningResult
from app.services.vendor_merge import VENDOR_MERGE_UNRESOLVED_SCREEN, merge_vendors
from app.services.vendor_screening import record_screen
from tests.test_merged_vendor_screening import (
    CLEAR,
    MATCH,
    REVIEW,
    TENANT,
    _adjudicate,
    _forget_origins,
    _merge,
    _merged,
    _queue_row,
    _screen,
    _vendor,
)
from tests.test_vendor_card_revocation import _seed_card, cards_enabled  # noqa: F401

HITS = pytest.mark.parametrize("verdict", [MATCH, REVIEW], ids=["match", "review"])


def _result(verdict) -> ScreeningResult:
    result, matched_list = verdict
    return ScreeningResult(
        provider="mock",
        result=result,
        matched_list=matched_list,
        risk_score=Decimal("90"),
        raw_response={"entry": f"in-flight-{result}"},
    )


class _Provider:
    """A sanctions provider during whose call something else happens."""

    provider_name = "mock"

    def __init__(self, verdict, meanwhile=None):
        self.verdict = verdict
        self.meanwhile = meanwhile
        self.calls = 0

    async def screen_vendor(self, **_):
        self.calls += 1
        if self.meanwhile is not None and self.calls == 1:
            await self.meanwhile()
        return _result(self.verdict)

    def installed(self):
        return patch("app.services.vendor_screening._adapter_for", AsyncMock(return_value=self))


async def _load(realdb, vendor_id) -> Vendor:
    async with realdb.sessionmaker(TENANT)() as s:
        return await s.get(Vendor, vendor_id)


async def _pair(realdb, name: str) -> tuple[uuid.UUID, uuid.UUID]:
    """A canonical, and a duplicate with one invoice still in review."""
    canonical = await _vendor(realdb, f"{name} Canonical")
    duplicate = await _vendor(realdb, f"{name} Duplicate")
    async with realdb.sessionmaker(TENANT)() as s:
        s.add(
            Invoice(
                organization_id=realdb.info(TENANT).org_id,
                invoice_number=f"MID-{uuid.uuid4().hex[:8]}",
                vendor_name=f"{name} Duplicate",
                vendor_id=duplicate,
                amount=Decimal("125.00"),
                currency="USD",
                status=InvoiceStatus.ready_for_review,
                correlation_id=uuid.uuid4(),
            )
        )
        await s.commit()
    return canonical, duplicate


async def _checks(realdb, screened_vendor_id) -> list[SanctionsCheck]:
    async with realdb.sessionmaker(TENANT)() as s:
        rows = await s.execute(
            select(SanctionsCheck).where(SanctionsCheck.screened_vendor_id == screened_vendor_id)
        )
        return list(rows.scalars())


async def _blocks(realdb, vendor_id) -> list[dict]:
    async with realdb.sessionmaker(TENANT)() as s:
        rows = await s.execute(
            select(AuditLog.details).where(
                AuditLog.entity_id == vendor_id, AuditLog.action == "vendor.payment_blocked"
            )
        )
        return list(rows.scalars())


async def _assert_no_hit_only_on_a_retired_vendor(realdb) -> None:
    """The invariant, over the whole tenant."""
    async with realdb.sessionmaker(TENANT)() as s:
        for row in await merged_unresolved_screens(s):
            assert row.canonical_vendor_id is not None
            assert (await s.get(Vendor, row.canonical_vendor_id)).payments_blocked is True


async def _assert_held(realdb, canonical, duplicate, verdict) -> None:
    held = await _load(realdb, canonical)
    assert held.payments_blocked is True
    assert "merged into this one" in held.payments_blocked_reason
    assert "Duplicate" not in held.payments_blocked_reason
    # Its own screen is still its own.
    assert held.screening_status not in ("match", "review")
    # The duplicate's own invoice, on the canonical since the merge.
    async with realdb.sessionmaker(TENANT)() as s:
        [invoice] = (
            (await s.execute(select(Invoice).where(Invoice.vendor_id == canonical))).scalars().all()
        )
        assert (await vendor_payability(s, [invoice]))[invoice.id].sanctions_hold is not None

    retired = await _load(realdb, duplicate)
    assert retired.screening_status == ("match" if verdict is MATCH else "review")
    [check] = await _checks(realdb, duplicate)
    assert (check.vendor_id, check.result) == (canonical, verdict[0])

    [details] = await _blocks(realdb, canonical)
    assert details["merged_vendor_id"] == str(duplicate)
    assert details["newly_blocked"] is True
    await _assert_no_hit_only_on_a_retired_vendor(realdb)


async def _post(realdb, path, role="ap_manager", **body):
    async with realdb.client(key=TENANT, role=role) as c:
        return await c.post(f"/api/vendors/{path}", json=body)


# --- a merge that commits while the provider is called ----------------------


@HITS
async def test_a_manual_screen_merged_mid_call_holds_the_canonical(realdb, verdict):
    canonical, duplicate = await _pair(realdb, "Manual")
    provider = _Provider(verdict, lambda: _merged(realdb, canonical, duplicate))
    with provider.installed():
        res = await _post(realdb, f"{duplicate}/screen")
    assert res.status_code == 200, res.text
    await _assert_held(realdb, canonical, duplicate, verdict)


@HITS
async def test_a_bulk_screen_merged_mid_call_holds_the_canonical(realdb, verdict):
    canonical, duplicate = await _pair(realdb, "Bulk")
    provider = _Provider(verdict, lambda: _merged(realdb, canonical, duplicate))
    with provider.installed():
        res = await _post(realdb, "bulk/screen", ids=[str(duplicate)])
    assert res.json()["screened"] == 1, res.text
    await _assert_held(realdb, canonical, duplicate, verdict)


async def test_a_bulk_hit_survives_a_later_failure(realdb):
    """Each result commits on its own, so the batch cannot lose one."""
    canonical, duplicate = await _pair(realdb, "Bulk Kept")
    other = await _vendor(realdb, "Bulk Failing")

    class _FailsSecond(_Provider):
        async def screen_vendor(self, **kw):
            if self.calls == 1:
                raise RuntimeError("provider down")
            return await super().screen_vendor(**kw)

    provider = _FailsSecond(MATCH, lambda: _merged(realdb, canonical, duplicate))
    with provider.installed():
        res = await _post(realdb, "bulk/screen", ids=[str(duplicate), str(other)])
    assert res.status_code == 200, res.text
    assert [s["id"] for s in res.json()["skipped"]] == [str(other)]
    await _assert_held(realdb, canonical, duplicate, MATCH)


async def _sweep(realdb, provider) -> tuple[int, int, int]:
    with provider.installed():
        return await vendor_rescreen._sweep_tenant(
            realdb.info(TENANT).db_name, None, datetime.now(UTC) - timedelta(days=30)
        )


async def _only_due(realdb, vendor_id) -> None:
    async with realdb.sessionmaker(TENANT)() as s:
        await s.execute(
            update(Vendor).where(Vendor.id != vendor_id).values(last_screened_at=datetime.now(UTC))
        )
        await s.commit()


@HITS
async def test_a_sweep_screen_merged_mid_call_holds_the_canonical(realdb, verdict):
    canonical, duplicate = await _pair(realdb, "Sweep")
    await _only_due(realdb, duplicate)
    provider = _Provider(verdict, lambda: _merged(realdb, canonical, duplicate))
    screened, new_flags, failures = await _sweep(realdb, provider)
    assert (screened, new_flags, failures) == (1, 1, 0)
    await _assert_held(realdb, canonical, duplicate, verdict)


async def test_a_sweep_still_drops_a_hit_on_a_vendor_deactivated_mid_call(realdb):
    vendor_id = await _vendor(realdb, "Deactivated Alone")
    await _only_due(realdb, vendor_id)

    async def _deactivate():
        async with realdb.client(key=TENANT, role="ap_manager") as c:
            res = await c.patch(f"/api/vendors/{vendor_id}", json={"status": "inactive"})
            assert res.status_code == 200, res.text

    assert await _sweep(realdb, _Provider(MATCH, _deactivate)) == (0, 0, 0)
    assert await _checks(realdb, vendor_id) == []


async def test_a_clear_screen_merged_mid_call_holds_nobody(realdb):
    canonical, duplicate = await _pair(realdb, "Clear")
    provider = _Provider(CLEAR, lambda: _merged(realdb, canonical, duplicate))
    with provider.installed():
        assert (await _post(realdb, f"{duplicate}/screen")).status_code == 200
    assert (await _load(realdb, canonical)).payments_blocked is False
    assert await _blocks(realdb, canonical) == []


async def test_the_hold_lands_at_the_end_of_a_merge_chain(realdb):
    middle, duplicate = await _pair(realdb, "Chained")
    last = await _vendor(realdb, "Chained Last")

    async def _twice():
        await _merged(realdb, middle, duplicate)
        await _merged(realdb, last, middle)

    with _Provider(MATCH, _twice).installed():
        assert (await _post(realdb, f"{duplicate}/screen")).status_code == 200
    await _assert_held(realdb, last, duplicate, MATCH)
    assert (await _load(realdb, middle)).payments_blocked is False


async def test_a_canonical_blocked_already_keeps_its_reason_and_is_audited(realdb):
    canonical, duplicate = await _pair(realdb, "Already")
    assert (await _post(realdb, f"{canonical}/block", reason="Fraud case")).status_code == 200
    provider = _Provider(MATCH, lambda: _merged(realdb, canonical, duplicate))
    with provider.installed():
        assert (await _post(realdb, f"{duplicate}/screen")).status_code == 200
    assert (await _load(realdb, canonical)).payments_blocked_reason == "Fraud case"
    assert [d.get("newly_blocked") for d in await _blocks(realdb, canonical)] == [None, False]
    res = await _post(realdb, f"{canonical}/unblock")
    assert res.json()["detail"]["code"] == "vendor_unblock_merged_screen"


async def test_the_canonicals_live_card_is_closed(realdb, cards_enabled):  # noqa: F811
    canonical, duplicate = await _pair(realdb, "Carded")
    card = await _seed_card(realdb.sessionmaker(TENANT), cards_enabled, canonical)
    provider = _Provider(MATCH, lambda: _merged(realdb, canonical, duplicate))
    with provider.installed():
        res = await _post(realdb, f"{duplicate}/screen")
    revocation = res.json()["card_revocation"]
    assert (revocation["vendor_id"], revocation["cancelled"]) == (str(canonical), 1)
    async with realdb.sessionmaker(TENANT)() as s:
        assert (await s.get(VirtualCard, card)).status == "cancelled"


# --- the two transactions meeting on the lock --------------------------------


async def _record(realdb, session, vendor_id, verdict):
    return await record_screen(
        session,
        vendor=await session.get(Vendor, vendor_id),
        screening=_result(verdict),
        organization_id=realdb.info(TENANT).org_id,
        org_settings=None,
        check_type="manual",
    )


async def _until_waiting(realdb, task) -> None:
    """Until some other session of this database waits on a row lock."""
    async with realdb.sessionmaker(TENANT)() as s:
        for _ in range(500):
            assert not task.done(), "it did not wait for the lock"
            waiting = await s.scalar(
                text(
                    "SELECT count(*) FROM pg_stat_activity "
                    "WHERE datname = current_database() AND wait_event_type = 'Lock'"
                )
            )
            await s.rollback()
            if waiting:
                return
            await asyncio.sleep(0.01)
    raise AssertionError("nothing waited on a lock")


async def test_a_screen_waits_for_an_uncommitted_merge_and_then_sees_it(realdb):
    canonical, duplicate = await _pair(realdb, "Merge First")
    mk = realdb.sessionmaker(TENANT)
    async with mk() as merging, mk() as screening:
        await merge_vendors(
            merging,
            canonical_vendor_id=canonical,
            duplicate_vendor_ids=[duplicate],
            merged_by_user_id=None,
        )
        task = asyncio.create_task(_record(realdb, screening, duplicate, MATCH))
        await _until_waiting(realdb, task)
        await merging.commit()
        await task
        await screening.commit()
    await _assert_held(realdb, canonical, duplicate, MATCH)


@HITS
async def test_a_merge_waits_for_an_uncommitted_hit_and_then_refuses(realdb, verdict):
    canonical, duplicate = await _pair(realdb, "Screen First")
    async with realdb.sessionmaker(TENANT)() as screening:
        await _record(realdb, screening, duplicate, verdict)
        task = asyncio.create_task(_merge(realdb, canonical, duplicate))
        await _until_waiting(realdb, task)
        await screening.commit()
        res = await task
    assert res.status_code in (409, 422), res.text
    if verdict is REVIEW:
        assert res.json()["detail"]["code"] == VENDOR_MERGE_UNRESOLVED_SCREEN
    async with realdb.sessionmaker(TENANT)() as s:
        assert not (await merge_chain(s, duplicate)).merged


async def _canonical_locked_first(realdb, name: str) -> tuple[uuid.UUID, uuid.UUID]:
    """A pair whose canonical every in-order locker takes before the duplicate."""
    while True:
        canonical, duplicate = await _pair(realdb, name)
        if canonical < duplicate:
            return canonical, duplicate


_EDITS = {
    "patch": ("PATCH", "/api/vendors/{id}", {"name": "Renamed Trading"}),
    "w9": ("PATCH", "/api/tax/vendors/{id}/w9", {"tax_id": "12-3456789"}),
    "tin_verify": ("POST", "/api/tax/vendors/{id}/tin-verify", {"tax_id": "12-3456789"}),
    "enrichment": (
        "POST",
        "/api/enrichment/vendors/{id}/apply",
        {"fields": [{"field": "name", "value": "Renamed Trading"}]},
    ),
}


async def _edit(realdb, how: str, vendor_id):
    method, path, body = _EDITS[how]
    async with realdb.client(key=TENANT, role="ap_manager") as c:
        return await c.request(method, path.format(id=vendor_id), json=body)


async def _beside_an_in_order_locker(realdb, canonical, duplicate, request):
    """Run ``request`` while another session holds the canonical and then takes
    the duplicate, as an ERP sync or a merge does. A request holding the
    duplicate while it waits for the canonical would close a cycle."""
    async with realdb.sessionmaker(TENANT)() as other:

        async def lock(vendor_id):
            await other.execute(
                select(Vendor.id).where(Vendor.id == vendor_id).with_for_update(key_share=True)
            )

        await lock(canonical)
        task = asyncio.create_task(request)
        await _until_waiting(realdb, task)
        await other.execute(text("SET LOCAL lock_timeout = '5s'"))
        await lock(duplicate)
        await other.commit()
    return await task


@pytest.mark.parametrize("how", list(_EDITS))
async def test_an_edit_beside_an_in_order_locker_keeps_its_hit(realdb, how):
    canonical, duplicate = await _canonical_locked_first(realdb, "Contended")
    await _merged(realdb, canonical, duplicate)
    with _Provider(MATCH).installed():
        res = await _beside_an_in_order_locker(
            realdb, canonical, duplicate, _edit(realdb, how, duplicate)
        )
    assert res.status_code == 200, res.text
    await _assert_held(realdb, canonical, duplicate, MATCH)


async def test_a_revoke_beside_an_in_order_locker_holds_the_canonical(realdb):
    canonical, duplicate = await _canonical_locked_first(realdb, "Contended Revoke")
    hit = await _screen(realdb, duplicate, REVIEW, unblock=True)
    assert (await _adjudicate(realdb, duplicate, hit)).status_code == 201
    await _merged(realdb, canonical, duplicate)
    path = f"{duplicate}/screening/adjudication/revoke"
    res = await _beside_an_in_order_locker(
        realdb, canonical, duplicate, _post(realdb, path, "cfo", reason="New evidence.")
    )
    assert res.status_code == 200, res.text
    assert (await _load(realdb, canonical)).payments_blocked is True


async def test_an_invoice_for_a_vendor_being_screened_does_not_wait(realdb):
    canonical, duplicate = await _pair(realdb, "Invoiced")
    await _merged(realdb, canonical, duplicate)
    mk = realdb.sessionmaker(TENANT)
    async with mk() as screening, mk() as entry:
        await _record(realdb, screening, duplicate, MATCH)
        await entry.execute(text("SET LOCAL lock_timeout = '2s'"))
        for vendor_id in (canonical, duplicate):
            entry.add(
                Invoice(
                    organization_id=realdb.info(TENANT).org_id,
                    invoice_number=f"NOWAIT-{uuid.uuid4().hex[:8]}",
                    vendor_name="Invoiced",
                    vendor_id=vendor_id,
                    amount=Decimal("10.00"),
                    currency="USD",
                    status=InvoiceStatus.new,
                    correlation_id=uuid.uuid4(),
                )
            )
        await entry.commit()
        await screening.commit()
    assert (await _load(realdb, canonical)).payments_blocked is True


async def test_a_tin_changed_during_its_check_is_not_stamped_verified(realdb):
    """The vendor is locked after the TIN provider answers, so it can move."""
    vendor_id = await _vendor(realdb, "Rekeyed")

    async def _set(value):
        async with realdb.sessionmaker(TENANT)() as s:
            await s.execute(update(Vendor).where(Vendor.id == vendor_id).values(tax_id=value))
            await s.commit()

    class _Tin:
        provider_name = "mock"

        async def validate(self, **_):
            await _set("98-7654321")
            return SimpleNamespace(is_valid=True)

    await _set("12-3456789")
    with patch("app.api.tax._require_tin_adapter", lambda org: _Tin()):
        async with realdb.client(key=TENANT, role="ap_manager") as c:
            res = await c.post(f"/api/tax/vendors/{vendor_id}/tin-verify", json={})
    assert res.status_code == 409, res.text
    vendor = await _load(realdb, vendor_id)
    assert (vendor.tax_id, vendor.tin_verified_at) == ("98-7654321", None)


# --- an answer that cannot be stored ------------------------------------------

_SECRET = "Named Person 1970-01-01"


def _audit_fails(times: int | None = None):
    """The ``vendor.screened`` row fails, ``times`` times or always."""
    from app.services import vendor_screening

    real = vendor_screening.dispatch_audit
    failed = 0

    async def _dispatch(*args, **kw):
        nonlocal failed
        if times is None or failed < times:
            failed += 1
            raise RuntimeError(_SECRET)
        return await real(*args, **kw)

    return patch.object(vendor_screening, "dispatch_audit", _dispatch)


@pytest.mark.parametrize("how", [*_EDITS, "screen", "bulk"])
async def test_a_match_that_cannot_be_stored_fails_the_request(realdb, how, caplog):
    vendor_id = await _vendor(realdb, "Unstored")
    with _Provider(MATCH).installed(), _audit_fails():
        if how == "screen":
            res = await _post(realdb, f"{vendor_id}/screen")
        elif how == "bulk":
            res = await _post(realdb, "bulk/screen", ids=[str(vendor_id)])
        else:
            res = await _edit(realdb, how, vendor_id)
    assert res.status_code == 503, res.text
    assert _SECRET not in res.text
    assert _SECRET not in caplog.text
    # The edit went with it: nothing says this vendor was changed and screened.
    vendor = await _load(realdb, vendor_id)
    assert (vendor.name, vendor.tax_id, vendor.last_screened_at) == ("Unstored", None, None)
    assert await _checks(realdb, vendor_id) == []


async def test_a_vendor_is_not_created_without_the_hit_on_it(realdb):
    with _Provider(MATCH).installed(), _audit_fails():
        async with realdb.client(key=TENANT, role="ap_manager") as c:
            res = await c.post("/api/vendors", json={"name": "Never Made", "code": "NM-1"})
    assert res.status_code == 503, res.text
    async with realdb.sessionmaker(TENANT)() as s:
        assert await s.scalar(select(Vendor.id).where(Vendor.name == "Never Made")) is None


async def test_a_sweep_hit_merged_mid_call_is_tried_again(realdb):
    """No later tick selects a retired vendor."""
    canonical, duplicate = await _pair(realdb, "Sweep Retried")
    await _only_due(realdb, duplicate)
    provider = _Provider(MATCH, lambda: _merged(realdb, canonical, duplicate))
    with _audit_fails(times=1):
        assert await _sweep(realdb, provider) == (1, 1, 0)
    assert provider.calls == 1
    await _assert_held(realdb, canonical, duplicate, MATCH)


# --- a stamp taken off a retired vendor's hit ---------------------------------


async def _merged_with_a_cleared_hit(realdb, name: str, verdict):
    canonical, duplicate = await _pair(realdb, name)
    hit = await _screen(realdb, duplicate, verdict, unblock=True)
    assert (await _adjudicate(realdb, duplicate, hit)).status_code == 201
    await _merged(realdb, canonical, duplicate)
    assert (await _load(realdb, canonical)).payments_blocked is False
    return canonical, duplicate


@HITS
async def test_revoking_a_retired_vendors_adjudication_holds_the_canonical(realdb, verdict):
    canonical, duplicate = await _merged_with_a_cleared_hit(realdb, "Revoked", verdict)
    res = await _post(
        realdb, f"{duplicate}/screening/adjudication/revoke", "cfo", reason="New evidence."
    )
    assert res.status_code == 200, res.text
    assert (await _load(realdb, canonical)).payments_blocked is True
    await _assert_no_hit_only_on_a_retired_vendor(realdb)


@pytest.mark.parametrize("how", ["screen_fails", "screening_off", "hit_again"])
async def test_editing_a_retired_vendors_name_cannot_free_its_hit(realdb, how, monkeypatch):
    canonical, duplicate = await _merged_with_a_cleared_hit(realdb, "Edited", REVIEW)
    if how == "screening_off":
        monkeypatch.setattr("app.config.settings.vendor_screening_enabled", False)

    async def _down():
        if how == "screen_fails":
            raise RuntimeError("provider down")

    with _Provider(REVIEW, _down).installed():
        async with realdb.client(key=TENANT, role="ap_manager") as c:
            res = await c.patch(f"/api/vendors/{duplicate}", json={"name": "Edited Renamed"})
    assert res.status_code == 200, res.text
    assert (await _load(realdb, canonical)).payments_blocked is True
    assert len(await _blocks(realdb, canonical)) == 1
    await _assert_no_hit_only_on_a_retired_vendor(realdb)


# --- a new manual screen of a retired vendor ----------------------------------


async def test_a_manual_screen_of_a_retired_vendor_is_refused_and_names_the_canonical(realdb):
    middle, duplicate = await _pair(realdb, "Refused")
    last = await _vendor(realdb, "Refused Last")
    await _merged(realdb, middle, duplicate)
    await _merged(realdb, last, middle)

    provider = _Provider(MATCH)
    with provider.installed():
        res = await _post(realdb, f"{duplicate}/screen")
        bulk = await _post(realdb, "bulk/screen", ids=[str(duplicate)])
    assert res.status_code == 409, res.text
    detail = res.json()["detail"]
    assert detail["code"] == "vendor_screen_merged"
    assert detail["params"] == {"vendor_id": str(last), "vendor_name": "Refused Last"}
    assert "Refused Last" in detail["message"]
    assert bulk.json()["screened"] == 0
    assert bulk.json()["skipped"] == [
        {"id": str(duplicate), "reason": "vendor was merged into another"}
    ]
    assert provider.calls == 0
    assert await _checks(realdb, duplicate) == []


async def test_a_merge_on_its_audit_row_alone_counts(realdb):
    """A merge older than migration 0128 left nothing on the vendor."""
    canonical, duplicate = await _pair(realdb, "Audited")
    await _merged(realdb, canonical, duplicate)
    async with realdb.sessionmaker(TENANT)() as s:
        await s.execute(
            update(Vendor)
            .where(Vendor.id == duplicate)
            .values(merged_into_vendor_id=None, merged_at=None)
        )
        await s.commit()
    assert (await _post(realdb, f"{duplicate}/screen")).status_code == 409
    async with realdb.sessionmaker(TENANT)() as s:
        await _record(realdb, s, duplicate, MATCH)
        await s.commit()
    assert (await _load(realdb, canonical)).payments_blocked is True
    res = await _post(realdb, f"{canonical}/unblock")
    assert res.json()["detail"]["code"] == "vendor_unblock_merged_screen"


async def test_an_old_hit_with_no_screen_to_judge_may_be_screened_again(realdb):
    """Otherwise nothing could ever decide it (decisions §946, §979)."""
    canonical, duplicate = await _pair(realdb, "Legacy")
    await _screen(realdb, duplicate, CLEAR)
    await _merged(realdb, canonical, duplicate)
    await _forget_origins(realdb, canonical, duplicate)
    async with realdb.sessionmaker(TENANT)() as s:
        await s.execute(
            update(Vendor).where(Vendor.id == duplicate).values(screening_status="review")
        )
        await s.commit()

    with _Provider(REVIEW).installed():
        assert (await _post(realdb, f"{duplicate}/screen")).status_code == 200
        assert (await _load(realdb, canonical)).payments_blocked is True
        # Now there is one, so it is judged and not screened again.
        assert (await _post(realdb, f"{duplicate}/screen")).status_code == 409


# --- lifting the hold ---------------------------------------------------------


async def _held_canonical(realdb, name: str, verdict):
    canonical, duplicate = await _pair(realdb, name)
    provider = _Provider(verdict, lambda: _merged(realdb, canonical, duplicate))
    with provider.installed():
        assert (await _post(realdb, f"{duplicate}/screen")).status_code == 200
    return canonical, duplicate


async def test_the_block_stays_until_the_hit_is_decided(realdb):
    canonical, duplicate = await _held_canonical(realdb, "Undecided", REVIEW)
    res = await _post(realdb, f"{canonical}/unblock")
    assert res.status_code == 409, res.text
    detail = res.json()["detail"]
    assert detail["code"] == "vendor_unblock_merged_screen"
    assert detail["params"] == {"vendor_id": str(duplicate), "vendor_name": "Undecided Duplicate"}
    assert (await _load(realdb, canonical)).payments_blocked is True

    # The retired vendor is in the queue with the screen to judge.
    row = await _queue_row(realdb, duplicate)
    assert row["adjudicate_refusal"] is None
    assert (await _adjudicate(realdb, duplicate, row["latest_check_id"])).status_code == 201
    assert (await _post(realdb, f"{canonical}/unblock")).status_code == 200
    assert (await _load(realdb, canonical)).payments_blocked is False


async def test_whoever_cleared_the_match_may_not_lift_the_block(realdb):
    canonical, duplicate = await _held_canonical(realdb, "Two People", MATCH)
    row = await _queue_row(realdb, duplicate)
    res = await _post(
        realdb,
        f"{duplicate}/screening/adjudicate",
        "admin",
        reason="A different company of the same name.",
        sanctions_check_id=row["latest_check_id"],
    )
    assert res.status_code == 201, res.text
    adjudicator = uuid.UUID(res.json()["adjudicated_by_user_id"])
    assert (await _post(realdb, f"{canonical}/unblock", "admin")).status_code == 403

    # What still names the person counts it, on the row the queue shows.
    tally = await segregation_holds.open_records(realdb.info(TENANT).db_name, [adjudicator])
    assert tally[adjudicator][segregation_holds.KIND_OPEN_VENDOR_REVIEWS] == 1

    assert (await _post(realdb, f"{canonical}/unblock", "ap_manager")).status_code == 200


async def test_a_match_cleared_before_the_merge_bars_nobody(realdb):
    canonical, duplicate = await _pair(realdb, "Cleared Before")
    hit = await _screen(realdb, duplicate, MATCH, unblock=True)
    res = await _post(
        realdb,
        f"{duplicate}/screening/adjudicate",
        "admin",
        reason="A different company of the same name.",
        sanctions_check_id=str(hit),
    )
    assert res.status_code == 201, res.text
    await _merged(realdb, canonical, duplicate)
    assert (await _post(realdb, f"{canonical}/block", "admin")).status_code == 200
    assert (await _post(realdb, f"{canonical}/unblock", "admin")).status_code == 200

"""The streamed chart / vendor listing (decisions §610, §615).

``base.read_listing_pages`` walks an adapter's ``list_*_page`` to its end. The
pages before the last are handed over for the work absence cannot affect
(updating a vendor already linked by its id); the absence rules — dropping a
link whose id the pull lacks, linking or creating by a name counted across the
pull — run only over a walk that reached its last page. A walk that cannot
finish is still the 502 it was (§287), and says what it already applied.
"""

from __future__ import annotations

from unittest.mock import patch

import pytest
from sqlalchemy import select

from app.models.gl_account import GLAccount
from app.models.vendor import Vendor
from app.services.erp_adapters.base import (
    SYNC_LISTING_MAX_ROWS,
    ErpAdapter,
    ErpListingIncomplete,
    GLAccountPayload,
    ListingGap,
    ListingPage,
    VendorPayload,
    read_listing_pages,
)
from app.services.erp_link_realm import UNNAMED_REALM
from app.services.gl_account_sync import apply_chart_page
from app.services.vendor_sync import sync_vendors_from_erp

# ---------------------------------------------------------------------------
# read_listing_pages — no database
# ---------------------------------------------------------------------------


def _pages(*sizes: int, fail_at: int | None = None):
    """A ``fetch_page`` serving pages of ``sizes`` rows; page ``fail_at``
    (0-based) raises a failed read instead."""
    calls: list[str | None] = []

    async def fetch(cursor: str | None) -> ListingPage[int]:
        calls.append(cursor)
        index = 0 if cursor is None else int(cursor)
        if index == fail_at:
            raise ErpListingIncomplete("Fake", "vendors", ListingGap.fetch_failed)
        start = sum(sizes[:index])
        rows = list(range(start, start + sizes[index]))
        nxt = str(index + 1) if index + 1 < len(sizes) else None
        return ListingPage(rows=rows, next_cursor=nxt)

    return fetch, calls


async def test_a_walk_past_the_one_shot_bound_returns_every_row():
    size = SYNC_LISTING_MAX_ROWS // 2 + 1
    fetch, calls = _pages(size, size, size)
    partial: list[list[int]] = []

    async def on_partial(rows):
        partial.append(rows)

    rows = await read_listing_pages(
        fetch, provider="Fake", collection="vendors", on_partial_page=on_partial
    )

    assert len(rows) == 3 * size > SYNC_LISTING_MAX_ROWS
    assert rows == list(range(3 * size))
    assert calls == [None, "1", "2"]
    # Every page but the last went to the absence-free hook; the last never
    # does, since the caller's whole-listing run covers it.
    assert [len(p) for p in partial] == [size, size]


async def test_a_failed_page_raises_and_counts_what_was_applied():
    fetch, _ = _pages(5, 5, 5, fail_at=2)
    partial: list[list[int]] = []

    async def on_partial(rows):
        partial.append(rows)

    with pytest.raises(ErpListingIncomplete) as exc:
        await read_listing_pages(
            fetch, provider="Fake", collection="vendors", on_partial_page=on_partial
        )
    assert exc.value.gap is ListingGap.fetch_failed
    assert exc.value.pages_applied == 2
    assert len(partial) == 2


async def test_a_walk_past_its_page_budget_is_truncated():
    fetch, _ = _pages(1, 1, 1, 1)
    with pytest.raises(ErpListingIncomplete) as exc:
        await read_listing_pages(fetch, provider="Fake", collection="vendors", max_pages=3)
    assert exc.value.gap is ListingGap.truncated


async def test_a_repeated_cursor_is_a_failed_read_not_a_loop():
    async def fetch(cursor):
        return ListingPage(rows=[1], next_cursor="same")

    with pytest.raises(ErpListingIncomplete) as exc:
        await read_listing_pages(fetch, provider="Fake", collection="vendors")
    assert exc.value.gap is ListingGap.fetch_failed


async def test_the_default_page_is_the_whole_one_shot_listing():
    class _OneShot(ErpAdapter):
        async def list_vendors(self):
            return [VendorPayload(erp_vendor_id="1", name="A")]

    called = False

    async def on_partial(rows):
        nonlocal called
        called = True

    rows = await read_listing_pages(
        _OneShot({}).list_vendor_page,
        provider="Fake",
        collection="vendors",
        on_partial_page=on_partial,
    )
    assert [r.erp_vendor_id for r in rows] == ["1"]
    assert not called


def test_the_refusal_says_what_a_partial_walk_applied():
    from app.api.refusals import erp_pull_failure

    exc = ErpListingIncomplete("Fake", "vendors", ListingGap.fetch_failed)
    assert erp_pull_failure(exc).detail["params"] == {"provider": "Fake", "gap": "fetch_failed"}
    exc.pages_applied = 3
    detail = erp_pull_failure(exc).detail
    assert detail["code"] == "erp_listing_incomplete"
    assert detail["params"]["pages_applied"] == 3
    assert "nothing was synced" not in detail["message"]


class _FakeSession:
    """Only ``commit`` is reached by ``read_listing_committing_pages``."""

    def __init__(self, fail: Exception | None = None) -> None:
        self.fail = fail
        self.commits = 0

    async def commit(self) -> None:
        if self.fail is not None:
            raise self.fail
        self.commits += 1


async def test_a_local_commit_failure_is_not_reported_as_the_erps():
    """A page our own database refused is a 500, never the
    ``erp_listing_incomplete`` 502 that blames the gateway (decisions §615)."""
    import uuid

    from fastapi import HTTPException
    from sqlalchemy.exc import OperationalError

    from app.api.erp_listing_sync import read_listing_committing_pages

    fetch, _ = _pages(2, 2)
    broken = OperationalError("UPDATE vendors", {}, Exception("connection lost"))

    async def apply(rows):
        return None

    with pytest.raises(OperationalError) as exc:
        await read_listing_committing_pages(
            _FakeSession(fail=broken),
            fetch,
            provider="Fake",
            collection="vendors",
            org_id=uuid.uuid4(),
            apply_page=apply,
        )
    assert exc.value is broken
    assert not isinstance(exc.value, HTTPException)


async def test_an_erp_read_failure_is_still_the_coded_refusal():
    import uuid

    from fastapi import HTTPException

    from app.api.erp_listing_sync import read_listing_committing_pages

    fetch, _ = _pages(2, 2, 2, fail_at=2)
    session = _FakeSession()

    async def apply(rows):
        return None

    with pytest.raises(HTTPException) as exc:
        await read_listing_committing_pages(
            session,
            fetch,
            provider="Fake",
            collection="vendors",
            org_id=uuid.uuid4(),
            apply_page=apply,
        )
    assert exc.value.status_code == 502
    assert exc.value.detail["code"] == "erp_listing_incomplete"
    assert exc.value.detail["params"]["pages_applied"] == 2
    assert session.commits == 2


# ---------------------------------------------------------------------------
# page_only sync — real tenant DB
# ---------------------------------------------------------------------------


async def _add_vendor(realdb, **fields) -> None:
    mk = realdb.sessionmaker("a")
    async with mk() as s:
        s.add(Vendor(organization_id=realdb.info("a").org_id, status="active", **fields))
        await s.commit()


async def _by_name(realdb) -> dict[str, Vendor]:
    mk = realdb.sessionmaker("a")
    async with mk() as s:
        return {v.name: v for v in (await s.execute(select(Vendor))).scalars().all()}


async def test_a_page_updates_linked_vendors_and_fires_no_absence_rule(realdb):
    await _add_vendor(
        realdb, name="Old Name", erp_vendor_id="V1", erp_link_realm="realm-1", source="erp_sync"
    )
    # Linked under another company and absent from the page: a whole pull
    # would re-judge and drop it; a page must not.
    await _add_vendor(
        realdb, name="Elsewhere", erp_vendor_id="V9", erp_link_realm="realm-0", source="erp_sync"
    )
    # Unlinked, and named like a record on the page: a whole pull would link
    # it by name; a page cannot count the name across the listing.
    await _add_vendor(realdb, name="Acme", source="manual")

    mk = realdb.sessionmaker("a")
    async with mk() as s:
        result = await sync_vendors_from_erp(
            s,
            realdb.info("a").org_id,
            [
                {"erp_vendor_id": "V1", "name": "New Name"},
                {"erp_vendor_id": "V2", "name": "Acme"},
                {"erp_vendor_id": "V3", "name": "Brand New"},
            ],
            realm="realm-1",
            page_only=True,
        )
        await s.commit()

    assert result["updated"] == 1 and result["created"] == 0
    assert result["unlinked"] == [] and result["conflicts"] == []
    vendors = await _by_name(realdb)
    assert vendors["New Name"].erp_vendor_id == "V1"
    assert vendors["Elsewhere"].erp_vendor_id == "V9"
    assert vendors["Elsewhere"].erp_link_realm == "realm-0"
    assert vendors["Acme"].erp_vendor_id is None
    assert "Brand New" not in vendors


# ---------------------------------------------------------------------------
# POST /api/vendors/sync-erp over a paged adapter: interrupted, then resumed
# ---------------------------------------------------------------------------


class _PagedAdapter(ErpAdapter):
    erp_type = "mock"

    def __init__(self, pages: list[list[VendorPayload]], fail_at: int | None = None):
        self.pages = pages
        self.fail_at = fail_at

    async def list_vendor_page(self, cursor):
        index = 0 if cursor is None else int(cursor)
        if index == self.fail_at:
            raise ErpListingIncomplete("Fake", "vendors", ListingGap.fetch_failed)
        nxt = str(index + 1) if index + 1 < len(self.pages) else None
        return ListingPage(rows=self.pages[index], next_cursor=nxt)


async def _set_mock_erp(realdb) -> None:
    from app.models.organization import Organization

    mk = realdb.control_sessionmaker()
    async with mk() as s:
        org = (
            await s.execute(select(Organization).where(Organization.id == realdb.info("a").org_id))
        ).scalar_one()
        org.settings = {
            **(org.settings or {}),
            "erp": {"type": "mock", "integration_method": "direct"},
        }
        await s.commit()


async def test_an_interrupted_walk_keeps_its_updates_and_a_resumed_one_finishes(realdb):
    await _set_mock_erp(realdb)
    # A mock pull names no company, so its links are UNNAMED_REALM (§496).
    await _add_vendor(
        realdb, name="Old Name", erp_vendor_id="V1", erp_link_realm=UNNAMED_REALM, source="erp_sync"
    )
    await _add_vendor(realdb, name="Acme", source="manual")
    pages = [
        [VendorPayload(erp_vendor_id="V1", name="New Name")],
        [VendorPayload(erp_vendor_id="V2", name="Acme")],
        [VendorPayload(erp_vendor_id="V3", name="Brand New")],
    ]

    with patch(
        "app.services.erp_adapters.get_erp_adapter",
        return_value=_PagedAdapter(pages, fail_at=2),
    ):
        async with realdb.client(key="a", role="ap_manager") as c:
            resp = await c.post("/api/vendors/sync-erp")

    assert resp.status_code == 502, resp.text
    detail = resp.json()["detail"]
    assert detail["code"] == "erp_listing_incomplete"
    assert detail["params"]["pages_applied"] == 2
    vendors = await _by_name(realdb)
    # Page one's linked vendor was updated and committed despite the failure;
    # nothing was linked by name or created.
    assert vendors["New Name"].erp_vendor_id == "V1"
    assert vendors["Acme"].erp_vendor_id is None
    assert "Brand New" not in vendors

    with patch(
        "app.services.erp_adapters.get_erp_adapter",
        return_value=_PagedAdapter(pages),
    ):
        async with realdb.client(key="a", role="ap_manager") as c:
            resp = await c.post("/api/vendors/sync-erp")

    assert resp.status_code == 200, resp.text
    vendors = await _by_name(realdb)
    # The whole walk runs the full sync: the name link and the create land.
    assert vendors["Acme"].erp_vendor_id == "V2"
    assert vendors["Brand New"].erp_vendor_id == "V3"
    assert vendors["New Name"].erp_vendor_id == "V1"


# ---------------------------------------------------------------------------
# The chart: apply_chart_page and POST /api/gl-accounts/sync-erp (§615)
# ---------------------------------------------------------------------------


async def _add_account(realdb, **fields) -> None:
    mk = realdb.sessionmaker("a")
    async with mk() as s:
        s.add(GLAccount(organization_id=realdb.info("a").org_id, **fields))
        await s.commit()


async def _chart(realdb) -> dict[str, GLAccount]:
    mk = realdb.sessionmaker("a")
    async with mk() as s:
        return {a.code: a for a in (await s.execute(select(GLAccount))).scalars().all()}


def _gl(code: str, erp_id: str | None, name: str, **kw) -> GLAccountPayload:
    return GLAccountPayload(code=code, name=name, erp_account_id=erp_id, **kw)


async def test_a_chart_page_refreshes_linked_rows_and_fires_no_absence_rule(realdb):
    await _add_account(
        realdb, code="6000", name="Old Rent", erp_account_id="A1", erp_link_realm="realm-1"
    )
    # Linked under another company and absent from the page: rule 0 on a
    # whole pull would drop it; a page must not.
    await _add_account(
        realdb, code="6100", name="Elsewhere", erp_account_id="A9", erp_link_realm="realm-0"
    )
    # Unlinked, with a code on the page: rule 2 on a whole pull links it.
    await _add_account(realdb, code="6200", name="Manual")
    # Linked here, but the page lists its code under a second account too:
    # rule 3 needs the whole pull, so the page leaves the link alone.
    await _add_account(
        realdb, code="6300", name="Dup", erp_account_id="A3", erp_link_realm="realm-1"
    )

    mk = realdb.sessionmaker("a")
    async with mk() as s:
        result = await apply_chart_page(
            s,
            organization_id=realdb.info("a").org_id,
            entity_id=None,
            accounts=[
                _gl("6000", "A1", "Rent", active=False),
                _gl("6200", "A2", "Manual From ERP"),
                _gl("6300", "A3", "Dup"),
                _gl("6300", "A4", "Dup Twin"),
                _gl("7000", "A5", "Brand New"),
            ],
            realm="realm-1",
        )
        await s.commit()

    assert result.updated == 1 and result.created == 0 and result.linked == 0
    assert result.deactivated == ["6000"]
    assert (result.unlinked, result.link_changes, result.conflicts) == ([], [], [])
    chart = await _chart(realdb)
    assert chart["6000"].name == "Rent" and chart["6000"].is_active is False
    assert (chart["6100"].erp_account_id, chart["6100"].erp_link_realm) == ("A9", "realm-0")
    assert chart["6200"].erp_account_id is None
    assert chart["6300"].erp_account_id == "A3"
    assert "7000" not in chart


class _PagedChartAdapter(ErpAdapter):
    erp_type = "mock"

    def __init__(self, pages: list[list[GLAccountPayload]], fail_at: int | None = None):
        self.pages = pages
        self.fail_at = fail_at

    async def list_gl_account_page(self, cursor):
        index = 0 if cursor is None else int(cursor)
        if index == self.fail_at:
            raise ErpListingIncomplete("Fake", "accounts", ListingGap.fetch_failed)
        nxt = str(index + 1) if index + 1 < len(self.pages) else None
        return ListingPage(rows=self.pages[index], next_cursor=nxt)


async def test_an_interrupted_chart_walk_keeps_its_updates_and_a_resumed_one_finishes(realdb):
    await _set_mock_erp(realdb)
    # A mock pull names no company, so its links are UNNAMED_REALM (§496).
    await _add_account(
        realdb, code="6000", name="Old Rent", erp_account_id="A1", erp_link_realm=UNNAMED_REALM
    )
    await _add_account(realdb, code="6200", name="Manual")
    pages = [
        [_gl("6000", "A1", "Rent")],
        [_gl("6200", "A2", "Manual")],
        [_gl("7000", "A3", "Brand New")],
    ]

    with patch(
        "app.services.erp_adapters.get_erp_adapter",
        return_value=_PagedChartAdapter(pages, fail_at=2),
    ):
        async with realdb.client(key="a", role="ap_manager") as c:
            resp = await c.post("/api/gl-accounts/sync-erp")

    assert resp.status_code == 502, resp.text
    detail = resp.json()["detail"]
    assert detail["code"] == "erp_listing_incomplete"
    assert detail["params"]["pages_applied"] == 2
    chart = await _chart(realdb)
    # Page one's linked row was refreshed and committed despite the failure;
    # nothing was linked by code or created.
    assert chart["6000"].name == "Rent"
    assert chart["6200"].erp_account_id is None
    assert "7000" not in chart

    with patch(
        "app.services.erp_adapters.get_erp_adapter",
        return_value=_PagedChartAdapter(pages),
    ):
        async with realdb.client(key="a", role="ap_manager") as c:
            resp = await c.post("/api/gl-accounts/sync-erp")

    assert resp.status_code == 200, resp.text
    body = resp.json()
    chart = await _chart(realdb)
    # The whole walk runs every rule: the code link and the create land;
    # page one's refresh is now `unchanged`.
    assert chart["6200"].erp_account_id == "A2"
    assert chart["7000"].erp_account_id == "A3"
    assert chart["6000"].erp_account_id == "A1"
    assert body["created"] == 1 and body["unchanged"] == 1


async def test_email_changes_staged_on_earlier_pages_are_counted_in_the_report(realdb):
    """A page stages and commits an existing vendor's ERP email change
    (decisions §643); the closing whole-listing run then finds that request
    already pending. The endpoint's report must still count it, or the person
    who ran the sync is told nothing awaits a second approver."""
    await _set_mock_erp(realdb)
    await _add_vendor(
        realdb,
        name="Paged Co",
        erp_vendor_id="V1",
        erp_link_realm=UNNAMED_REALM,
        source="erp_sync",
        email="ap@paged.test",
    )
    pages = [
        [VendorPayload(erp_vendor_id="V1", name="Paged Co", email="new@paged-ap.test")],
        [VendorPayload(erp_vendor_id="V2", name="Second Page Co")],
    ]
    with patch(
        "app.services.erp_adapters.get_erp_adapter",
        return_value=_PagedAdapter(pages),
    ):
        async with realdb.client(key="a", role="ap_manager") as c:
            resp = await c.post("/api/vendors/sync-erp")

    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["email_changes_staged"] == 1
    assert "1 email change(s) awaiting approval" in body["message"]
    assert (await _by_name(realdb))["Paged Co"].email == "ap@paged.test"

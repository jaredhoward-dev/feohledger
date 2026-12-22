"""Merge.dev pages its chart and vendor syncs by Merge's own ``next`` cursor
(decisions §871).

The walks run against tools/fake-erp in process, which serves two rows a page
(``MERGE_LIST_PAGE_ROWS``) behind an opaque cursor. The page shapes Merge would
only send when something is wrong come from a mocked client.
"""

from __future__ import annotations

from decimal import Decimal
from unittest.mock import AsyncMock, patch

import httpx
import pytest
from sqlalchemy import select

from app.config import settings
from app.models.gl_account import GLAccount
from app.services.erp_adapters import merge_dev
from app.services.erp_adapters.base import (
    SYNC_LISTING_MAX_ROWS,
    ErpListingIncomplete,
    GLAccountPayload,
    ListingGap,
    read_listing_pages,
)
from app.services.erp_adapters.merge_dev import MergeDevAdapter
from app.services.gl_account_sync import sync_chart_from_erp, with_parent_codes
from tests.fake_erp_module import load_fake_erp

_FAKE_API = "http://fake-erp.test/merge/api/accounting/v1"

#: (page method, one-shot method, collection)
_STREAMED = [
    ("list_gl_account_page", "list_gl_accounts", "accounts"),
    ("list_vendor_page", "list_vendors", "contacts"),
]


def _adapter(**config) -> MergeDevAdapter:
    return MergeDevAdapter({"api_key": "k", "account_token": "tok", **config})


@pytest.fixture
def fake_merge(monkeypatch):
    """A fresh fake-erp as the adapter's only transport; ``gets`` records each
    request's ``(path, query parameters)``."""
    module = load_fake_erp()
    monkeypatch.setattr(module, "STATE", module._fresh_state())
    monkeypatch.setattr(settings, "erp_merge_api_base", _FAKE_API)
    gets: list[tuple[str, dict[str, str]]] = []

    async def record(request):
        gets.append((request.url.path.rsplit("/", 1)[-1], dict(request.url.params)))

    real_client = httpx.AsyncClient

    def client(*args, **kwargs):
        return real_client(
            *args,
            transport=httpx.ASGITransport(app=module.app),
            event_hooks={"request": [record]},
            **kwargs,
        )

    monkeypatch.setattr(merge_dev.httpx, "AsyncClient", client)
    monkeypatch.setattr(module, "gets", gets, raising=False)
    return module


@pytest.fixture
def merge_hosts(monkeypatch):
    """Merge's own regional hosts, whatever base this environment configures
    (`.env.development` names fake-erp, which outranks the region)."""
    monkeypatch.setattr(settings, "erp_merge_api_base", merge_dev.MERGE_REGION_BASES["US"])


async def _walk(fetch_page, collection: str = "accounts"):
    """``read_listing_pages`` over ``fetch_page``: (rows, the partial pages)."""
    partial: list[list] = []

    async def on_partial(rows):
        partial.append(list(rows))

    rows = await read_listing_pages(
        fetch_page, provider="Merge.dev", collection=collection, on_partial_page=on_partial
    )
    return rows, partial


def _account(n: int, **over) -> dict:
    return {
        "id": f"acct-{n}",
        "account_number": str(6000 + n),
        "name": f"Account {n}",
        "classification": "EXPENSE",
        "status": "ACTIVE",
        "parent_account": None,
        **over,
    }


def _contact(n: int, *, customer: bool = False) -> dict:
    return {
        "id": f"contact-{n}",
        "name": f"Contact {n}",
        "is_supplier": not customer,
        "is_customer": customer,
        "status": "ACTIVE",
        "phone_numbers": [],
        "addresses": [],
    }


# ---------------------------------------------------------------------------
# The walk equals the one-shot listing
# ---------------------------------------------------------------------------


async def test_a_chart_walk_over_several_pages_equals_the_one_shot_listing(fake_merge, monkeypatch):
    monkeypatch.setattr(
        fake_merge,
        "MERGE_ACCOUNT_FIXTURES",
        [*fake_merge.MERGE_ACCOUNT_FIXTURES, _account(1)],
    )
    whole = await _adapter().list_gl_accounts()
    fake_merge.gets.clear()

    rows, partial = await _walk(_adapter().list_gl_account_page)

    assert rows == whole
    assert [a.code for a in rows] == ["6100", "6200", "6300", "6900", "6001"]
    assert [len(p) for p in partial] == [2, 2]
    paths, queries = zip(*fake_merge.gets, strict=True)
    assert paths == ("accounts",) * 3
    # Only the cursor differs from page to page (Merge asks for that), and it
    # is Merge's own value, sent back as a parameter.
    assert [{k: v for k, v in q.items() if k != "cursor"} for q in queries] == [
        {"page_size": "100"}
    ] * 3
    assert [q.get("cursor") for q in queries] == [
        None,
        fake_merge._merge_cursor(2),
        fake_merge._merge_cursor(4),
    ]


async def test_a_vendor_walk_equals_the_one_shot_listing_and_expands_every_page(fake_merge):
    whole = await _adapter().list_vendors()
    fake_merge.gets.clear()

    rows, partial = await _walk(_adapter().list_vendor_page, "contacts")

    assert rows == whole
    # The third supplier's address is on page two: `expand` was sent there too.
    assert [v.erp_vendor_id for v in rows] == [f"merge-vendor-70{n}" for n in (1, 2, 3)]
    assert rows[2].address
    assert [len(p) for p in partial] == [2]
    assert [q["expand"] for _, q in fake_merge.gets] == ["addresses,phone_numbers"] * 2


async def test_a_page_of_customers_only_neither_fails_nor_ends_the_walk(fake_merge, monkeypatch):
    contacts = [
        _contact(1),
        _contact(2),
        _contact(3, customer=True),
        _contact(4, customer=True),
        _contact(5),
    ]
    monkeypatch.setattr(fake_merge, "MERGE_CONTACT_FIXTURES", contacts)

    rows, partial = await _walk(_adapter().list_vendor_page, "contacts")

    assert [v.erp_vendor_id for v in rows] == ["contact-1", "contact-2", "contact-5"]
    assert [len(p) for p in partial] == [2, 0]
    assert rows == await _adapter().list_vendors()


async def test_an_empty_collection_is_one_empty_last_page(fake_merge, monkeypatch):
    monkeypatch.setattr(fake_merge, "MERGE_ACCOUNT_FIXTURES", [])
    page = await _adapter().list_gl_account_page(None)
    assert (page.rows, page.next_cursor) == ([], None)


async def test_a_collection_past_the_one_shot_bound_is_walked_whole(fake_merge, monkeypatch):
    """The defect: past ``SYNC_LISTING_MAX_ROWS`` the one-shot listing raises,
    so the sync never ran. Served 100 a page, as Merge does."""
    monkeypatch.setattr(fake_merge, "MERGE_LIST_PAGE_ROWS", 100)
    total = SYNC_LISTING_MAX_ROWS + 1
    monkeypatch.setattr(fake_merge, "MERGE_ACCOUNT_FIXTURES", [_account(n) for n in range(total)])

    with pytest.raises(ErpListingIncomplete) as exc:
        await _adapter().list_gl_accounts()
    assert exc.value.gap is ListingGap.truncated

    rows, partial = await _walk(_adapter().list_gl_account_page)
    assert len({a.erp_account_id for a in rows}) == len(rows) == total
    assert len(partial) == SYNC_LISTING_MAX_ROWS // 100


# ---------------------------------------------------------------------------
# Parents across pages
# ---------------------------------------------------------------------------


def _family() -> list[dict]:
    """A child whose parent is two pages later, one whose parent is on an
    earlier page, one beside its parent, one whose parent is not listed."""
    return [
        _account(1, parent_account="acct-5"),
        _account(2),
        _account(3, parent_account="acct-2"),
        _account(4, parent_account="acct-3"),
        _account(5),
        _account(6, parent_account="acct-gone"),
    ]


async def test_a_parent_on_another_page_is_named_from_the_whole_walk(fake_merge, monkeypatch):
    monkeypatch.setattr(fake_merge, "MERGE_ACCOUNT_FIXTURES", _family())
    whole = await _adapter().list_gl_accounts()
    rows, _ = await _walk(_adapter().list_gl_account_page)

    first = rows[0]
    assert (first.parent_erp_account_id, first.parent_code) == ("acct-5", None)
    assert not first.reports_parent
    assert with_parent_codes(rows) == whole
    assert [a.parent_code for a in whole] == ["6005", None, "6002", "6003", None, None]


def test_with_parent_codes_keeps_a_code_the_adapter_gave_and_edits_nothing():
    given = GLAccountPayload(
        code="1", name="1", erp_account_id="1", parent_erp_account_id="2", parent_code="given"
    )
    bare = GLAccountPayload(code="3", name="3", erp_account_id="3", parent_erp_account_id="2")
    parent = GLAccountPayload(code="P", name="P", erp_account_id="2")
    out = with_parent_codes([given, bare, parent])
    assert [a.parent_code for a in out] == ["given", "P", None]
    assert bare.parent_code is None


async def test_a_streamed_chart_sync_stores_what_a_one_shot_one_does(
    realdb, fake_merge, monkeypatch
):
    monkeypatch.setattr(fake_merge, "MERGE_ACCOUNT_FIXTURES", _family())
    streamed, _ = await _walk(_adapter().list_gl_account_page)
    pulls = {"a": streamed, "b": await _adapter().list_gl_accounts()}

    stored = {}
    for tenant, accounts in pulls.items():
        async with realdb.sessionmaker(tenant)() as s:
            await sync_chart_from_erp(
                s,
                organization_id=realdb.info(tenant).org_id,
                entity_id=None,
                accounts=accounts,
                realm="merge-link",
            )
            await s.commit()
            rows = (await s.execute(select(GLAccount))).scalars().all()
            stored[tenant] = {r.code: (r.erp_account_id, r.name, r.parent_code) for r in rows}

    assert stored["a"] == stored["b"]
    assert stored["a"]["6001"] == ("acct-1", "Account 1", "6005")


# ---------------------------------------------------------------------------
# A page that cannot carry the walk on
# ---------------------------------------------------------------------------


def _json(body, status: int = 200) -> httpx.Response:
    return httpx.Response(status, json=body)


def _client(*answers):
    """Patch the adapter's client to give ``answers`` in turn."""
    cm = patch("httpx.AsyncClient")
    get = AsyncMock(side_effect=list(answers))
    cm_mock = cm.start()
    cm_mock.return_value.__aenter__.return_value.get = get
    return cm, get


_ROW = {"id": "x-1", "name": "X", "account_number": "1"}

_BAD_PAGES = {
    "server error": _json({"results": [_ROW], "next": None}, 500),
    "rate limited": _json({"detail": "throttled"}, 429),
    "refused": _json({"detail": "no"}, 401),
    "network error": httpx.ReadTimeout("slow"),
    "unparseable": httpx.Response(200, content=b"<html>"),
    "empty body": httpx.Response(200, content=b""),
    "not an object": _json([_ROW]),
    "no results": _json({"next": None}),
    "null results": _json({"results": None, "next": None}),
    "results not a list": _json({"results": {"0": _ROW}, "next": None}),
    "a row that is not an object": _json({"results": [_ROW, "x-2"], "next": None}),
    "a null row": _json({"results": [_ROW, None], "next": None}),
    "numeric next": _json({"results": [_ROW], "next": 2}),
    "false next": _json({"results": [_ROW], "next": False}),
    "blank next": _json({"results": [_ROW], "next": " "}),
    "empty next": _json({"results": [_ROW], "next": ""}),
    "next with a control character": _json({"results": [_ROW], "next": "a\nb"}),
    "oversized next": _json({"results": [_ROW], "next": "c" * 2049}),
    "next names this page": _json({"results": [_ROW], "next": "c2"}),
    "empty page with a next": _json({"results": [], "next": "c3"}),
}


@pytest.mark.parametrize("bad", _BAD_PAGES.values(), ids=_BAD_PAGES.keys())
@pytest.mark.parametrize(("page_method", "one_shot", "collection"), _STREAMED)
async def test_an_unusable_second_page_fails_the_read_never_ends_it(
    page_method, one_shot, collection, bad
):
    good = {"results": [_ROW], "next": "c2"}
    cm, get = _client(_json(good), bad, _json(good), bad)
    try:
        with pytest.raises(ErpListingIncomplete) as walk:
            await _walk(getattr(_adapter(), page_method), collection)
        assert get.await_count == 2
        with pytest.raises(ErpListingIncomplete) as whole:
            await getattr(_adapter(), one_shot)()
    finally:
        cm.stop()
    for exc in (walk.value, whole.value):
        assert (exc.gap, exc.collection) == (ListingGap.fetch_failed, collection)
    assert (walk.value.pages_applied, whole.value.pages_applied) == (1, 0)


async def test_a_po_or_change_feed_body_without_results_is_not_an_empty_collection():
    from datetime import UTC, datetime

    for read in (
        lambda a: a.list_pos_report(),
        lambda a: a.bill_change_feed(datetime(2026, 12, 1, tzinfo=UTC)),
    ):
        cm, _ = _client(_json({"detail": "maintenance"}))
        try:
            with pytest.raises(ErpListingIncomplete) as exc:
                await read(_adapter())
        finally:
            cm.stop()
        assert exc.value.gap is ListingGap.fetch_failed


async def test_a_po_total_is_never_read_through_a_float():
    body = (
        b'{"next": null, "results": [{"id": "po-1", "purchase_order_number": "PO-1",'
        b' "total_amount": 99999999999999.99, "currency": "USD"}]}'
    )
    cm, _ = _client(httpx.Response(200, content=body))
    try:
        pos = await _adapter().list_pos()
    finally:
        cm.stop()
    assert [p.total for p in pos] == [Decimal("99999999999999.99")]


async def test_a_cursor_cycle_fails_the_walk():
    a, b = ({"results": [_ROW], "next": n} for n in ("a", "b"))
    cm, get = _client(_json(a), _json(b), _json(a))
    try:
        with pytest.raises(ErpListingIncomplete) as exc:
            await _walk(_adapter().list_gl_account_page)
    finally:
        cm.stop()
    assert exc.value.gap is ListingGap.fetch_failed
    assert get.await_count == 3


@pytest.mark.parametrize("page_method", ["list_gl_account_page", "list_vendor_page"])
async def test_an_unusable_cursor_or_region_sends_nothing(page_method, merge_hosts):
    cm, get = _client()
    try:
        for adapter, cursor in [
            (_adapter(), ""),
            (_adapter(), 7),
            (_adapter(), "c" * 2049),
            (_adapter(region="MOON"), None),
        ]:
            with pytest.raises(ErpListingIncomplete) as exc:
                await getattr(adapter, page_method)(cursor)
            assert exc.value.gap is ListingGap.fetch_failed
    finally:
        cm.stop()
    get.assert_not_awaited()


async def test_a_cursor_that_looks_like_a_url_is_only_ever_a_parameter(merge_hosts):
    evil = "https://attacker.example/steal"
    cm, get = _client(
        _json({"results": [_ROW], "next": evil}), _json({"results": [_ROW], "next": None})
    )
    try:
        await _walk(_adapter(region="EU").list_gl_account_page)
    finally:
        cm.stop()
    base = "https://api-eu.merge.dev/api/accounting/v1"
    assert [c.args[0] for c in get.await_args_list] == [f"{base}/accounts"] * 2
    assert get.await_args_list[1].kwargs["params"]["cursor"] == evil


async def test_the_fake_refuses_a_cursor_it_never_issued(fake_merge):
    with pytest.raises(ErpListingIncomplete):
        await _adapter().list_gl_account_page("made-up")

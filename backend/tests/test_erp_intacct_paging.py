"""Sage Intacct's streamed chart and vendor listings (decisions §870).

A collection within ``SYNC_LISTING_MAX_ROWS`` is served as the one-shot listing;
the ``past_bound`` fixture lowers that bound so a small one is walked by key.
The walks run against tools/fake-erp in process, whose Intacct pages hold two
rows; the unusable answers come from a canned transport.
"""

from __future__ import annotations

import asyncio
import json

import httpx
import pytest

from app.config import settings
from app.services.erp_adapters import sage_intacct as intacct
from app.services.erp_adapters.base import (
    ErpListingIncomplete,
    ListingGap,
    read_listing_pages,
)
from tests.fake_erp_module import load_fake_erp

_API = "http://fake-erp/intacct/ia/api/v1"
_CONFIG = {
    "client_id": "c",
    "client_secret": "s",
    "company_id": "FAKECO",
    "user_id": "ws",
}
_REAL_CLIENT = httpx.AsyncClient


@pytest.fixture(autouse=True)
def _fresh_token_cache():
    intacct.clear_token_cache()
    yield
    intacct.clear_token_cache()


def _use_transport(monkeypatch, transport) -> None:
    monkeypatch.setattr(settings, "erp_intacct_api_base", _API)
    monkeypatch.setattr(
        intacct.httpx,
        "AsyncClient",
        lambda *args, **kwargs: _REAL_CLIENT(*args, transport=transport, **kwargs),
    )


@pytest.fixture
def fake(monkeypatch):
    """A fresh fake-erp as the adapter's only transport. ``queries`` records
    each query body; ``after_page`` runs once the first page is answered."""
    module = load_fake_erp()
    monkeypatch.setattr(module, "STATE", module._fresh_state())
    inner = httpx.ASGITransport(app=module.app)
    module.queries = []
    module.after_page = None

    class Recording(httpx.AsyncBaseTransport):
        async def handle_async_request(self, request):
            is_query = request.url.path.endswith("/services/core/query")
            if is_query:
                module.queries.append(json.loads(request.content))
            response = await inner.handle_async_request(request)
            if is_query and len(module.queries) == 1 and module.after_page:
                await response.aread()
                module.after_page()
            return response

    _use_transport(monkeypatch, Recording())
    return module


@pytest.fixture
def past_bound(monkeypatch):
    """Lowers the bound that chooses the key walk (not the one-shot listing's
    own), so three rows are past it."""
    monkeypatch.setattr(intacct, "SYNC_LISTING_MAX_ROWS", 2)


def _adapter() -> intacct.SageIntacctAdapter:
    return intacct.SageIntacctAdapter(_CONFIG)


def _walk(fetch_page, collection: str, applied: list | None = None):
    async def on_partial(rows):
        if applied is not None:
            applied.append(rows)

    return asyncio.run(
        read_listing_pages(
            fetch_page,
            provider="sage_intacct",
            collection=collection,
            on_partial_page=on_partial,
        )
    )


def _vendors(keys) -> list[dict]:
    return [
        {"key": str(k), "id": f"V-{k}", "name": f"Fake Vendor {k}", "status": "active"}
        for k in keys
    ]


# -- whole walks --------------------------------------------------------------


def test_the_vendor_walk_reads_every_page_by_key_and_matches_the_one_shot_listing(fake, past_bound):
    applied: list = []
    walked = _walk(_adapter().list_vendor_page, "vendors", applied)

    assert [v.erp_vendor_id for v in walked] == ["V-ACME", "V-BETA", "V-GONE"]
    assert [[v.erp_vendor_id for v in page] for page in applied] == [["V-ACME", "V-BETA"]]
    first, second = fake.queries
    assert "filters" not in first
    assert second["filters"] == [{"$gt": {"key": "12"}}]
    for query in fake.queries:
        assert (query["start"], query["size"]) == (1, 1000)
        assert query["orderBy"] == [{"key": "asc"}]
    assert {v.erp_vendor_id: v.active for v in walked}["V-GONE"] is False
    assert walked == asyncio.run(_adapter().list_vendors())


def test_the_chart_walk_matches_the_one_shot_listing(fake, past_bound):
    applied: list = []
    walked = _walk(_adapter().list_gl_account_page, "accounts", applied)

    assert [a.erp_account_id for a in walked] == ["key:20", "key:61", "key:62", "key:69"]
    assert [len(page) for page in applied] == [2]
    assert {a.code: a.active for a in walked}["6900"] is False
    assert walked == asyncio.run(_adapter().list_gl_accounts())


def test_keys_of_different_lengths_are_walked_as_numbers(fake, past_bound, monkeypatch):
    """As text, "10" and "100" sort before "9"."""
    keys = [100, 9, 10, 1000, 99, 11]
    monkeypatch.setattr(fake, "INTACCT_VENDOR_FIXTURES", _vendors(keys))
    walked = _walk(_adapter().list_vendor_page, "vendors")
    assert [v.erp_vendor_id for v in walked] == [f"V-{k}" for k in sorted(keys)]


def test_a_walk_goes_past_the_one_shot_bound(fake, monkeypatch):
    count = 10_001
    monkeypatch.setattr(fake, "INTACCT_VENDOR_FIXTURES", _vendors(range(1, count + 1)))
    monkeypatch.setattr(fake, "INTACCT_SERVER_MAX_PAGE_SIZE", 4000)

    walked = _walk(_adapter().list_vendor_page, "vendors")
    assert len({v.erp_vendor_id for v in walked}) == count
    assert len(fake.queries) == 11

    with pytest.raises(ErpListingIncomplete) as caught:
        asyncio.run(_adapter().list_vendors())
    assert caught.value.gap is ListingGap.truncated


@pytest.mark.parametrize("collection", ["vendors", "accounts"])
def test_within_the_bound_the_one_shot_listing_is_the_only_page(fake, collection):
    adapter = _adapter()
    page, one_shot = {
        "vendors": (adapter.list_vendor_page, adapter.list_vendors),
        "accounts": (adapter.list_gl_account_page, adapter.list_gl_accounts),
    }[collection]
    listing = asyncio.run(page(None))
    assert listing.next_cursor is None
    assert all("filters" not in q for q in fake.queries)
    assert listing.rows == asyncio.run(one_shot())


# -- the one-shot walk by ``start`` proves it read everything ---------------------


@pytest.mark.parametrize(
    ("after", "why"),
    [
        ([2, 3, 4, 5], "a row already read was deleted, so vendor 3 is never read"),
        ([1, 2, 3, 4], "a row not yet read was deleted"),
        ([0, 1, 2, 3, 4], "a row already read comes twice, with the count unchanged"),
    ],
)
def test_a_one_shot_listing_that_changed_under_the_walk_is_refused(fake, monkeypatch, after, why):
    _change_after_first_page(fake, monkeypatch, [1, 2, 3, 4, 5], after)
    with pytest.raises(ErpListingIncomplete) as caught:
        asyncio.run(_adapter().list_vendors())
    assert caught.value.gap is ListingGap.fetch_failed, why


def test_a_row_created_under_a_one_shot_listing_is_read(fake, monkeypatch):
    """A purchase order raised mid-sync must not fail the sync: it has the
    highest key, so it is on the last page and the count that page gives."""
    _change_after_first_page(fake, monkeypatch, [1, 2, 3, 4, 5], [1, 2, 3, 4, 5, 6])
    vendors = asyncio.run(_adapter().list_vendors())
    assert [v.erp_vendor_id for v in vendors] == [f"V-{k}" for k in range(1, 7)]


def test_an_equal_delete_and_create_is_the_one_change_a_one_shot_listing_misses(fake, monkeypatch):
    """The documented limit (decisions §870): vendor 1 goes and vendor 6 comes
    between two requests, so the count holds and vendor 3 is left out."""
    _change_after_first_page(fake, monkeypatch, [1, 2, 3, 4, 5], [2, 3, 4, 5, 6])
    vendors = asyncio.run(_adapter().list_vendors())
    assert [v.erp_vendor_id for v in vendors] == ["V-1", "V-2", "V-4", "V-5", "V-6"]


# -- the collection changing under the walk -------------------------------------


def _change_after_first_page(fake, monkeypatch, before, after) -> None:
    monkeypatch.setattr(fake, "INTACCT_VENDOR_FIXTURES", _vendors(before))
    fake.after_page = lambda: monkeypatch.setattr(fake, "INTACCT_VENDOR_FIXTURES", _vendors(after))


def test_deleting_a_row_already_read_skips_no_live_row(fake, past_bound, monkeypatch):
    """A walk by ``start`` would skip vendor 3 once vendor 1 is gone."""
    _change_after_first_page(fake, monkeypatch, [1, 2, 3, 4, 5], [2, 3, 4, 5])
    walked = _walk(_adapter().list_vendor_page, "vendors")
    assert [v.erp_vendor_id for v in walked] == ["V-1", "V-2", "V-3", "V-4", "V-5"]


def test_deleting_a_row_not_yet_read_fails_the_walk(fake, past_bound, monkeypatch):
    """The count cannot say whether a row was deleted or left out."""
    _change_after_first_page(fake, monkeypatch, [1, 2, 3, 4, 5], [1, 2, 4, 5])
    with pytest.raises(ErpListingIncomplete) as caught:
        _walk(_adapter().list_vendor_page, "vendors")
    assert caught.value.gap is ListingGap.fetch_failed
    assert caught.value.pages_applied == 1


def test_a_row_created_during_the_walk_is_read(fake, past_bound, monkeypatch):
    _change_after_first_page(fake, monkeypatch, [1, 2, 3], [1, 2, 3, 4])
    walked = _walk(_adapter().list_vendor_page, "vendors")
    assert [v.erp_vendor_id for v in walked] == ["V-1", "V-2", "V-3", "V-4"]


# -- a server that does not compare keys as numbers -----------------------------


def _page(keys, *, total=None, more=False, **meta) -> dict:
    keys = list(keys)
    return {
        "ia::result": _vendors(keys),
        "ia::meta": {
            "totalCount": len(keys) if total is None else total,
            "start": 1,
            "pageSize": 1000,
            "next": len(keys) + 1 if more else None,
            "previous": None,
            **meta,
        },
    }


@pytest.fixture
def canned(monkeypatch):
    """Serves ``answers`` in order: a page body, or a whole response."""

    class Canned:
        answers: list = []
        requests: list[httpx.Request] = []

        def handler(self, request):
            self.requests.append(request)
            if request.url.path.endswith("/oauth2/token"):
                return httpx.Response(200, json={"access_token": "t", "expires_in": 43200})
            answer = self.answers.pop(0)
            if isinstance(answer, Exception):
                raise answer
            if isinstance(answer, httpx.Response):
                return answer
            return httpx.Response(200, json=answer)

    served = Canned()
    served.answers, served.requests = [], []
    _use_transport(monkeypatch, httpx.MockTransport(served.handler))
    return served


def _serve_keys(monkeypatch, keys, *, order_as_text: bool, filter_as_text: bool) -> list[dict]:
    """Serves vendors ``keys`` two a page, by ``start`` and by a ``$gt`` on
    ``key``, compared as told. Returns the queries it will have been sent."""
    queries: list[dict] = []

    def handler(request):
        if request.url.path.endswith("/oauth2/token"):
            return httpx.Response(200, json={"access_token": "t", "expires_in": 43200})
        query = json.loads(request.content)
        queries.append(query)
        left = keys
        if query.get("filters"):
            after = query["filters"][0]["$gt"]["key"]
            left = [k for k in keys if (str(k) > after if filter_as_text else k > int(after))]
        left = sorted(left, key=str if order_as_text else int)
        skip = query["start"] - 1
        rest = left[skip : skip + 2]
        nxt = skip + 3 if len(left) > skip + 2 else None
        return httpx.Response(200, json=_page(rest, total=len(left), next=nxt))

    _use_transport(monkeypatch, httpx.MockTransport(handler))
    return queries


_TEXT_ORDERED = [9, 10, 100, 1000, 99]


def test_within_the_bound_keys_ordered_as_text_still_sync_whole(monkeypatch):
    """Such a company synced before §870, so the key proof must not stop it."""
    monkeypatch.setattr(intacct, "SYNC_LISTING_MAX_ROWS", len(_TEXT_ORDERED))
    queries = _serve_keys(monkeypatch, _TEXT_ORDERED, order_as_text=True, filter_as_text=True)
    applied: list = []
    walked = _walk(_adapter().list_vendor_page, "vendors", applied)
    assert sorted(v.erp_vendor_id for v in walked) == sorted(f"V-{k}" for k in _TEXT_ORDERED)
    assert applied == []
    assert all("filters" not in q for q in queries)


def test_past_the_bound_keys_ordered_as_text_are_refused(monkeypatch):
    monkeypatch.setattr(intacct, "SYNC_LISTING_MAX_ROWS", len(_TEXT_ORDERED) - 1)
    _serve_keys(monkeypatch, _TEXT_ORDERED, order_as_text=True, filter_as_text=True)
    with pytest.raises(ErpListingIncomplete) as caught:
        _walk(_adapter().list_vendor_page, "vendors")
    assert caught.value.gap is ListingGap.fetch_failed


@pytest.mark.parametrize(
    "keys",
    [[5, 40, 100, 300], [5, 20, 100, 300], [9, 10, 11, 100], [98, 99, 100, 101], range(1, 31)],
    ids=lambda keys: "-".join(map(str, list(keys)[:4])),
)
@pytest.mark.parametrize("order_as_text", [True, False])
@pytest.mark.parametrize("filter_as_text", [True, False])
def test_a_walk_is_whole_or_refused_however_the_server_compares_keys(
    past_bound, monkeypatch, keys, order_as_text, filter_as_text
):
    """Two rows a page, every mix of text and number comparison: the walk may
    fail, but it never returns with a row missing."""
    keys = list(keys)
    _serve_keys(monkeypatch, keys, order_as_text=order_as_text, filter_as_text=filter_as_text)
    try:
        walked = _walk(_adapter().list_vendor_page, "vendors")
    except ErpListingIncomplete as exc:
        assert exc.gap is ListingGap.fetch_failed
        assert order_as_text or filter_as_text
    else:
        assert sorted(v.erp_vendor_id for v in walked) == sorted(f"V-{k}" for k in keys)


# -- pages that cannot carry the walk on ----------------------------------------

_NO_KEY = {"id": "V-X", "name": "Fake Vendor X"}
_UNUSABLE = {
    "http error": httpx.Response(503, json={}),
    "refused": httpx.Response(400, json={"ia::result": {"ia::error": {"code": "x"}}}),
    "transport error": httpx.ConnectError("down"),
    "not json": httpx.Response(200, content=b"<html>"),
    "not an object": [],
    "empty object": {},
    "no result": {"ia::meta": {"totalCount": 0, "next": None}},
    "result not a list": {"ia::result": {"ia::error": {}}, "ia::meta": {"totalCount": 0}},
    "a row not an object": {"ia::result": ["x"], "ia::meta": {"totalCount": 1, "next": None}},
    "no meta": {"ia::result": _vendors([3, 4])},
    "meta not an object": {"ia::result": _vendors([3, 4]), "ia::meta": []},
    "no count": {"ia::result": _vendors([3, 4]), "ia::meta": {"next": None}},
    "count not a number": _page([3, 4], total="many"),
    "count a boolean": _page([3], total=True),
    "more, and no row": _page([], total=90_000, more=True),
    "the end, with rows uncounted for": _page([3, 4], total=9),
    "next not a number": _page([3, 4], total=90_000, next="later"),
    "next that goes nowhere": _page([3, 4], total=90_000, next=1),
}


@pytest.mark.parametrize("name", _UNUSABLE)
@pytest.mark.parametrize("cursor", [None, "2:2"])
def test_an_unusable_page_is_fetch_failed_never_an_empty_end(canned, name, cursor):
    canned.answers = [_UNUSABLE[name]]
    with pytest.raises(ErpListingIncomplete) as caught:
        asyncio.run(_adapter().list_vendor_page(cursor))
    assert caught.value.gap is ListingGap.fetch_failed


@pytest.mark.parametrize(
    "page",
    [
        pytest.param(_page([2, 3]), id="the cursor's own row again"),
        pytest.param(_page([4, 3]), id="keys out of order"),
        pytest.param(_page([3, 3]), id="a key twice"),
        pytest.param(_page(["3", "x"]), id="a key that is not a number"),
        pytest.param(_page([3]), id="fewer rows left than were unread"),
        pytest.param(_page([]), id="nothing left though two were unread"),
        pytest.param(
            {"ia::result": [_NO_KEY, *_vendors([4])], "ia::meta": {"totalCount": 2, "next": None}},
            id="a row with no key",
        ),
    ],
)
def test_a_later_page_that_does_not_follow_on_is_fetch_failed(canned, page):
    canned.answers = [page]
    with pytest.raises(ErpListingIncomplete) as caught:
        asyncio.run(_adapter().list_vendor_page("2:2"))
    assert caught.value.gap is ListingGap.fetch_failed


_LISTINGS = ["list_vendors", "list_gl_accounts", "list_pos_report"]


@pytest.mark.parametrize("name", _UNUSABLE)
@pytest.mark.parametrize("listing", _LISTINGS)
def test_a_one_shot_listing_never_reads_an_unusable_later_page_as_its_end(canned, name, listing):
    """`{}` used to end the walk, and a row that is not an object was dropped."""
    first = _page([1, 2], total=4, more=True)
    canned.answers = [first, _UNUSABLE[name]]
    with pytest.raises(ErpListingIncomplete) as caught:
        asyncio.run(getattr(_adapter(), listing)())
    assert caught.value.gap is ListingGap.fetch_failed


@pytest.mark.parametrize(
    "last",
    [
        pytest.param(_page([3], total=4), id="fewer rows than counted"),
        pytest.param(_page([3, 4, 5], total=4), id="more rows than counted"),
        pytest.param(_page([2, 3], total=4), id="a key twice"),
        pytest.param(_page([3, 4], total=5), id="another count"),
        pytest.param(_page([3, 4], total=4, next=3), id="next that does not move on"),
    ],
)
@pytest.mark.parametrize("listing", _LISTINGS)
def test_a_one_shot_listing_whose_rows_do_not_add_up_is_fetch_failed(canned, last, listing):
    canned.answers = [_page([1, 2], total=4, more=True), last]
    with pytest.raises(ErpListingIncomplete) as caught:
        asyncio.run(getattr(_adapter(), listing)())
    assert caught.value.gap is ListingGap.fetch_failed


def test_rows_with_no_key_count_and_still_reach_the_chart_sync(canned):
    last = _page([3, 4], total=4)
    for row in last["ia::result"]:
        del row["key"]
    canned.answers = [_page([1, 2], total=4, more=True), last]
    accounts = asyncio.run(_adapter().list_gl_accounts())
    assert [a.erp_account_id for a in accounts] == ["key:1", "key:2", "", ""]


def test_a_refused_token_is_fetch_failed(monkeypatch):
    _use_transport(monkeypatch, httpx.MockTransport(lambda _r: httpx.Response(401, json={})))
    with pytest.raises(ErpListingIncomplete) as caught:
        asyncio.run(_adapter().list_gl_account_page(None))
    assert caught.value.gap is ListingGap.fetch_failed


@pytest.mark.parametrize("cursor", ["", "12", "12:", ":3", "-1:3", "1.5:3", "a:b", "٣:3", "1:2\n"])
def test_a_cursor_never_issued_is_refused_before_any_request(canned, cursor):
    with pytest.raises(ErpListingIncomplete) as caught:
        asyncio.run(_adapter().list_vendor_page(cursor))
    assert caught.value.gap is ListingGap.fetch_failed
    assert canned.requests == []


def test_a_collection_on_one_page_needs_no_key_order(canned):
    """An account with no key still reaches the sync, which reports it."""
    page = _page([9, 3])
    del page["ia::result"][1]["key"]
    canned.answers = [page]
    listing = asyncio.run(_adapter().list_gl_account_page(None))
    assert [a.erp_account_id for a in listing.rows] == ["key:9", ""]
    assert listing.next_cursor is None


def test_an_empty_collection_ends_the_walk(canned):
    canned.answers = [_page([])]
    assert _walk(_adapter().list_vendor_page, "vendors") == []


# -- the fake enforces the documented limits --------------------------------------


@pytest.mark.parametrize(
    "extra",
    [{"size": 4001}, {"size": 0}, {"start": 0}, {"filters": [{"$near": {"key": "1"}}]}],
    ids=str,
)
def test_the_fake_refuses_what_intacct_does_not_document(fake, extra):
    async def ask():
        async with intacct.httpx.AsyncClient() as client:
            return await client.post(
                f"{_API}/services/core/query",
                headers={"Authorization": f"Bearer {fake.INTACCT_TOKEN}"},
                json={"object": "accounts-payable/vendor", "fields": ["key"], **extra},
            )

    assert asyncio.run(ask()).status_code == 400

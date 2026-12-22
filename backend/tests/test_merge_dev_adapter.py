"""Merge.dev's bill push against Merge's published write contract (decisions §399).

Checked against https://docs.merge.dev/openapi/accounting.json and Merge's
write-error reference: a bill line's amount is `total_amount`, the create
answers `{model, warnings, errors}` with each error's `problem_type`, and only
that code (never `detail`) decides what the refusal is. The idempotency
lookup and header are in `test_erp_adapter_idempotency.py`, the exact-money
encoding in `test_erp_adapter_money_exact.py`, the webhook in
`test_merge_webhook.py`.
"""

from __future__ import annotations

import asyncio
import json
from datetime import UTC, date, datetime
from decimal import Decimal
from unittest.mock import AsyncMock, MagicMock, patch

import httpx
import pytest

from app.services.erp_adapters.base import InvoicePayload, LineItemPayload
from app.services.erp_adapters.merge_dev import MergeDevAdapter, invoice_sync_covers


def _run(coro):
    return asyncio.run(coro)


def _resp(status: int, body: dict | None = None) -> MagicMock:
    resp = MagicMock()
    resp.status_code = status
    resp.json = MagicMock(return_value=body if body is not None else {})
    return resp


def _payload(**overrides) -> InvoicePayload:
    base = dict(
        invoice_number="INV-7",
        vendor_name="Acme",
        amount=Decimal("120.00"),
        currency="USD",
        invoice_date=date(2026, 11, 1),
        correlation_id="corr-merge-7",
        vendor_erp_id="merge-vendor-701",
        gl_account="6100",
        gl_account_erp_id="merge-acct-6100",
        line_items=[
            LineItemPayload(
                line_number=1,
                description="Paper",
                total=Decimal("100.00"),
                gl_account="6100",
                gl_account_erp_id="merge-acct-6100",
            ),
            LineItemPayload(
                line_number=2,
                description="Licence",
                total=Decimal("20.00"),
                gl_account="6200",
                gl_account_erp_id="merge-acct-6200",
            ),
        ],
    )
    base.update(overrides)
    return InvoicePayload(**base)


_NO_BILL = _resp(200, {"next": None, "results": []})
_ADAPTER = {"api_key": "k", "account_token": "tok"}


def _push(create: MagicMock, *, reads: dict[str, MagicMock] | None = None, payload=None):
    """Post through the adapter: the lookup finds nothing, the create answers
    ``create``, and a record read (``contacts/…`` / ``accounts/…``) answers
    from ``reads`` (404 when absent)."""
    reads = reads or {}

    async def get(url, **kwargs):
        if url.endswith("/invoices"):
            return _NO_BILL
        for suffix, resp in reads.items():
            if url.endswith(suffix):
                return resp
        return _resp(404)

    with patch("httpx.AsyncClient") as cm:
        client = cm.return_value.__aenter__.return_value
        client.get = AsyncMock(side_effect=get)
        client.post = AsyncMock(return_value=create)
        result = _run(MergeDevAdapter(_ADAPTER).post_invoice(payload or _payload()))
    return result, client


def _refused(*problems: str, status: int = 400) -> MagicMock:
    return _resp(
        status,
        {"model": None, "errors": [{"problem_type": p, "detail": "x"} for p in problems]},
    )


# ---------------------------------------------------------------------------
# what is sent
# ---------------------------------------------------------------------------


def test_each_line_is_sent_with_its_amount_as_total_amount_on_its_own_account():
    created = _resp(201, {"model": {"id": "m1", "number": "INV-7", "total_amount": 120.00}})
    result, client = _push(created)
    assert result.success and result.erp_document_id == "m1"
    model = json.loads(client.post.await_args.kwargs["content"])["model"]
    assert model["line_items"] == [
        {"description": "Paper", "total_amount": 100.00, "account": "merge-acct-6100"},
        {"description": "Licence", "total_amount": 20.00, "account": "merge-acct-6200"},
    ]
    assert model["total_amount"] == 120.00 and model["inclusive_of_tax"] is True
    # Fields Merge's Invoice does not have, or a marker it never echoes back.
    for absent in ("purchase_order_number", "integration_params", "sub_total"):
        assert absent not in model


@pytest.mark.parametrize(
    ("lines", "reason"),
    [
        # Lines that do not add up to the approved amount: never posted.
        (
            [LineItemPayload(line_number=1, total=Decimal("99.00"), gl_account_erp_id="a")],
            "amount_mismatch",
        ),
        # A line with no amount and nothing to derive one from.
        ([LineItemPayload(line_number=1, gl_account_erp_id="a")], "line_amount_missing"),
        # A coded line whose account never synced.
        (
            [LineItemPayload(line_number=1, total=Decimal("120.00"), gl_account="6900")],
            "account_not_linked",
        ),
    ],
)
def test_a_bill_whose_lines_cannot_be_stated_is_refused_before_any_call(lines, reason):
    with patch("httpx.AsyncClient") as cm:
        result = _run(MergeDevAdapter(_ADAPTER).post_invoice(_payload(line_items=lines)))
    assert result.refusal_code == reason and result.not_posted and not result.retryable
    cm.assert_not_called()


# ---------------------------------------------------------------------------
# what a 2xx means
# ---------------------------------------------------------------------------


def test_a_posted_total_other_than_ours_is_never_success():
    result, _ = _push(_resp(201, {"model": {"id": "m1", "total_amount": 132.00}}))
    assert not result.success and not result.retryable
    assert result.refusal_code == "posted_total_mismatch"
    assert result.erp_document_id == "m1"  # Merge cannot void: left for a person


def test_a_created_model_with_no_total_is_unconfirmed():
    result, _ = _push(_resp(201, {"model": {"id": "m1"}}))
    assert not result.success and result.refusal_code == "posted_total_unconfirmed"


def test_a_2xx_with_no_model_id_is_not_a_confirmed_bill():
    result, _ = _push(_resp(201, {"model": {}, "errors": []}))
    assert not result.success and not result.retryable
    assert result.refusal_code == "bill_refused"
    assert result.not_posted is False  # nothing says it was not created


def test_a_2xx_carrying_errors_keeps_the_model_id_it_names():
    result, _ = _push(
        _resp(201, {"model": {"id": "m9"}, "errors": [{"problem_type": "PROVIDER_ERROR"}]})
    )
    assert result.refusal_code == "bill_refused" and result.not_posted is False
    assert result.erp_document_id == "m9"


# ---------------------------------------------------------------------------
# what a refusal means
# ---------------------------------------------------------------------------


def test_a_401_is_not_connected_and_not_retried():
    result, _ = _push(_resp(401, {"detail": "Invalid token"}))
    assert result.refusal_code == "not_connected"
    assert not result.retryable and result.not_posted


@pytest.mark.parametrize("problem", ["RELINK_NEEDED", "CREDENTIAL_REFRESH_FAILED"])
def test_a_link_that_needs_relinking_is_not_connected(problem):
    result, _ = _push(_refused(problem))
    assert result.refusal_code == "not_connected" and result.not_posted
    assert result.refusal_params == {"merge_problem": problem}


@pytest.mark.parametrize(
    "problem", ["DUPLICATE_MODEL_EXISTS", "MODEL_WITH_DUPLICATE_UNIQUE_FIELD_EXISTS"]
)
def test_a_duplicate_is_coded_but_stays_possibly_posted(problem):
    """The record holding the number may be our own earlier attempt, which
    Merge's synced copy did not yet show the lookup."""
    result, _ = _push(_refused(problem))
    assert result.refusal_code == "duplicate_document_number"
    assert result.not_posted is False and not result.retryable


def test_a_provider_error_names_an_archived_vendor():
    result, client = _push(
        _refused("PROVIDER_ERROR"),
        reads={"contacts/merge-vendor-701": _resp(200, {"id": "v", "status": "ARCHIVED"})},
    )
    assert result.refusal_code == "vendor_inactive" and result.not_posted


def test_a_provider_error_names_each_inactive_account_by_our_code():
    result, _ = _push(
        _refused("PROVIDER_ERROR"),
        reads={
            "contacts/merge-vendor-701": _resp(200, {"status": "ACTIVE"}),
            "accounts/merge-acct-6200": _resp(200, {"status": "INACTIVE"}),
            "accounts/merge-acct-6100": _resp(200, {"status": "ACTIVE"}),
        },
    )
    assert result.refusal_code == "account_inactive" and result.not_posted
    assert result.refusal_params == {"merge_problem": "PROVIDER_ERROR", "accounts": ["6200"]}


def test_a_provider_error_with_nothing_inactive_or_unreadable_is_bill_refused():
    """An unreadable record is "don't know", never "inactive". And a bare
    PROVIDER_ERROR is the integration's catch-all, which says nothing about
    whether a multi-step write left a bill: kept possibly posted."""
    result, _ = _push(_refused("PROVIDER_ERROR"))
    assert result.refusal_code == "bill_refused" and result.not_posted is False


def test_a_documented_not_created_problem_is_bill_refused():
    result, _ = _push(_refused("MISSING_REQUIRED_FIELD", "INVALID_FIELD_CHOICE"))
    assert result.refusal_code == "bill_refused" and result.not_posted
    assert result.refusal_params == {"merge_problem": "MISSING_REQUIRED_FIELD"}


@pytest.mark.parametrize(
    "create",
    [
        _refused("ERROR"),  # generic: says nothing about whether it landed
        _refused("MISSING_REQUIRED_FIELD", "SOMETHING_UNDOCUMENTED"),
        _resp(400, {"detail": "no errors array"}),
    ],
)
def test_an_undocumented_or_absent_problem_stays_possibly_posted(create):
    result, _ = _push(create)
    assert not result.success and not result.retryable
    assert result.refusal_code is None and result.not_posted is False
    assert result.message.startswith("Merge.dev post failed: HTTP 400")


def test_merges_rate_limit_stays_possibly_posted():
    """Whether Merge ever answers 429 after the write reached the integration
    is unverified (#654), so a 429 is an unknown outcome like a 5xx: not
    retried automatically, and a person's retry waits for a sync (§409)."""
    result, _ = _push(_refused("RATE_LIMITED", status=429))
    assert not result.success and not result.retryable and result.not_posted is False


@pytest.mark.parametrize("status", [500, 502, 503, 408])
def test_a_create_that_may_have_landed_is_not_retried_automatically(status):
    """The automatic retry would come within seconds, before Merge's listing
    may show a bill written through it, so the lookup could miss it and post a
    second one (the Idempotency-Key beta may be off). Possibly posted; a
    person's retry runs the lookup again (decisions §399)."""
    result, _ = _push(_refused("ERROR", status=status))
    assert not result.success and not result.retryable and result.not_posted is False


@pytest.mark.parametrize("exc", ["ReadTimeout", "RemoteProtocolError", "WriteTimeout"])
def test_a_lost_create_response_is_not_retried_automatically(exc):
    import httpx

    with patch("httpx.AsyncClient") as cm:
        client = cm.return_value.__aenter__.return_value
        client.get = AsyncMock(return_value=_NO_BILL)
        client.post = AsyncMock(side_effect=getattr(httpx, exc)("t"))
        result = _run(MergeDevAdapter(_ADAPTER).post_invoice(_payload()))
    assert not result.success and not result.retryable and result.not_posted is False
    assert "outcome unknown" in result.message


@pytest.mark.parametrize("exc", ["ConnectError", "ConnectTimeout"])
def test_a_create_that_never_connected_is_retried(exc):
    import httpx

    with patch("httpx.AsyncClient") as cm:
        client = cm.return_value.__aenter__.return_value
        client.get = AsyncMock(return_value=_NO_BILL)
        client.post = AsyncMock(side_effect=getattr(httpx, exc)("t"))
        result = _run(MergeDevAdapter(_ADAPTER).post_invoice(_payload()))
    assert not result.success and result.retryable


def test_a_401_on_the_lookup_is_not_connected_before_anything_is_sent():
    with patch("httpx.AsyncClient") as cm:
        client = cm.return_value.__aenter__.return_value
        client.get = AsyncMock(return_value=_resp(401))
        client.post = AsyncMock()
        result = _run(MergeDevAdapter(_ADAPTER).post_invoice(_payload()))
    assert result.refusal_code == "not_connected" and result.not_posted
    client.post.assert_not_awaited()


# ---------------------------------------------------------------------------
# the connection test
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("status", "body", "ok"),
    [
        (200, {"status": "COMPLETE"}, True),
        (200, {"status": "IDLE"}, True),
        (200, {}, True),
        # Merge answers 200 for a link that cannot write.
        (200, {"status": "RELINK_NEEDED"}, False),
        (200, {"status": "INCOMPLETE"}, False),
        (401, {}, False),
    ],
)
def test_the_connection_test_reads_the_linked_accounts_status(status, body, ok):
    with patch("httpx.AsyncClient") as cm:
        client = cm.return_value.__aenter__.return_value
        client.get = AsyncMock(return_value=_resp(status, body))
        assert _run(MergeDevAdapter(_ADAPTER).test_connection()) is ok


# ---------------------------------------------------------------------------
# an unknown region, outside the push
# ---------------------------------------------------------------------------


def test_an_unknown_region_fails_a_listing_as_incomplete_not_a_500():
    from app.services.erp_adapters.base import ErpListingIncomplete

    adapter = MergeDevAdapter({**_ADAPTER, "region": "mars"})
    for listing in (adapter.list_vendors, adapter.list_gl_accounts, adapter.list_pos_report):
        with patch("httpx.AsyncClient") as cm, pytest.raises(ErpListingIncomplete):
            _run(listing())
        cm.assert_not_called()


def test_an_unknown_region_reads_status_unknown():
    from app.services.erp_adapters.base import ErpInvoiceStatus

    with patch("httpx.AsyncClient") as cm:
        status = _run(MergeDevAdapter({**_ADAPTER, "region": "mars"}).get_invoice_status("b"))
    assert status is ErpInvoiceStatus.unknown
    cm.assert_not_called()


# ---------------------------------------------------------------------------
# the bill read the webhook makes
# ---------------------------------------------------------------------------


def test_bill_report_reads_the_bill_back_from_merge():
    from app.services.erp_adapters.base import ErpBillState

    with patch("httpx.AsyncClient") as cm:
        client = cm.return_value.__aenter__.return_value
        client.get = AsyncMock(return_value=_resp(200, {"id": "b1", "status": "VOID"}))
        report = _run(MergeDevAdapter(_ADAPTER).bill_report("b1"))
    assert report.state is ErpBillState.deleted and report.bill_id == "b1"
    assert client.get.await_args.args[0].endswith("/invoices/b1")


def test_bill_report_never_reads_an_unreadable_bill_as_gone():
    from app.services.erp_adapters.merge_dev import MergeBillNotFound

    adapter = MergeDevAdapter(_ADAPTER)
    with patch("httpx.AsyncClient") as cm:
        client = cm.return_value.__aenter__.return_value
        client.get = AsyncMock(return_value=_resp(404))
        with pytest.raises(MergeBillNotFound):
            _run(adapter.bill_report("b1"))
        client.get = AsyncMock(return_value=_resp(500))
        with pytest.raises(RuntimeError):
            _run(adapter.bill_report("b1"))
        # A body for another bill is not this bill's state.
        client.get = AsyncMock(return_value=_resp(200, {"id": "b2", "status": "VOID"}))
        with pytest.raises(RuntimeError):
            _run(adapter.bill_report("b1"))


# ---------------------------------------------------------------------------
# a retry after an attempt whose outcome is unknown waits for Merge's sync
# (decisions §405, GET /sync-status read 2026-11-14)
# ---------------------------------------------------------------------------

_SINCE = datetime(2026, 11, 14, 10, 0, tzinfo=UTC)
_AFTER = "2026-11-14T10:10:01Z"  # just past SYNC_SETTLE_MARGIN (10 min)
_BEFORE = "2026-11-14T09:55:00Z"


def _sync_row(model: str = "Invoice", **fields) -> dict:
    row = {"model_name": model, "model_id": f"accounting.{model}", "status": "DONE"}
    row.update(fields)
    return row


def _sync_status(*rows: dict, next_cursor: str | None = None) -> MagicMock:
    return _resp(200, {"next": next_cursor, "previous": None, "results": list(rows)})


@pytest.mark.parametrize(
    ("row", "covers"),
    [
        # Merge's own answer: complete through the last successful sync's start.
        (_sync_row(data_fresh_as_of=_AFTER), True),
        (_sync_row(data_fresh_as_of=_BEFORE), False),
        # Inside the margin: Merge may still have been writing the bill (§409).
        (_sync_row(data_fresh_as_of="2026-11-14T10:00:01Z"), False),
        (_sync_row(data_fresh_as_of="2026-11-14T10:05:00Z"), False),
        (_sync_row(last_sync_result="DONE", last_sync_start="2026-11-14T10:05:00Z"), False),
        # Exactly at the margin's end cannot be shown to see it either.
        (_sync_row(data_fresh_as_of="2026-11-14T10:10:00Z"), False),
        # Null: no sync has completed.
        (_sync_row(data_fresh_as_of=None, last_sync_result="DONE", last_sync_start=_AFTER), False),
        # Without the field: a link at rest whose last sync is DONE and began after.
        (_sync_row(last_sync_result="DONE", last_sync_start=_AFTER), True),
        (_sync_row(last_sync_result="DONE", last_sync_start=_BEFORE), False),
        # While SYNCING, last_sync_start is the running sync's.
        (_sync_row(status="SYNCING", last_sync_result="DONE", last_sync_start=_AFTER), False),
        (_sync_row(last_sync_result="FAILED", last_sync_start=_AFTER), False),
        (_sync_row(last_sync_result="PARTIALLY_SYNCED", last_sync_start=_AFTER), False),
        # A time with no zone cannot be ordered against ours.
        (_sync_row(data_fresh_as_of="2026-11-14T10:10:01"), False),
        (_sync_row(), False),
    ],
)
def test_invoice_sync_covers(row, covers):
    assert invoice_sync_covers(row, _SINCE) is covers


def _retry(
    sync: MagicMock | Exception,
    lookup: MagicMock = _NO_BILL,
    *,
    create: MagicMock | None = None,
):
    """A push after an attempt whose outcome is unknown: ``sync`` answers
    ``GET /sync-status`` (or is raised), ``lookup`` the pre-create lookup."""
    calls: list[str] = []

    async def get(url, **kwargs):
        calls.append(url.rsplit("/", 1)[-1])
        if url.endswith("/sync-status"):
            if isinstance(sync, Exception):
                raise sync
            return sync
        if url.endswith("/invoices"):
            return lookup
        return _resp(404)

    created = create or _resp(201, {"model": {"id": "m2", "number": "INV-7", "total_amount": 120}})
    with patch("httpx.AsyncClient") as cm:
        client = cm.return_value.__aenter__.return_value
        client.get = AsyncMock(side_effect=get)
        client.post = AsyncMock(return_value=created)
        result = _run(
            MergeDevAdapter(_ADAPTER).post_invoice(_payload(outcome_unknown_since=_SINCE))
        )
    return result, client, calls


def test_a_retry_after_a_sync_that_covers_the_attempt_creates_the_bill():
    result, client, calls = _retry(_sync_status(_sync_row(data_fresh_as_of=_AFTER)))
    assert result.success and result.erp_document_id == "m2"
    # Asked before the lookup, so the listing the lookup reads is that fresh.
    assert calls == ["sync-status", "invoices"]
    assert client.post.await_count == 1


def test_a_retry_before_merge_has_synced_is_refused_coded_and_sends_nothing():
    result, client, _calls = _retry(_sync_status(_sync_row(data_fresh_as_of=_BEFORE)))
    assert not result.success
    assert result.refusal_code == "merge_sync_pending"
    assert result.not_posted is True and result.retryable is False
    client.post.assert_not_awaited()


def test_a_retry_before_merge_has_synced_still_finds_the_bill_already_listed():
    """A listing that already shows the bill needs no wait: the bill is ours."""
    listed = _resp(
        200,
        {
            "next": None,
            "results": [
                {
                    "id": "m1",
                    "number": "INV-7",
                    "total_amount": 120,
                    "currency": "USD",
                    "status": "OPEN",
                }
            ],
        },
    )
    result, client, _calls = _retry(_sync_status(_sync_row(data_fresh_as_of=_BEFORE)), listed)
    assert result.success and result.erp_document_id == "m1"
    client.post.assert_not_awaited()


def test_a_sync_status_that_does_not_list_invoices_is_not_yet():
    result, client, _calls = _retry(_sync_status(_sync_row("Contact", data_fresh_as_of=_AFTER)))
    assert result.refusal_code == "merge_sync_pending"
    client.post.assert_not_awaited()


def test_the_invoice_row_is_found_on_a_later_page():
    pages = iter(
        [
            _sync_status(_sync_row("Account", data_fresh_as_of=_AFTER), next_cursor="c2"),
            _sync_status(_sync_row(data_fresh_as_of=_AFTER)),
        ]
    )
    seen_params: list[dict] = []

    async def get(url, **kwargs):
        if url.endswith("/sync-status"):
            seen_params.append(dict(kwargs.get("params") or {}))
            return next(pages)
        return _NO_BILL

    with patch("httpx.AsyncClient") as cm:
        client = cm.return_value.__aenter__.return_value
        client.get = AsyncMock(side_effect=get)
        client.post = AsyncMock(
            return_value=_resp(201, {"model": {"id": "m2", "total_amount": 120}})
        )
        result = _run(
            MergeDevAdapter(_ADAPTER).post_invoice(_payload(outcome_unknown_since=_SINCE))
        )
    assert result.success
    assert seen_params[1].get("cursor") == "c2"


@pytest.mark.parametrize(
    "sync",
    [_resp(503), _resp(200, {"results": "nope"}), "ReadTimeout"],
)
def test_an_unreadable_sync_status_sends_nothing_and_may_be_retried(sync):
    import httpx

    if isinstance(sync, str):
        sync = getattr(httpx, sync)("t")
    result, client, calls = _retry(sync)
    assert not result.success and result.retryable and result.not_posted is True
    assert "sync_status_unavailable" in result.message
    assert calls == ["sync-status"]
    client.post.assert_not_awaited()


def test_a_401_on_sync_status_is_not_connected():
    result, client, _calls = _retry(_resp(401))
    assert result.refusal_code == "not_connected" and result.not_posted is True
    client.post.assert_not_awaited()


def test_a_first_attempt_never_asks_for_the_sync_status():
    result, client = _push(_resp(201, {"model": {"id": "m1", "total_amount": 120}}))
    assert result.success
    assert not any(c.args[0].endswith("/sync-status") for c in client.get.await_args_list)


@pytest.mark.parametrize("exc", ["ConnectError", "ConnectTimeout"])
def test_a_create_that_never_connected_sent_nothing(exc):
    """Not an attempt whose outcome is unknown, so its retry waits for no sync."""
    import httpx

    with patch("httpx.AsyncClient") as cm:
        client = cm.return_value.__aenter__.return_value
        client.get = AsyncMock(return_value=_NO_BILL)
        client.post = AsyncMock(side_effect=getattr(httpx, exc)("t"))
        result = _run(MergeDevAdapter(_ADAPTER).post_invoice(_payload()))
    assert result.not_posted is True


# ---------------------------------------------------------------------------
# tenant deletion deletes the linked account (decisions §405)
# ---------------------------------------------------------------------------


def test_the_provider_side_step_names_the_webhook_its_key_and_the_api_key():
    step = MergeDevAdapter.provider_side_disconnect
    assert MergeDevAdapter.revokes_stored_access is True
    for needed in ("webhook", "signature key", "API key", "linked account"):
        assert needed in step


def test_revoke_deletes_the_linked_account_with_its_own_token():
    from app.services.erp_oauth import REVOKED

    with patch("httpx.AsyncClient") as cm:
        client = cm.return_value.__aenter__.return_value
        client.post = AsyncMock(return_value=_resp(200))
        outcome = _run(MergeDevAdapter({**_ADAPTER, "region": "EU"}).revoke_stored_access())
    assert outcome == REVOKED
    (call,) = client.post.await_args_list
    assert call.args[0] == "https://api-eu.merge.dev/api/accounting/v1/delete-account"
    assert call.kwargs["headers"]["X-Account-Token"] == "tok"
    assert call.kwargs["headers"]["Authorization"] == "Bearer k"


@pytest.mark.parametrize("answer", [401, 404, 500, "ConnectError", "missing_token"])
def test_a_linked_account_deletion_that_fails_is_failed_and_never_raises(answer, caplog):
    import httpx

    from app.services.erp_oauth import REVOKE_FAILED

    config = dict(_ADAPTER)
    with patch("httpx.AsyncClient") as cm:
        client = cm.return_value.__aenter__.return_value
        if answer == "ConnectError":
            client.post = AsyncMock(side_effect=httpx.ConnectError("t"))
        else:
            client.post = AsyncMock(return_value=_resp(answer if isinstance(answer, int) else 200))
        if answer == "missing_token":
            del config["account_token"]
        outcome = _run(MergeDevAdapter(config).revoke_stored_access())
    assert outcome == REVOKE_FAILED
    assert "tok" not in caplog.text and "Bearer" not in caplog.text


def test_the_settle_margin_is_minutes_not_seconds():
    """Guard against the margin being trimmed back to nothing: our client's own
    timeouts alone can run past a minute (httpx's 30 s is per operation)."""
    from datetime import timedelta

    from app.services.erp_adapters.merge_dev import SYNC_SETTLE_MARGIN

    assert SYNC_SETTLE_MARGIN >= timedelta(minutes=5)


# ---------------------------------------------------------------------------
# the change feed and the payment → bill read (decisions §504; Merge's
# Accounting OpenAPI spec read 2026-11-24)
# ---------------------------------------------------------------------------


def _page(results: list[dict], next_cursor: str | None = None) -> MagicMock:
    return _resp(200, {"next": next_cursor, "previous": None, "results": results})


def _routed(pages: dict[str, list[MagicMock]]):
    """A ``client.get`` answering each collection's pages in order."""
    calls: list[tuple[str, dict]] = []

    async def get(url, params=None, headers=None):
        path = url.rsplit("/", 1)[-1]
        calls.append((path, dict(params or {})))
        return pages[path].pop(0)

    return get, calls


def _pay(pid: str, *lines, type_: str | None = "ACCOUNTS_PAYABLE") -> dict:
    return {"id": pid, "type": type_, "applied_to_lines": list(lines)}


def _line(bill: str, kind: str = "INVOICE") -> dict:
    return {"related_object_id": bill, "related_object_type": kind, "applied_amount": "10.00"}


def test_changed_bills_reads_both_feeds_across_cursors_and_dedupes():
    since = datetime(2026, 11, 20, 9, 30, tzinfo=UTC)
    get, calls = _routed(
        {
            "invoices": [
                _page([{"id": "b1", "type": "ACCOUNTS_PAYABLE"}], next_cursor="c2"),
                _page(
                    [
                        {"id": "b2", "type": "ACCOUNTS_PAYABLE", "remote_was_deleted": True},
                        # Merge's filter let a receivable through: not a bill.
                        {"id": "ar1", "type": "ACCOUNTS_RECEIVABLE"},
                    ]
                ),
            ],
            "payments": [
                _page(
                    [
                        _pay("p1", _line("b1"), _line("b3")),
                        _pay("p2", _line("cn1", "CREDIT_NOTE"), _line("je1", "JOURNAL_ENTRY")),
                        _pay("p3", _line("ar2"), type_="ACCOUNTS_RECEIVABLE"),
                        # An unexpanded line is a bare id: nothing we can type.
                        _pay("p4", "line-id-only"),
                    ]
                )
            ],
        }
    )
    with patch("httpx.AsyncClient") as cm:
        cm.return_value.__aenter__.return_value.get = get
        bills = _run(MergeDevAdapter(_ADAPTER).changed_bills(since))
    assert bills == ["b1", "b2", "b3"]
    first_invoices, second_invoices, payments = calls
    assert first_invoices[1] == {
        "modified_after": "2026-11-20T09:30:00Z",
        "include_deleted_data": "true",
        "page_size": "100",
        "type": "ACCOUNTS_PAYABLE",
    }
    assert second_invoices[1]["cursor"] == "c2"
    assert payments[0] == "payments"
    assert payments[1]["expand"] == "applied_to_lines"
    assert payments[1]["modified_after"] == "2026-11-20T09:30:00Z"


def test_changed_bills_states_since_in_utc():
    from datetime import timedelta, timezone

    since = datetime(2026, 11, 20, 11, 30, tzinfo=timezone(timedelta(hours=2)))
    get, calls = _routed({"invoices": [_page([])], "payments": [_page([])]})
    with patch("httpx.AsyncClient") as cm:
        cm.return_value.__aenter__.return_value.get = get
        assert _run(MergeDevAdapter(_ADAPTER).changed_bills(since)) == []
    assert {c[1]["modified_after"] for c in calls} == {"2026-11-20T09:30:00Z"}


def test_changed_bills_refuses_a_naive_since_before_any_call():
    """A naive datetime would be read as the host's local time; refuse it
    rather than shift the change window by the server's UTC offset."""
    get, calls = _routed({"invoices": [_page([])], "payments": [_page([])]})
    with patch("httpx.AsyncClient") as cm:
        cm.return_value.__aenter__.return_value.get = get
        with pytest.raises(ValueError, match="timezone-aware"):
            _run(MergeDevAdapter(_ADAPTER).changed_bills(datetime(2026, 11, 20, 9, 30)))
    assert calls == []


@pytest.mark.parametrize("failing", ["invoices", "payments"])
@pytest.mark.parametrize("status", [401, 429, 500])
def test_changed_bills_never_returns_part_of_a_listing(failing, status):
    from app.services.erp_adapters.base import ErpListingIncomplete

    pages = {
        "invoices": [_page([{"id": "b1", "type": "ACCOUNTS_PAYABLE"}], next_cursor="c2")],
        "payments": [_page([_pay("p1", _line("b2"))], next_cursor="c2")],
    }
    pages[failing].append(_resp(status))
    if failing == "payments":
        pages["invoices"].append(_page([]))
    get, _ = _routed(pages)
    with patch("httpx.AsyncClient") as cm:
        cm.return_value.__aenter__.return_value.get = get
        with pytest.raises(ErpListingIncomplete):
            _run(MergeDevAdapter(_ADAPTER).changed_bills(datetime(2026, 11, 1, tzinfo=UTC)))


def test_changed_bills_past_the_row_cap_is_truncated_not_partial():
    from app.services.erp_adapters.base import ErpListingIncomplete, ListingGap

    async def get(url, params=None, headers=None):
        # A new cursor every page: one that repeats is a failed read (§871).
        sent = (params or {}).get("cursor", "")
        return _page([{"id": "b", "type": "ACCOUNTS_PAYABLE"}], next_cursor=f"{sent}+")

    with patch("httpx.AsyncClient") as cm:
        cm.return_value.__aenter__.return_value.get = get
        with pytest.raises(ErpListingIncomplete) as exc:
            _run(MergeDevAdapter(_ADAPTER).changed_bills(datetime(2026, 11, 1, tzinfo=UTC)))
    assert exc.value.gap is ListingGap.truncated


def test_bill_change_feed_carries_the_listings_deletions_and_its_upper_bound():
    """The invoice listing's ``remote_was_deleted`` rides out as ``deleted``
    (decisions §567): Merge documents it there, not on the single read. A
    deleted receivable or a deleted payment is not a deleted bill."""
    since = datetime(2026, 11, 20, 9, 30, tzinfo=UTC)
    until = datetime(2026, 11, 20, 21, 30, 45, 900, tzinfo=UTC)
    get, calls = _routed(
        {
            "invoices": [
                _page(
                    [
                        {"id": "b1", "type": "ACCOUNTS_PAYABLE", "remote_was_deleted": True},
                        {"id": "b2", "type": "ACCOUNTS_PAYABLE", "remote_was_deleted": False},
                        {"id": "ar1", "type": "ACCOUNTS_RECEIVABLE", "remote_was_deleted": True},
                    ]
                )
            ],
            "payments": [_page([{**_pay("p1", _line("b3")), "remote_was_deleted": True}])],
        }
    )
    with patch("httpx.AsyncClient") as cm:
        cm.return_value.__aenter__.return_value.get = get
        feed = _run(MergeDevAdapter(_ADAPTER).bill_change_feed(since, until))
    assert feed.bills == ["b1", "b2", "b3"]
    assert feed.deleted == frozenset({"b1"})
    assert {c[1]["modified_before"] for c in calls} == {"2026-11-20T21:30:45Z"}
    assert {c[1]["include_deleted_data"] for c in calls} == {"true"}


def test_bill_change_feed_with_no_until_asks_no_upper_bound():
    get, calls = _routed({"invoices": [_page([])], "payments": [_page([])]})
    with patch("httpx.AsyncClient") as cm:
        cm.return_value.__aenter__.return_value.get = get
        feed = _run(MergeDevAdapter(_ADAPTER).bill_change_feed(datetime(2026, 11, 1, tzinfo=UTC)))
    assert feed.bills == [] and feed.deleted == frozenset()
    assert all("modified_before" not in c[1] for c in calls)


def test_bill_change_feed_refuses_a_naive_until_before_any_call():
    get, calls = _routed({"invoices": [_page([])], "payments": [_page([])]})
    with patch("httpx.AsyncClient") as cm:
        cm.return_value.__aenter__.return_value.get = get
        with pytest.raises(ValueError, match="timezone-aware"):
            _run(
                MergeDevAdapter(_ADAPTER).bill_change_feed(
                    datetime(2026, 11, 1, tzinfo=UTC), datetime(2026, 11, 2)
                )
            )
    assert calls == []


def test_bills_for_payment_reads_the_payments_invoice_lines():
    with patch("httpx.AsyncClient") as cm:
        client = cm.return_value.__aenter__.return_value
        client.get = AsyncMock(
            return_value=_resp(
                200, _pay("p1", _line("b1"), _line("b1"), _line("cn", "CREDIT_NOTE"))
            )
        )
        assert _run(MergeDevAdapter(_ADAPTER).bills_for_payment("p1")) == ["b1"]
    assert client.get.await_args.args[0].endswith("/payments/p1")
    assert client.get.await_args.kwargs["params"] == {"expand": "applied_to_lines"}


@pytest.mark.parametrize(
    "answer", [_resp(404), _resp(500), _resp(200, {"id": "other", "applied_to_lines": []})]
)
def test_bills_for_payment_never_reads_an_unreadable_payment_as_applied_to_none(answer):
    with patch("httpx.AsyncClient") as cm:
        cm.return_value.__aenter__.return_value.get = AsyncMock(return_value=answer)
        with pytest.raises(RuntimeError):
            _run(MergeDevAdapter(_ADAPTER).bills_for_payment("p1"))


def test_merge_takes_no_payment_write_back_so_its_pushes_close_at_done():
    """Merge's Payment has no memo / reference field and no DELETE (decisions
    §504): a write-back could not be found again before a retry, told apart
    from a person's payment, or reversed. Until that changes, Merge is not a
    status-sync adapter, so a push is never left payable here."""
    from app.services.erp_adapters.base import PaymentPayload
    from app.services.erp_adapters.dispatcher import status_sync_adapter_keys

    adapter = MergeDevAdapter(_ADAPTER)
    assert adapter.supports_status_sync is False
    assert "merge_dev" not in status_sync_adapter_keys()
    payload = PaymentPayload(
        payment_id="pay-1",
        bill_id="b1",
        amount=Decimal("10.00"),
        currency="USD",
        paid_on=date(2026, 11, 20),
        pay_from_account_erp_id="acct",
    )
    with patch("httpx.AsyncClient") as cm:
        for write in (adapter.post_payment, adapter.void_payment):
            result = _run(write(payload))
            assert result.success is False and result.retryable is False
    cm.assert_not_called()


# ---------------------------------------------------------------------------
# The orphan-bill lookup (`find_posted_bill`, decisions §556 / §601): the push's
# own vendor + number match, read-only.
# ---------------------------------------------------------------------------

_FRESH = _sync_status(_sync_row(data_fresh_as_of=_AFTER))
_STALE = _sync_status(_sync_row(data_fresh_as_of=_BEFORE))


def _bill(**fields) -> dict:
    bill = {
        "id": "m1",
        "number": "INV-7",
        "contact": "merge-vendor-701",
        "total_amount": 120,
        "currency": "USD",
        "status": "OPEN",
    }
    bill.update(fields)
    return bill


def _listing(*bills: dict) -> MagicMock:
    return _resp(200, {"next": None, "results": list(bills)})


def _lookup(
    lookup: MagicMock | Exception = _NO_BILL,
    sync: MagicMock | Exception = _FRESH,
    *,
    payload: InvoicePayload | None = None,
):
    """Run ``find_posted_bill``: ``sync`` answers ``GET /sync-status``,
    ``lookup`` the invoice listing (either may be raised). Returns the answer
    (or the exception raised), the client and the GETs made, by last path
    segment."""
    calls: list[str] = []

    async def get(url, **kwargs):
        calls.append(url.rsplit("/", 1)[-1])
        answer = sync if url.endswith("/sync-status") else lookup
        if isinstance(answer, Exception):
            raise answer
        return answer

    with patch("httpx.AsyncClient") as cm:
        client = cm.return_value.__aenter__.return_value
        client.get = AsyncMock(side_effect=get)
        client.post = AsyncMock()
        try:
            answer = _run(
                MergeDevAdapter(_ADAPTER).find_posted_bill(
                    payload or _payload(outcome_unknown_since=_SINCE)
                )
            )
        except Exception as exc:  # noqa: BLE001 — the test reads what was raised
            answer = exc
    return answer, client, calls


def test_merge_offers_the_lookup_on_a_key_another_invoice_can_share():
    """Merge hands back no field of ours on the bill, so the key is vendor +
    number: offered, and checked against the tenant's other invoices (§566)."""
    from app.services.erp_adapters.dispatcher import adapter_class
    from app.services.erp_bill_void import lookup_supported

    assert MergeDevAdapter.supports_bill_lookup is True
    assert MergeDevAdapter.bill_lookup_key_shared is True
    assert adapter_class("merge_dev") is MergeDevAdapter
    assert lookup_supported({"erp": {"type": "merge_dev", "integration_method": "merge_dev"}})


def test_the_lookup_names_the_one_live_bill_on_the_key_with_gets_only():
    from app.services.erp_adapters.base import ErpInvoiceStatus, FoundBill

    found, client, calls = _lookup(_listing(_bill()))
    assert found == FoundBill(
        document_id="m1",
        document_number="INV-7",
        amount=Decimal("120"),
        currency="USD",
        status=ErpInvoiceStatus.open,
    )
    assert calls == ["sync-status", "invoices"]
    client.post.assert_not_awaited()
    params = client.get.await_args_list[-1].kwargs["params"]
    assert params["number"] == "INV-7"
    assert params["contact_id"] == "merge-vendor-701"
    assert params["type"] == "ACCOUNTS_PAYABLE"


def test_the_lookup_names_a_bill_at_another_total_the_push_would_refuse():
    """The person reads the bill's total; the push, on the same match, refuses
    it as a different document (`duplicate_document_number`)."""
    found, _client, _calls = _lookup(_listing(_bill(total_amount=99)))
    assert found.document_id == "m1" and found.amount == Decimal("99")
    result, client, _calls = _retry(_FRESH, _listing(_bill(total_amount=99)))
    assert result.refusal_code == "duplicate_document_number"
    client.post.assert_not_awaited()


def test_the_push_adopts_the_bill_the_lookup_names():
    found, _client, _calls = _lookup(_listing(_bill()))
    result, client, _calls = _retry(_FRESH, _listing(_bill()))
    assert result.success and result.erp_document_id == found.document_id
    client.post.assert_not_awaited()


def test_a_listing_current_since_the_attempt_with_no_bill_is_none():
    found, _client, calls = _lookup(_NO_BILL)
    assert found is None
    assert calls == ["sync-status", "invoices"]


def test_voided_and_deleted_bills_are_not_on_the_key():
    """Filtered out as the push filters them, so a current listing reads none."""
    found, _client, _calls = _lookup(
        _listing(_bill(status="VOID"), _bill(id="m2", remote_was_deleted=True))
    )
    assert found is None


def test_an_empty_listing_not_shown_current_is_never_none():
    from app.services.erp_adapters.merge_dev import MergeBillLookupFailed

    stale, _client, _calls = _lookup(_NO_BILL, _STALE)
    assert isinstance(stale, MergeBillLookupFailed)
    # No recorded time the outcome became unknown: nothing to be current since.
    untimed, _client, calls = _lookup(_NO_BILL, payload=_payload())
    assert isinstance(untimed, MergeBillLookupFailed)
    assert calls == ["invoices"]


def test_a_bill_already_listed_is_named_before_merge_has_synced():
    found, _client, _calls = _lookup(_listing(_bill()), _STALE)
    assert found.document_id == "m1"


@pytest.mark.parametrize(
    "listing",
    [
        _listing(_bill(), _bill(id="m2")),  # which is ours is not knowable
        _listing(_bill(id=None)),
        _listing(_bill(id="  ")),
        _listing(_bill(contact="merge-vendor-999")),  # Merge ignored the filter
    ],
)
def test_an_answer_that_cannot_name_one_bill_raises(listing):
    from app.services.erp_adapters.merge_dev import MergeBillLookupFailed

    answer, client, _calls = _lookup(listing)
    assert isinstance(answer, MergeBillLookupFailed)
    client.post.assert_not_awaited()


@pytest.mark.parametrize(
    ("lookup", "sync"),
    [
        (_resp(401), _FRESH),
        (_resp(500), _FRESH),
        (_resp(200, {"results": "nope"}), _FRESH),
        (httpx.ReadTimeout("t"), _FRESH),
        (_NO_BILL, _resp(401)),
        (_NO_BILL, _resp(503)),
        (_NO_BILL, httpx.ConnectError("x")),
    ],
)
def test_an_unreadable_answer_raises_never_none(lookup, sync):
    from app.services.erp_adapters.merge_dev import MergeBillLookupFailed

    answer, _client, _calls = _lookup(lookup, sync)
    assert isinstance(answer, MergeBillLookupFailed)


@pytest.mark.parametrize(
    "payload",
    [_payload(vendor_erp_id=None), _payload(invoice_number="  ")],
)
def test_a_payload_the_push_would_refuse_raises_before_any_call(payload):
    answer, client, calls = _lookup(_listing(_bill()), payload=payload)
    assert isinstance(answer, ValueError)
    assert calls == []


def test_recorded_unknown_since_reads_only_a_final_stamp():
    """The orphan lookup's payload carries the time the failed push's outcome
    became unknown; a stamp that is not final, unreadable, or on a push whose
    outcome is known gives no time, and nothing is substituted (§601)."""
    from app.services.erp import recorded_unknown_since

    stamp = _SINCE.isoformat()
    final = {
        "erp_outcome_unknown": True,
        "erp_outcome_unknown_at": stamp,
        "erp_outcome_unknown_at_final": True,
    }
    assert recorded_unknown_since(final) == _SINCE
    assert recorded_unknown_since({**final, "erp_outcome_unknown_at_final": False}) is None
    assert recorded_unknown_since({**final, "erp_outcome_unknown": False}) is None
    assert recorded_unknown_since({**final, "erp_outcome_unknown_at": "garbage"}) is None
    assert recorded_unknown_since({**final, "erp_outcome_unknown_at": "2026-11-14T10:00"}) is None
    assert recorded_unknown_since(None) is None


def test_the_orphan_lookup_payload_carries_the_recorded_time():
    from app.services import erp_bill_void

    org = MagicMock(settings={"erp": {"integration_method": "merge_dev"}})
    invoice = MagicMock(id="inv-1")
    state = MagicMock()
    state.scalar_one_or_none.return_value = {
        "erp_outcome_unknown": True,
        "erp_outcome_unknown_at": _SINCE.isoformat(),
        "erp_outcome_unknown_at_final": True,
    }
    db = MagicMock()
    db.execute = AsyncMock(return_value=state)
    with (
        patch.object(erp_bill_void, "shared_lookup_keys", AsyncMock(return_value=set())),
        patch(
            "app.services.provider_credentials.provider_config",
            AsyncMock(return_value={"integration_method": "merge_dev"}),
        ),
        patch("app.services.erp._fetch_line_items", AsyncMock(return_value=[])),
        patch("app.services.erp._resolve_erp_refs", AsyncMock(return_value=None)),
        patch("app.services.erp._build_payload", MagicMock(return_value=_payload())),
    ):
        payload = _run(erp_bill_void.lookup_payload(db, org, invoice))
    assert payload.outcome_unknown_since == _SINCE


# ---------------------------------------------------------------------------
# The push on a key another invoice shares (decisions §572 / §587 / §601).
# ---------------------------------------------------------------------------


def _shared_push(lookup: MagicMock, **overrides):
    """A first push (no unknown outcome) whose key another invoice shares."""

    async def get(url, **kwargs):
        return lookup if url.endswith("/invoices") else _resp(404)

    created = _resp(201, {"model": {"id": "m2", "number": "INV-7", "total_amount": 120}})
    with patch("httpx.AsyncClient") as cm:
        client = cm.return_value.__aenter__.return_value
        client.get = AsyncMock(side_effect=get)
        client.post = AsyncMock(return_value=created)
        result = _run(
            MergeDevAdapter(_ADAPTER).post_invoice(
                _payload(**{"bill_key_shared": True, **overrides})
            )
        )
    return result, client


@pytest.mark.parametrize("total", [120, 99])
def test_a_shared_key_with_a_bill_on_it_refuses_and_creates_nothing(total):
    result, client = _shared_push(_listing(_bill(total_amount=total)))
    assert not result.success and result.retryable is False
    assert result.refusal_code == "erp_bill_key_shared"
    # The lookup ran and an earlier attempt may have made that bill.
    assert result.not_posted is not True
    client.post.assert_not_awaited()


def test_a_shared_key_with_no_bill_on_it_still_creates():
    result, client = _shared_push(_NO_BILL)
    assert result.success and result.erp_document_id == "m2"
    assert client.post.await_count == 1


def test_a_shared_key_adopts_the_bill_a_person_confirmed():
    result, client = _shared_push(_listing(_bill()), confirmed_bill_id="m1")
    assert result.success and result.erp_document_id == "m1"
    client.post.assert_not_awaited()


def test_a_shared_key_refuses_a_bill_other_than_the_confirmed_one():
    result, client = _shared_push(_listing(_bill()), confirmed_bill_id="m9")
    assert result.refusal_code == "erp_bill_key_shared"
    client.post.assert_not_awaited()


def test_two_bills_on_a_shared_key_refuse_even_with_one_confirmed():
    result, client = _shared_push(_listing(_bill(), _bill(id="m2")), confirmed_bill_id="m1")
    assert result.refusal_code == "erp_bill_key_shared"
    client.post.assert_not_awaited()


@pytest.mark.parametrize("bill", [_bill(total_amount=99), _bill(currency="EUR")])
def test_the_confirmed_bill_at_a_figure_we_no_longer_have_refutes_the_confirmation(bill):
    """`duplicate_document_number`, which `services/erp._refutes_confirmation`
    reads as the confirmation refuted, so it is withdrawn (§588)."""
    from app.services.erp import _refutes_confirmation

    payload = _payload(bill_key_shared=True, confirmed_bill_id="m1")
    result, client = _shared_push(_listing(bill), confirmed_bill_id="m1")
    assert result.refusal_code == "duplicate_document_number"
    assert _refutes_confirmation(payload, result) is True
    client.post.assert_not_awaited()


def test_an_unshared_key_still_adopts_the_bill_at_our_total():
    result, client = _shared_push(_listing(_bill()), bill_key_shared=False)
    assert result.success and result.erp_document_id == "m1"
    client.post.assert_not_awaited()

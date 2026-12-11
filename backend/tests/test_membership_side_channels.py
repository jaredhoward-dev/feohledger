"""Nothing generated for one membership carries the other workspace (#614).

Security risk 7 of the issue: "Leaks through side channels: notification
emails, digests, assistant context, search, exports, audit summaries, or
caches keyed by user id that would mix two workspaces' data." The route
matrix (``test_membership_route_matrix.py`` case 4) reads every GET; this file
drives the things that are GENERATED for a person or a workspace and asserts
on what was rendered, never on a count:

* notification e-mails and in-app notices, for an event in each workspace
  addressed to the ONE account that belongs to both;
* who a role-addressed notice reaches;
* the scheduled-report e-mail (the only periodic e-mail the app sends: there
  is no notification digest), every report type;
* the conversational assistant on the ``mock`` adapter: the tool results the
  app assembles (the context a real model would be handed) and the answer
  built from them, the stream, the stored conversation and the usage meter;
* search, on every list that takes a search term;
* every export, in every format it offers.

Both workspaces are seeded by ``tests/_two_workspace.py``: one row in every
tenant table and the control-plane rows of each, every free-text field
carrying its workspace's marker, and every person-id column naming the shared
account. The control in each test is the same: the workspace's OWN marker is
in the rendered output, so an empty render cannot pass.

Not here: the data-subject export and erasure (the privacy tests own them),
notification PREFERENCES and device tokens (the notification tests), and
account-wide session revocation (the session tests).
"""

from __future__ import annotations

import re
import sys
import uuid
from datetime import UTC, date, datetime
from decimal import Decimal

import pytest
from sqlalchemy import select

from app.models.invoice import Invoice, InvoiceStatus
from tests._two_workspace import (
    MARKER_A,
    MARKER_B,
    marked_workspaces,
    searchable_text,
)
from tests.test_membership_route_matrix import _employee_get_routes, _fill, _query
from tests.test_tenant_auth_sweep import _production_chain_client

A, B = MARKER_A.lower(), MARKER_B.lower()

#: Words that exist in ONE workspace only and are not a marker, so a search
#: for one can be told from its own echo.
ONLY_IN_A, ONLY_IN_B = "aardvarkish", "zebracornish"


@pytest.fixture
async def marked(realdb, monkeypatch):
    """Both workspaces marked, plus one well-formed invoice in each that the
    shared account uploaded (the generic rows carry no legal status)."""
    # `notify_event` and the report sweep read the control plane through the
    # module-global factory: this test's loop, this slot's database.
    monkeypatch.setattr("app.database.control_session_factory", realdb.control_sessionmaker())
    async with marked_workspaces(realdb) as (account, seeds, controls):
        invoices = {}
        for key, marker, word in (("a", MARKER_A, ONLY_IN_A), ("b", MARKER_B, ONLY_IN_B)):
            invoices[key] = uuid.uuid4()
            async with realdb.sessionmaker(key)() as s:
                s.add(
                    Invoice(
                        id=invoices[key],
                        organization_id=realdb.info(key).org_id,
                        correlation_id=uuid.uuid4(),
                        invoice_number=f"{marker}-N1",
                        vendor_name=f"{marker} {word} Supplies",
                        invoice_date=date.today(),
                        amount=Decimal("100.00"),
                        currency="USD",
                        status=InvoiceStatus.ready_for_review,
                        uploaded_by_id=account.user_id,
                    )
                )
                await s.commit()
        yield account, seeds, controls, invoices


@pytest.fixture
def outbox(monkeypatch):
    """Every e-mail the app hands its adapter."""
    sent: list = []

    class _Spy:
        async def send(self, message):
            sent.append(message)

    # Every module that bound the factory by name, as well as its home.
    for name, module in list(sys.modules.items()):
        if name.startswith("app.") and hasattr(module, "get_email_adapter"):
            monkeypatch.setattr(module, "get_email_adapter", lambda: _Spy())
    return sent


def rendered(message) -> str:
    """Everything a recipient could see of one e-mail, lower-cased: every
    field the adapter is handed (subject, both bodies, preheader, links, the
    brand it is dressed in), and the text of each attachment."""
    parts = [repr(message)]
    for attachment in getattr(message, "attachments", None) or ():
        content = getattr(attachment, "content", None)
        if isinstance(content, bytes):
            parts.append(searchable_text(content))
        parts.append(repr(attachment))
    return "\n".join(parts).lower()


def _client(realdb, key: str, token: str):
    c = realdb.client(key=key, role=None)
    c.headers["Authorization"] = f"Bearer {token}"
    return c


# ---------------------------------------------------------------------------
# Notifications
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_a_notice_in_one_workspace_carries_nothing_of_the_other(realdb, marked, outbox):
    """The same account uploaded an invoice in each workspace; each is
    approved. Two e-mails go to the one address, each about its own
    workspace's invoice only; each in-app notice lands in its own workspace
    and is read only by that workspace's session."""
    from app.services.post_commit import drain_post_commit
    from app.services.workflow_engine import transition_invoice

    account, _seeds, _controls, invoices = marked
    for key in ("a", "b"):
        async with realdb.sessionmaker(key)() as s:
            inv = (await s.execute(select(Invoice).where(Invoice.id == invoices[key]))).scalar_one()
            await transition_invoice(s, inv, InvoiceStatus.approved, action_name="invoice.approved")
            await s.commit()
    await drain_post_commit()

    mine = [rendered(m) for m in outbox if m.to == account.email]
    about_a = [text for text in mine if f"{A}-n1" in text]
    about_b = [text for text in mine if f"{B}-n1" in text]
    assert len(about_a) == 1 and len(about_b) == 1, [m.subject for m in outbox]
    assert B not in about_a[0], "the e-mail about a's invoice carries something of b's"
    assert A not in about_b[0], "the e-mail about b's invoice carries something of a's"
    # No e-mail to anyone mixes the two.
    assert not [m.subject for m in outbox if A in rendered(m) and B in rendered(m)]

    for key, token, own, other in (("a", account.token_a, A, B), ("b", account.token_b, B, A)):
        async with _client(realdb, key, token) as c:
            listed = await c.get("/api/notifications")
        assert listed.status_code == 200, listed.text
        text = listed.text.lower()
        assert f"{own}-n1" in text, f"the notice is not in its own workspace ({key})"
        assert other not in text, f"{key}'s notification centre shows the other workspace's notice"


@pytest.mark.asyncio
async def test_a_role_addressed_notice_reaches_the_role_held_in_that_workspace(realdb, marked):
    """Admin in `a`, clerk in `b`: `b`'s admins do not include the account,
    and `a`'s clerks do not either."""
    from app.services.notification_dispatch import resolve_role_user_ids

    account, *_ = marked
    a_org, b_org = account.a.org_id, account.b.org_id
    assert account.user_id in await resolve_role_user_ids(a_org, "admin")
    assert account.user_id not in await resolve_role_user_ids(b_org, "admin")
    assert account.user_id in await resolve_role_user_ids(b_org, "ap_clerk")
    assert account.user_id not in await resolve_role_user_ids(a_org, "ap_clerk")


# ---------------------------------------------------------------------------
# Scheduled reports (the periodic e-mail)
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_a_scheduled_report_carries_only_its_own_workspace(realdb, marked, outbox):
    from app.models.scheduled_report import ScheduledReport
    from app.services.report_export import EXPORTERS
    from app.services.scheduled_reports import execute_schedule

    account, *_ = marked
    seen_own: dict[str, set[str]] = {"a": set(), "b": set()}
    for key, own, other in (("a", A, B), ("b", B, A)):
        for report_type in sorted(EXPORTERS):
            outbox.clear()
            async with realdb.sessionmaker(key)() as s:
                schedule_name = f"{own.upper()} {report_type}"
                schedule = ScheduledReport(
                    organization_id=realdb.info(key).org_id,
                    name=schedule_name,
                    report_type=report_type,
                    cadence="weekly",
                    recipients=[account.email],
                    period_days=30,
                    next_run_at=datetime.now(UTC),
                    created_by=account.user_id,
                )
                s.add(schedule)
                await s.flush()
                outcome = await execute_schedule(s, schedule, now=datetime.now(UTC))
                await s.commit()
            assert outcome["status"] == "success", (key, report_type, outcome)
            assert len(outbox) == 1
            text = rendered(outbox[0])
            assert other not in text, f"{key}'s {report_type} report carries the other workspace"
            if own in text.replace(schedule_name.lower(), ""):
                seen_own[key].add(report_type)
    # The reports are not empty: exactly these carry the workspace's own rows
    # (the rest are aggregates over payments / forecasts the seed has none of).
    for key in ("a", "b"):
        assert seen_own[key] == _REPORTS_WITH_ROWS, (key, seen_own[key])


# ---------------------------------------------------------------------------
# The assistant
# ---------------------------------------------------------------------------

#: One question per tool the mock adapter routes to.
_QUESTIONS = (
    "list invoices",
    "show pending approvals for everyone",
    "how much did we spend by vendor this year",
    f"find invoices mentioning {ONLY_IN_B}",
    f"find invoices mentioning {ONLY_IN_A}",
    "what is the cash flow forecast for the next 30 days",
    "what is our cash position",
    "forecast our payments for next month",
)


@pytest.mark.asyncio
@pytest.mark.plan("scale")
async def test_the_assistant_is_handed_only_its_own_workspace(realdb, marked):
    """Each question, asked through the account's `a` session: the tool
    results (what a real model would be given as context) and the answer hold
    nothing of `b`; and the same questions through the `b` session hold
    nothing of `a`."""
    account, *_ = marked
    for key, token, own, other in (("a", account.token_a, A, B), ("b", account.token_b, B, A)):
        tools, saw_own = set(), False
        async with _client(realdb, key, token) as c:
            for question in _QUESTIONS:
                resp = await c.post("/api/assistant/chat", json={"message": question})
                assert resp.status_code == 200, (key, question, resp.text[:300])
                text = resp.text.lower()
                assert other not in text, (
                    f"{key} session, {question!r}: the turn carries the other workspace"
                )
                saw_own = saw_own or own in text
                tools |= {t["tool"] for t in resp.json()["tool_invocations"]}
            streamed = await c.post("/api/assistant/chat/stream", json={"message": "list invoices"})
            assert streamed.status_code == 200, streamed.text[:300]
            assert other not in streamed.text.lower()
            assert own in streamed.text.lower()
        assert saw_own, f"no question returned any of {key}'s own rows: the control is blind"
        assert len(tools) >= 5, tools


@pytest.mark.asyncio
@pytest.mark.plan("scale")
async def test_a_conversation_and_its_meter_stay_in_their_workspace(realdb, marked):
    """A conversation the account had in `b` cannot be continued or read
    from its `a` session, and `b`'s turns are not on `a`'s meter."""
    account, *_ = marked
    async with _client(realdb, "a", account.token_a) as c:
        before = (await c.get("/api/assistant/usage")).json()
    async with _client(realdb, "b", account.token_b) as c:
        b_before = (await c.get("/api/assistant/usage")).json()
        turn = await c.post("/api/assistant/chat", json={"message": "list invoices"})
        assert turn.status_code == 200, turn.text[:300]
        conversation_b = turn.json()["conversation_id"]
        assert B in turn.text.lower()
        b_after = (await c.get("/api/assistant/usage")).json()
    # The turn WAS metered, in b: otherwise "a's meter did not move" is empty.
    assert b_after["request_count"] == b_before["request_count"] + 1
    assert b_after["total_tokens"] > b_before["total_tokens"]
    async with _client(realdb, "a", account.token_a) as c:
        after = (await c.get("/api/assistant/usage")).json()
        read = await c.get(f"/api/assistant/conversations/{conversation_b}")
        assert read.status_code == 404
        cont = await c.post(
            "/api/assistant/chat",
            json={"message": "and the rest?", "conversation_id": conversation_b},
        )
        assert B not in cont.text.lower()
        if cont.status_code == 200:
            assert cont.json()["conversation_id"] != conversation_b
        listed = await c.get("/api/assistant/conversations")
        assert conversation_b not in listed.text
        assert B not in listed.text.lower()
    assert after["request_count"] == before["request_count"]
    assert after["total_tokens"] == before["total_tokens"]


# ---------------------------------------------------------------------------
# Search
# ---------------------------------------------------------------------------

_SEARCH_PARAMS = ("search", "q")


def _search_routes() -> list[tuple[str, object, str]]:
    found = []
    for path, route in _employee_get_routes():
        stack = [route.dependant]
        while stack:
            dep = stack.pop()
            stack.extend(dep.dependencies)
            for q in dep.query_params:
                if (q.alias or q.name) in _SEARCH_PARAMS:
                    found.append((path, route, q.alias or q.name))
    return found


def test_the_search_surface_is_seen():
    paths = {path for path, _, _ in _search_routes()}
    assert len(paths) >= 20
    assert {"/api/invoices", "/api/vendors", "/api/purchase-orders", "/api/payments"} <= paths


@pytest.mark.asyncio
async def test_no_search_in_a_finds_a_row_of_b(realdb, marked):
    """Every list that takes a search term, searched from the `a` session
    for a word only `b` holds and for `b`'s marker itself."""
    account, seeds, controls, _ = marked
    info = account.a
    leaks, found_own = [], set()
    async with _production_chain_client(realdb, token=account.token_a, slug=info.slug) as c:
        for path, route, param in _search_routes():
            url, _ = _fill(path, seeds["a"], controls["a"], info.org_id)
            base = _query(path, route, seeds["a"])
            for term in (ONLY_IN_B, MARKER_B):
                resp = await c.get(url, params={**base, param: term})
                text = searchable_text(resp.content, resp.headers.get("content-type", ""))
                # A refusal may quote the term back; a 2xx answer may not
                # hold `b`'s marker at all.
                if resp.status_code < 300 and B in text:
                    leaks.append(f"GET {path}?{param}={term} -> {resp.status_code}")
            own = await c.get(url, params={**base, param: MARKER_A})
            if own.status_code == 200 and A in own.text.lower():
                found_own.add(path)
    assert not leaks, "searches in a that answered with b:\n  " + "\n  ".join(leaks)
    assert {"/api/invoices", "/api/vendors", "/api/purchase-orders"} <= found_own, found_own


# ---------------------------------------------------------------------------
# Exports
# ---------------------------------------------------------------------------

_RANGE = {"start": "2000-01-01", "end": "2100-01-01"}

#: Every export, in every format: (route, extra query). The route's path
#: parameters and required query are filled from the workspace's own rows.
_EXPORTS: list[tuple[str, dict[str, str]]] = [
    ("/api/audit/export", {**_RANGE, "format": "json"}),
    ("/api/audit/export", {**_RANGE, "format": "csv"}),
    ("/api/audit/export", {**_RANGE, "format": "pdf"}),
    ("/api/expenses/export", {}),
    ("/api/invoices/{invoice_id}/export", {"format": "json"}),
    ("/api/invoices/{invoice_id}/export", {"format": "csv"}),
    ("/api/workflows/{workflow_id}/export", {}),
    ("/api/payments/{payment_id}/remittance", {}),
]

#: Export routes this file does not get a document out of, each with why.
_EXPORTS_NOT_EXERCISED: dict[str, str] = {
    "/api/privacy/dsar/{request_id}/bundle": "the data-subject export: the privacy tests own it",
    "/api/reports/{report_id}/export": (
        "needs a saved report definition over a real data source; the matrix reads the "
        "route's refusal, and the report builder's own tests its content"
    ),
    "/api/positive-pay/{file_id}/download": "needs a generated bank file in object storage",
    "/api/payments/runs/{run_id}/remittance": "409 without a sent payment in the run",
    "/api/payments/runs/{run_id}/nacha": "409 unless the run is an exportable draft",
    "/api/analytics/export/{report}": "exercised below, once per report type and format",
}

#: The exports that carry the seeded workspace's own rows, pinned exactly, so
#: "no marker of the other workspace" is never said of an empty document.
#: The two it leaves out (`aging_snapshot`, `cashflow_forecast`) are totals with
#: no row text; they are still searched for the other workspace's marker.
_EXPORTS_WITH_ROWS: set[str] = {
    "/api/audit/export csv",
    "/api/audit/export json",
    "/api/audit/export pdf",
    "/api/expenses/export",
    "/api/invoices/{invoice_id}/export csv",
    "/api/invoices/{invoice_id}/export json",
    "/api/payments/{payment_id}/remittance",
    "/api/workflows/{workflow_id}/export",
    "analytics expense_register csv",
    "analytics expense_register pdf",
    "analytics invoice_register csv",
    "analytics invoice_register pdf",
    "analytics payment_register csv",
    "analytics payment_register pdf",
    "analytics vendor_spend csv",
    "analytics vendor_spend pdf",
}

#: The scheduled report types whose e-mail carries the workspace's own rows.
_REPORTS_WITH_ROWS: set[str] = {
    "expense_register",
    "invoice_register",
    "payment_register",
    "vendor_spend",
}

_EXPORT_PATH = re.compile(r"export|download|remittance|nacha|bundle|pdf|csv")


def test_every_export_route_is_exercised_or_named():
    paths = {path for path, _ in _employee_get_routes()}
    exports = {p for p in paths if _EXPORT_PATH.search(p)}
    covered = {p for p, _ in _EXPORTS} | set(_EXPORTS_NOT_EXERCISED)
    assert exports <= covered, f"export routes neither exercised nor named: {exports - covered}"
    assert covered <= paths, f"export cases for routes that are gone: {covered - paths}"


@pytest.mark.asyncio
async def test_no_export_from_a_carries_a_row_of_b(realdb, marked):
    from app.services.report_export import EXPORTERS

    account, seeds, controls, _ = marked
    info = account.a
    routes = dict(_employee_get_routes())
    cases = list(_EXPORTS)
    leaks, with_own, failed = [], set(), []
    async with _production_chain_client(realdb, token=account.token_a, slug=info.slug) as c:
        for path, extra in cases:
            url, unresolved = _fill(path, seeds["a"], controls["a"], info.org_id)
            assert not unresolved, (path, unresolved)
            resp = await c.get(url, params={**_query(path, routes[path], seeds["a"]), **extra})
            label = f"{path} {extra.get('format', '')}".strip()
            if resp.status_code != 200:
                failed.append(f"{label} -> {resp.status_code} {resp.text[:120]}")
                continue
            text = searchable_text(resp.content, resp.headers.get("content-type", ""))
            if B in text:
                leaks.append(label)
            if A in text:
                with_own.add(label)
        for report in sorted(EXPORTERS):
            for fmt in ("csv", "pdf"):
                resp = await c.get(f"/api/analytics/export/{report}", params={"format": fmt})
                label = f"analytics {report} {fmt}"
                if resp.status_code != 200:
                    failed.append(f"{label} -> {resp.status_code} {resp.text[:120]}")
                    continue
                text = searchable_text(resp.content, resp.headers.get("content-type", ""))
                if B in text:
                    leaks.append(label)
                if A in text:
                    with_own.add(label)
    assert not failed, "exports that did not produce a document:\n  " + "\n  ".join(failed)
    assert not leaks, f"exports from a that carry b: {leaks}"
    # The documents are not empty: these carry the workspace's own rows, the
    # PDFs included (their text layer is read, not their compressed bytes).
    assert with_own == _EXPORTS_WITH_ROWS, (
        f"exports that should carry a's own rows and do not: "
        f"{sorted(_EXPORTS_WITH_ROWS - with_own)}; "
        f"that newly do (add them): {sorted(with_own - _EXPORTS_WITH_ROWS)}"
    )

"""Each 400 / 404 / 409 a route refuses with is declared on that route.

FastAPI documents a route's success response and its validation 422 on its
own; a refusal the code raises itself (``raise HTTPException(404, ...)``) is
missing from the OpenAPI schema unless the route lists it in ``responses=``. A
client generator then has no type for it and a schema fuzzer reports a status
the schema says cannot happen. §676 documented every 422; this guard covers the
other three coded refusal statuses (decisions §960, §993).

How it reads a route, with no database: it walks the route table
(``iter_route_contexts``) and ``tests/refusal_scanner.py`` evaluates every
``raise`` the handler can reach in its own module: its body, the helpers it
calls (a ``_get_or_404``, a ``_refuse(409, ...)``), and the dependencies that
module defines, transitively. Each status must be in the operation's
``responses`` in ``app.openapi()``, which includes what the route's router
declares for all of its routes.

A status that cannot be resolved (``exc.status_code`` of a service's error) is
``?``, and fails like an undeclared one. Either make the code say it, or read
the code and record the answer in ``READ_BY_HAND``.

What it still cannot see, so a green run does not mean every refusal is
declared:

* a refusal raised inside another module: a dependency such as ``get_tenant``,
  ``ensure_in_entity_scope``, a ``services/`` function;
* an exception other than ``HTTPException`` that ``app.main`` maps to a status.

Routes left out of the schema (``include_in_schema=False``) are skipped: they
have no published operation to declare a response on.

``BASELINE`` lists the routes that still owe a declaration, with the statuses.
It only shrinks: a route that newly raises an undeclared refusal fails, and so
does a baselined entry that has since been declared (or stopped raising)
without being removed here.
"""

from __future__ import annotations

from functools import cache
from typing import NamedTuple

from fastapi import Depends, HTTPException, status
from fastapi.routing import APIRoute, iter_route_contexts

from app.api.refusals import ActionRefusal
from app.main import app
from tests.refusal_scanner import route_statuses, statuses_of

CHECKED_STATUSES = frozenset({400, 404, 409})

#: Stands for a status the scanner could not resolve.
UNREAD = "?"

#: The flattener must see the whole app; a collapse to a handful of routes
#: would otherwise pass having checked nothing (see test_audit_append_only).
_MIN_EXPECTED_OPERATIONS = 400

#: ``route -> {what the scanner could not resolve: the 400 / 404 / 409 it can
#: be on THIS route}``, read from the code that raises it. Keep it to what the
#: route reaches: several share one mapper and reach different refusals. An
#: entry the scanner no longer reports fails.
_OWNER = "app.api.workspace_owner._refused: exc.status"
_DISPUTE = "app.api.workspace_owner._dispute_refused: exc.status"
_EXTERNAL = "app.api.payments._external_refusal_http: r.http_status"
_ERP_LINK = "app.api.vendors._erp_adapter_for_link: exc.status_code"
READ_BY_HAND: dict[str, dict[str, str]] = {
    "POST /api/enrichment/vendors/consolidation/merge": {
        "app.api.enrichment.merge_vendor_consolidation: exc.status_code": "404 409"
    },
    "POST /api/exceptions/{exception_id}/record-erp-payment": {_EXTERNAL: "409"},
    "POST /api/exceptions/{exception_id}/void-erp-bill": {
        "app.api.exceptions.void_erp_bill: refused.status_code": "409"
    },
    # Above the CFO threshold: a 403, so nothing this guard checks.
    "POST /api/expense-reports/{report_id}/approve": {
        "app.services.expense_controls.report_approve_check: cfo.refusal": ""
    },
    "POST /api/organization/owner/claim": {_OWNER: "409"},
    "POST /api/organization/owner/claim/back-domain": {_OWNER: "404 409"},
    "POST /api/organization/owner/claim/cancel": {_OWNER: "404 409"},
    "POST /api/organization/owner/claim/cosign": {_OWNER: "404 409"},
    "POST /api/organization/owner/claim/withdraw": {_OWNER: "404"},
    "POST /api/organization/owner/dispute": {_DISPUTE: "409"},
    "POST /api/organization/owner/dispute/documents": {_DISPUTE: "404 409"},
    "POST /api/organization/owner/dispute/withdraw": {_DISPUTE: "404"},
    "POST /api/organization/owner/rehome": {
        "app.api.workspace_rehome._check: refused.status_code": "404 409"
    },
    "POST /api/payments/record-outside": {_EXTERNAL: "409"},
    "POST /api/payments/runs/{run_id}/record-outside": {
        "app.api.payments.record_run_paid_outside: refusal.http_status": "409",
        "app.services.external_payment.check_recordable: "
        "(await _state_refusals(db, [invoice], answering=answering)).get(invoice.id)": "409",
        "app.services.external_payment.run_payment_refusal: exc.refusal": "409",
    },
    "POST /api/platform-support/ownership-disputes/{dispute_id}/decide": {
        "app.api.platform_support.decide_ownership_dispute: exc.status": "404 409"
    },
    "POST /api/vendors/{vendor_id}/erp-links/link": {
        _ERP_LINK: "409",
        "app.api.vendors.link_vendor_erp_record: exc.status_code": "404 409",
    },
    "POST /api/vendors/{vendor_id}/erp-links/search": {
        _ERP_LINK: "409",
        "app.api.vendors.search_vendor_erp_records: exc.status_code": "409",
    },
    "POST /api/vendors/{vendor_id}/erp-links/unlink": {
        "app.api.vendors.unlink_vendor_erp: exc.status_code": "404 409"
    },
}

#: ``route -> (statuses, why)``: the code the route reaches raises them, but
#: not for this route. The scanner reads what can be raised, not which rows
#: exist. A status listed here is unguarded on that route, so before adding a
#: raise of the same status there, take the entry out.
_REREAD = "Only the re-read of the row the request has just created answers it."
NEVER_SENT: dict[str, tuple[str, str]] = {
    "GET /api/credit-memos": (
        "409",
        "memo_action_refusals runs the edit / apply / void gates and turns each "
        "refusal into a verdict on the row.",
    ),
    "POST /api/budgets": ("404", _REREAD),
    "POST /api/contracts": ("404", _REREAD),
    "POST /api/expense-policies": ("404", _REREAD),
    "POST /api/expense-preapprovals": ("404", _REREAD),
    "POST /api/expense-reports": ("404", _REREAD),
    "POST /api/vendors": (
        "409",
        "_stage_ap_bank_change refuses a second pending change; a new vendor has none.",
    ),
}

#: ``"METHOD /path": "statuses still undeclared"``, sorted. Remove a line (or a
#: status from it) when the route declares what it raises. Never add one for a new raise.
BASELINE: dict[str, str] = {
    "DELETE /api/admin/roles/{role_id}": "404 409",
    "DELETE /api/admin/users/{user_id}": "404 409",
    "DELETE /api/catalogs/items/{item_id}": "404",
    "DELETE /api/catalogs/{catalog_id}": "404",
    "DELETE /api/invoices/{invoice_id}": "404 409",
    "DELETE /api/invoices/{invoice_id}/file": "404 409",
    "DELETE /api/partner/children/{child_id}": "404",
    "DELETE /api/partner/invitations/{invitation_id}": "404 409",
    "GET /api/catalogs/punchout/sessions/{session_id}": "404",
    "GET /api/catalogs/{catalog_id}": "404",
    "GET /api/catalogs/{catalog_id}/items": "404",
    "GET /api/catalogs/{catalog_id}/punchout/sessions": "404",
    "GET /api/invoices/assignable-reviewers": "404",
    "GET /api/invoices/vendor-suggestions": "404",
    "GET /api/invoices/{invoice_id}": "404",
    "GET /api/invoices/{invoice_id}/audit-log": "404",
    "GET /api/invoices/{invoice_id}/chat": "404",
    "GET /api/invoices/{invoice_id}/einvoice": "400 404",
    "GET /api/invoices/{invoice_id}/erp-bill-confirmation": "409 ?",
    "GET /api/invoices/{invoice_id}/erp-orphan-bill": "409 ?",
    "GET /api/invoices/{invoice_id}/export": "404",
    "GET /api/invoices/{invoice_id}/peppol-transmissions": "404",
    "GET /api/invoices/{invoice_id}/review-actions": "404",
    "GET /api/invoices/{invoice_id}/summary": "404",
    "GET /api/invoices/{invoice_id}/workflow": "404",
    "GET /api/partner/children/{child_id}/branding": "404",
    "GET /api/partner/children/{child_id}/detach-preview": "404",
    "GET /api/workflows/{workflow_id}/export": "404",
    "GET /api/workflows/{workflow_id}/versions": "404",
    "PATCH /api/admin/roles/{role_id}": "404",
    "PATCH /api/admin/users/{user_id}": "404 409",
    "PATCH /api/catalogs/items/{item_id}": "400 404",
    "PATCH /api/catalogs/{catalog_id}": "400 404",
    "PATCH /api/workflows/{workflow_id}": "404 409",
    "POST /api/admin/roles": "400 409",
    "POST /api/admin/users": "404 409",
    "POST /api/admin/users/bulk-delete": "404 409",
    "POST /api/admin/users/{user_id}/confirm-independent": "404 409",
    "POST /api/admin/users/{user_id}/delete-override": "404 409",
    "POST /api/admin/users/{user_id}/reset-password": "400 404 409",
    "POST /api/admin/users/{user_id}/revoke-sessions": "404 409",
    "POST /api/catalogs": "400 404",
    "POST /api/catalogs/punchout/sessions/{session_id}/convert": "404",
    "POST /api/catalogs/{catalog_id}/items": "400 404",
    "POST /api/invoices/bulk-recode-gl": "400",
    "POST /api/invoices/bulk/export": "404",
    "POST /api/invoices/import-csv": "400",
    "POST /api/invoices/upload": "400",
    "POST /api/invoices/{invoice_id}/approve": "409",
    "POST /api/invoices/{invoice_id}/assign": "404 409",
    "POST /api/invoices/{invoice_id}/chat": "400 404",
    "POST /api/invoices/{invoice_id}/chat/attachments": "400 404",
    "POST /api/invoices/{invoice_id}/chat/reopen": "404",
    "POST /api/invoices/{invoice_id}/chat/resolve": "404",
    "POST /api/invoices/{invoice_id}/confirm-erp-bill": "409 ?",
    "POST /api/invoices/{invoice_id}/extract": "400 409",
    "POST /api/invoices/{invoice_id}/file": "400 409",
    "POST /api/invoices/{invoice_id}/peppol-send": "400 404",
    "POST /api/invoices/{invoice_id}/recall-approval": "409",
    "POST /api/invoices/{invoice_id}/reset-extraction": "409",
    "POST /api/invoices/{invoice_id}/resubmit": "409",
    "POST /api/invoices/{invoice_id}/route-intercompany": "400 404 409",
    "POST /api/invoices/{invoice_id}/summary/regenerate": "404",
    "POST /api/invoices/{invoice_id}/unlink-contract": "400",
    "POST /api/invoices/{invoice_id}/void-erp": "?",
    "POST /api/invoices/{invoice_id}/void-erp-orphan-bill": "?",
    "POST /api/partner/children": "400 409",
    "POST /api/partner/children/provision": "409",
    "POST /api/partner/children/{child_id}/members": "404 409",
    "POST /api/partner/children/{child_id}/owner": "404 409",
    "POST /api/partner/children/{child_id}/owner-invitation/resend": "404 409",
    "POST /api/partner/invitations/{invitation_id}/resend": "404",
    "POST /api/workflows/{workflow_id}/versions": "404",
    "PUT /api/invoices/{invoice_id}/file": "400 404 409",
    "PUT /api/partner/children/{child_id}/branding": "404",
}


def _fmt(statuses) -> str:
    return " ".join(sorted(map(str, statuses)))


def _parse(value: str) -> frozenset[str]:
    return frozenset(value.split())


class _Route(NamedTuple):
    raised: frozenset[str]  # checked statuses, and ``?``
    unresolved: frozenset[str]  # what the scanner could not resolve
    declared: frozenset[str]


@cache
def _routes() -> dict[str, _Route]:
    """Every published operation, read once."""
    paths = app.openapi().get("paths") or {}
    routes: dict[str, _Route] = {}
    for ctx in iter_route_contexts(app.routes):
        for method in sorted(ctx.methods or ()):
            operation = (paths.get(ctx.path) or {}).get(method.lower())
            if not isinstance(operation, dict):
                continue
            key = f"{method} {ctx.path}"
            found = route_statuses(ctx.endpoint, ctx.dependant)
            raised = {str(s) for s in found if s in CHECKED_STATUSES}
            unresolved = frozenset(s for s in found if isinstance(s, str))
            by_hand = READ_BY_HAND.get(key, {})
            for what in unresolved:
                raised |= _parse(by_hand[what]) if what in by_hand else {UNREAD}
            declared = frozenset(operation.get("responses") or {})
            routes[key] = _Route(frozenset(raised), unresolved, declared)
    return routes


def undeclared() -> tuple[dict[str, frozenset[str]], list[str]]:
    """Every published operation's raised-but-undeclared statuses, and the
    operations examined."""
    gaps: dict[str, frozenset[str]] = {}
    for key, route in _routes().items():
        never, _why = NEVER_SENT.get(key, ("", ""))
        if missing := route.raised - route.declared - _parse(never):
            gaps[key] = missing
    return gaps, list(_routes())


# -- what the scanner reads --------------------------------------------------

_GONE = 404
_GONE_EXC = HTTPException(404, "gone")
_CODES = {"a": (409, "x"), "b": (400, "y")}


def _load_or_404(found):
    if not found:
        raise HTTPException(_GONE, "missing")


def _through(found):
    _load_or_404(found)


def _refuse(code, detail="x"):
    raise HTTPException(status_code=code, detail=detail)


def _built(code=409):
    return HTTPException(code, "built")


def _gate(row):
    return ActionRefusal("c", "m", 409) if row else None


def _raises_what_it_is_given(refusal):
    if refusal is not None:
        raise refusal.http()


class _Checker:
    def check(self):
        raise HTTPException(400)


def test_scanner_reads_a_literal_and_a_named_status():
    def handler():
        if handler:
            raise HTTPException(404, "missing")
        if handler:
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="x")
        raise HTTPException(status.HTTP_403_FORBIDDEN)

    assert statuses_of(handler) == {403, 404, 409}


def test_scanner_follows_same_module_helpers():
    def nested(found):
        def inner():
            _refuse(409)

        _through(found)
        inner()

    def passed_along(run):
        return run(lambda: _load_or_404(None))

    def by_class():
        _Checker().check()

    assert statuses_of(nested) == {404, 409}
    assert statuses_of(passed_along) == {404}
    assert statuses_of(by_class) == {400}


def test_scanner_follows_what_built_the_exception():
    def built():
        raise _built()

    def gated(row):
        refusal = _gate(row)
        if refusal is not None:
            raise refusal.http()

    def handed_over(row):
        _raises_what_it_is_given(_gate(row))

    def kept():
        refusal = None
        try:
            _load_or_404(None)
        except HTTPException as exc:
            refusal = exc
        if refusal is not None:
            raise refusal

    def constant():
        raise _GONE_EXC

    assert statuses_of(built) == {409}
    assert statuses_of(gated) == {409}
    assert statuses_of(handed_over) == {409}
    assert statuses_of(kept) == {404}
    assert statuses_of(constant) == {404}


def test_scanner_resolves_a_status_held_in_a_name():
    def conditional(x):
        code = 404 if x else 409
        raise HTTPException(code)

    def reassigned(x):
        code = status.HTTP_400_BAD_REQUEST
        if x:
            code = _GONE
        raise HTTPException(status_code=code)

    def from_a_table(x):
        code, detail = _CODES.get(x, _CODES["a"])
        raise HTTPException(code, detail)

    def from_the_caller(x):
        _refuse(409 if x else 400)

    assert statuses_of(conditional) == {404, 409}
    assert statuses_of(reassigned) == {400, 404}
    assert statuses_of(from_a_table) == {400, 409}
    assert statuses_of(from_the_caller) == {400, 409}


def test_scanner_reports_a_status_it_cannot_resolve():
    def from_an_error(run):
        try:
            run()
        except HTTPException as exc:
            raise HTTPException(exc.status_code) from None

    def computed(x):
        raise HTTPException(400 + x)

    def opaque(refusal):
        raise refusal

    for handler in (from_an_error, computed, opaque):
        (found,) = statuses_of(handler)
        assert isinstance(found, str) and handler.__name__ in found


def test_scanner_drops_a_refusal_the_caller_swallows():
    def swallowed():
        try:
            _load_or_404(None)
        except HTTPException:
            return None

    def passed_on():
        try:
            _load_or_404(None)
        except HTTPException:
            raise
        except Exception:
            raise HTTPException(502) from None

    def replaced():
        try:
            _load_or_404(None)
        except Exception:
            raise HTTPException(409) from None

    assert statuses_of(swallowed) == frozenset()
    assert statuses_of(passed_on) == {404, 502}
    assert statuses_of(replaced) == {409}


def test_scanner_reads_the_dependencies_the_module_defines():
    def endpoint(row=Depends(_load_or_404)):
        return row

    route = APIRoute("/x", endpoint, methods=["GET"])
    assert route_statuses(endpoint, route.dependant) == {404}


# -- the routes --------------------------------------------------------------


def test_the_whole_route_table_is_examined():
    _, seen = undeclared()
    assert len(seen) >= _MIN_EXPECTED_OPERATIONS


def test_the_public_api_declares_every_refusal_it_raises():
    gaps, seen = undeclared()
    assert any(key.split(" ", 1)[1].startswith("/api/v1/") for key in seen)
    public = sorted(key for key in gaps if key.split(" ", 1)[1].startswith("/api/v1/"))
    assert public == [], f"/api/v1 routes raise undeclared refusals: {public}"


def test_no_new_undeclared_refusal():
    gaps, _ = undeclared()
    new = {
        key: _fmt(missing - _parse(BASELINE.get(key, "")))
        for key, missing in gaps.items()
        if missing - _parse(BASELINE.get(key, ""))
    }
    unresolved = {
        key: sorted(_routes()[key].unresolved - set(READ_BY_HAND.get(key, {})))
        for key in new
        if UNREAD in new[key]
    }
    assert new == {}, (
        "These routes raise a 400 / 404 / 409 their `responses=` does not "
        f"declare (decisions §960, §993). Declare it on the route: {new}. "
        f"A `?` is a status the scanner could not resolve: {unresolved}"
    )


def test_baseline_only_shrinks():
    gaps, _ = undeclared()
    stale = {
        key: _fmt(_parse(owed) - gaps.get(key, frozenset()))
        for key, owed in BASELINE.items()
        if _parse(owed) - gaps.get(key, frozenset())
    }
    assert stale == {}, (
        "These baseline entries are now declared (or no longer raised); remove "
        f"them from BASELINE so the gap cannot reopen: {stale}"
    )


def test_baseline_is_sorted():
    assert list(BASELINE) == sorted(BASELINE)


def test_what_was_read_by_hand_is_still_there():
    """An entry outlives its code silently otherwise, and would vouch for
    whatever later raises from the same place."""
    routes = _routes()
    stale = {
        key: sorted(set(entries) - (routes[key].unresolved if key in routes else set()))
        for key, entries in READ_BY_HAND.items()
    }
    assert {key: gone for key, gone in stale.items() if gone} == {}
    for key, (never, _why) in NEVER_SENT.items():
        assert key in routes and _parse(never) <= routes[key].raised, (
            f"{key} no longer raises {never}: drop it from NEVER_SENT"
        )


if __name__ == "__main__":  # prints the current gap in BASELINE's format
    current, _ = undeclared()
    for key in sorted(current):
        print(f'    "{key}": "{_fmt(current[key])}",')

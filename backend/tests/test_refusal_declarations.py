"""Each 400 / 404 / 409 a route's handler raises is declared on that route.

FastAPI documents a route's success response and its validation 422 on its
own; a refusal the handler raises itself (``raise HTTPException(404, ...)``)
is missing from the OpenAPI schema unless the route lists it in
``responses=``. A client generator then has no type for it and a schema
fuzzer reports a status the schema says cannot happen. §676 documented every
422; this guard covers the other three coded refusal statuses (decisions §960).

How it reads a route, with no database: it walks the route table
(``iter_route_contexts``), parses each handler's own source, and collects
every ``raise HTTPException(<status>, ...)`` whose status is a literal (``404``
or ``status.HTTP_404_NOT_FOUND``) and is 400, 404 or 409. That status must be
in the operation's ``responses`` in ``app.openapi()``, which includes what the
route's router declares for all of its routes.

What it cannot see, so a green run does not mean every refusal is declared:

* a refusal raised in a service, dependency or helper the handler calls
  (``get_tenant``, ``require_permission``, a ``services/`` function, a local
  ``_load_or_404``), since only the handler's own body is parsed;
* a status held in a variable or computed at run time;
* an exception other than ``HTTPException`` that a handler maps to a status.

Routes left out of the schema (``include_in_schema=False``) are skipped: they
have no published operation to declare a response on.

``BASELINE`` lists the routes that raised an undeclared refusal when the guard
landed, with the statuses each still owes. It only shrinks: a route that newly
raises an undeclared refusal fails, and so does a baselined entry that has since
been declared (or stopped raising) without being removed here.
"""

from __future__ import annotations

import ast
import inspect
import re
import textwrap
from functools import cache

from fastapi.routing import iter_route_contexts

from app.main import app

CHECKED_STATUSES = frozenset({400, 404, 409})

#: The flattener must see the whole app; a collapse to a handful of routes
#: would otherwise pass having checked nothing (see test_audit_append_only).
_MIN_EXPECTED_OPERATIONS = 400

_STATUS_NAME = re.compile(r"^HTTP_(\d{3})_")

#: ``"METHOD /path": "statuses still undeclared"``, sorted. Remove a line (or a
#: status from it) when the route declares what it raises. Never add one.
BASELINE: dict[str, str] = {
    "DELETE /api/admin/roles/{role_id}": "404 409",
    "DELETE /api/auth/mfa/passkey/{credential_id}": "400 404",
    "DELETE /api/auth/sessions/{jti}": "404",
    "DELETE /api/budgets/{budget_id}": "409",
    "DELETE /api/cash-flow/plans/{plan_id}": "404",
    "DELETE /api/commerce/sku-mappings/{mapping_id}": "404",
    "DELETE /api/expenses/{expense_id}": "409",
    "DELETE /api/invoices/{invoice_id}": "404 409",
    "DELETE /api/invoices/{invoice_id}/file": "404",
    "DELETE /api/organization/credentials/{block}": "404",
    "DELETE /api/partner/invitations/{invitation_id}": "409",
    "DELETE /api/vendors/{vendor_id}": "404 409",
    "DELETE /api/workflows/{workflow_id}": "404 409",
    "GET /api/adaptive/anomalies": "404",
    "GET /api/adaptive/routing-suggestion": "404",
    "GET /api/analytics/export/{report}": "404",
    "GET /api/assistant/conversations/{conversation_id}": "404",
    "GET /api/audit/export": "400 404",
    "GET /api/audit/invoice/{invoice_id}": "404",
    "GET /api/audit/invoice/{invoice_id}/verify-signatures": "404",
    "GET /api/audit/verify-signatures": "400",
    "GET /api/auth/saml/login": "400",
    "GET /api/auth/saml/metadata": "404",
    "GET /api/auth/sso/authorize": "400",
    "GET /api/cards/{card_id}/details": "404",
    "GET /api/cash-flow/plans/{plan_id}": "404",
    "GET /api/cash-flow/plans/{plan_id}/variance": "404",
    "GET /api/commerce/locations": "409",
    "GET /api/commerce/oauth/{provider}/authorize": "404 409",
    "GET /api/commerce/syncs": "404",
    "GET /api/discounts/invoices/{invoice_id}/roi": "404",
    "GET /api/enrichment/invoices/{invoice_id}/suggestions": "404",
    "GET /api/enrichment/vendors/{vendor_id}/score": "404",
    "GET /api/exceptions/{exception_id}": "404",
    "GET /api/goods-receipts/{gr_id}": "404",
    "GET /api/international-tax/rate/{country}": "400 404",
    "GET /api/international-tax/report": "400",
    "GET /api/international-tax/rules/{country}": "404",
    "GET /api/invoices/assignable-reviewers": "404",
    "GET /api/invoices/vendor-suggestions": "404",
    "GET /api/invoices/{invoice_id}": "404",
    "GET /api/invoices/{invoice_id}/audit-log": "404",
    "GET /api/invoices/{invoice_id}/einvoice": "400 404",
    "GET /api/invoices/{invoice_id}/export": "404",
    "GET /api/invoices/{invoice_id}/peppol-transmissions": "404",
    "GET /api/invoices/{invoice_id}/review-actions": "404",
    "GET /api/invoices/{invoice_id}/workflow": "404",
    "GET /api/organization/erp/oauth/{provider}/authorize": "409",
    "GET /api/payments/runs/{run_id}/remittance": "409",
    "GET /api/platform-support/ownership-disputes/{dispute_id}/documents/{document_id}": "404",
    "GET /api/portal/cards/{token}": "404",
    "GET /api/portal/company": "404",
    "GET /api/portal/company/tax-form": "404",
    "GET /api/portal/company/tax-form/file": "404",
    "GET /api/portal/invoices/{invoice_id}": "404",
    "GET /api/portal/invoices/{invoice_id}/einvoice": "404",
    "GET /api/portal/invoices/{invoice_id}/file": "404",
    "GET /api/portal/payments/{payment_id}/remittance": "404",
    "GET /api/portal/purchase-orders/{po_id}": "404",
    "GET /api/positive-pay/{file_id}/download": "404",
    "GET /api/privacy/dsar/{request_id}/bundle": "404",
    "GET /api/public/mobile/android-latest": "404",
    "GET /api/tax/vendors/{vendor_id}/1099": "400 409",
    "GET /api/vendor-statements/close-readiness": "404",
    "GET /api/vendor-statements/{recon_id}/file": "404",
    "GET /api/vendors/{vendor_id}": "404",
    "GET /api/workflows/{workflow_id}": "404",
    "GET /api/workflows/{workflow_id}/versions/diff": "404",
    "PATCH /api/admin/roles/{role_id}": "404",
    "PATCH /api/admin/users/{user_id}": "404 409",
    "PATCH /api/analytics/scheduled-reports/{schedule_id}": "409",
    "PATCH /api/auth/me": "400",
    "PATCH /api/expenses/{expense_id}": "400",
    "PATCH /api/invoices/{invoice_id}": "409",
    "PATCH /api/portal/company": "404 409",
    "PATCH /api/portal/notification-preferences": "404",
    "PATCH /api/vendors/{vendor_id}": "404",
    "POST /api/adaptive/routing-suggestion/apply": "404 409",
    "POST /api/adaptive/suggestions/{suggestion_id}/dismiss": "404",
    "POST /api/adaptive/threshold-recommendation/apply": "409",
    "POST /api/admin/roles": "400 409",
    "POST /api/admin/users/bulk-delete": "409",
    "POST /api/admin/users/{user_id}/confirm-independent": "404",
    "POST /api/admin/users/{user_id}/reset-password": "400 404 409",
    "POST /api/admin/users/{user_id}/revoke-sessions": "404 409",
    "POST /api/assistant/chat": "409",
    "POST /api/auth/account/erasure": "409",
    "POST /api/auth/change-password": "400",
    "POST /api/auth/delegation": "404 409",
    "POST /api/auth/memberships/leave": "409",
    "POST /api/auth/mfa/challenge/email": "400",
    "POST /api/auth/mfa/disable": "400",
    "POST /api/auth/mfa/enroll": "400",
    "POST /api/auth/mfa/enroll/verify": "400",
    "POST /api/auth/mfa/passkey/authenticate": "400",
    "POST /api/auth/mfa/passkey/authenticate/verify": "400",
    "POST /api/auth/mfa/passkey/register": "400",
    "POST /api/auth/mfa/passkey/register/verify": "400",
    "POST /api/auth/mfa/step-up/passkey": "400",
    "POST /api/auth/mfa/verify": "400",
    "POST /api/auth/reset-password": "400",
    "POST /api/auth/reset-password/check": "400",
    "POST /api/auth/saml/acs": "400",
    "POST /api/auth/saml/exchange": "400",
    "POST /api/auth/sso/callback": "400",
    "POST /api/bank-reconciliation/upload": "409",
    "POST /api/bank-reconciliation/{statement_id}/transactions/{transaction_id}/resolve": "404 409",
    "POST /api/billing/change-plan": "404",
    "POST /api/billing/change-plan/preview": "404",
    "POST /api/billing/scheduled-change/cancel": "404",
    "POST /api/cards/generate": "400 409",
    "POST /api/cards/rebates/{rebate_id}/confirm": "409",
    "POST /api/cards/rebates/{rebate_id}/mark-paid": "409",
    "POST /api/cards/{card_id}/cancel": "404 409",
    "POST /api/cash-flow/copilot": "409",
    "POST /api/cash-flow/plans/{plan_id}/draft-run": "409",
    "POST /api/cash-flow/plans/{plan_id}/save": "409",
    "POST /api/commerce/test": "400",
    "POST /api/corporate-card-transactions/import-csv": "400",
    "POST /api/corporate-card-transactions/{txn_id}/match": "400",
    "POST /api/discounts/bulk-negotiate": "404 409",
    "POST /api/discounts/offers": "404 409",
    "POST /api/discounts/offers/{offer_id}/accept": "409",
    "POST /api/discounts/offers/{offer_id}/decline": "409",
    "POST /api/enrichment/vendors/{vendor_id}/apply": "404",
    "POST /api/enrichment/vendors/{vendor_id}/enrich": "404",
    "POST /api/exceptions/bulk/resolve": "400",
    "POST /api/exceptions/{exception_id}/agent-resolve": "404 409",
    "POST /api/exceptions/{exception_id}/assign": "400 404 409",
    "POST /api/exceptions/{exception_id}/record-erp-payment": "404 409",
    "POST /api/exceptions/{exception_id}/resolve": "400",
    "POST /api/exceptions/{exception_id}/void-erp-bill": "404",
    "POST /api/expense-reports/{report_id}/expenses": "400",
    "POST /api/expenses": "400",
    "POST /api/expenses/bulk-gl-code": "400 404",
    "POST /api/expenses/{expense_id}/receipt": "400 409",
    "POST /api/international-tax/gst": "400 404",
    "POST /api/international-tax/vat": "400 404",
    "POST /api/international-tax/withholding": "400 404",
    "POST /api/invoices/bulk-recode-gl": "400",
    "POST /api/invoices/bulk/export": "404",
    "POST /api/invoices/import-csv": "400",
    "POST /api/invoices/upload": "400",
    "POST /api/invoices/{invoice_id}/approve": "409",
    "POST /api/invoices/{invoice_id}/assign": "404 409",
    "POST /api/invoices/{invoice_id}/chat/attachments": "400",
    "POST /api/invoices/{invoice_id}/chat/reopen": "404",
    "POST /api/invoices/{invoice_id}/chat/resolve": "404",
    "POST /api/invoices/{invoice_id}/complete": "409",
    "POST /api/invoices/{invoice_id}/confirm-erp-bill": "409",
    "POST /api/invoices/{invoice_id}/extract": "400 409",
    "POST /api/invoices/{invoice_id}/file": "400 409",
    "POST /api/invoices/{invoice_id}/link-contract": "400 404",
    "POST /api/invoices/{invoice_id}/peppol-send": "400 404",
    "POST /api/invoices/{invoice_id}/reset-extraction": "409",
    "POST /api/invoices/{invoice_id}/route-intercompany": "400 404 409",
    "POST /api/invoices/{invoice_id}/unlink-contract": "404",
    "POST /api/notifications/{notification_id}/read": "404",
    "POST /api/organization/close": "400 409",
    "POST /api/organization/erp/oauth/status-sync": "409",
    "POST /api/organization/owner/claim/back-domain": "409",
    "POST /api/organization/owner/claim/cancel": "404",
    "POST /api/organization/owner/claim/cosign": "404",
    "POST /api/organization/owner/recover": "409",
    "POST /api/organization/owner/transfer": "404 409",
    "POST /api/organization/partner-access": "409",
    "POST /api/organization/partner-link-code": "409",
    "POST /api/organization/suspended-config/{item_id}/confirm": "404",
    "POST /api/organization/suspended-config/{item_id}/discard": "404",
    "POST /api/organization/test-erp": "400",
    "POST /api/organization/test-extraction": "400",
    "POST /api/organization/test-payments": "400",
    "POST /api/partner/children": "400 409",
    "POST /api/partner/children/provision": "409",
    "POST /api/partner/children/{child_id}/members": "404",
    "POST /api/partner/children/{child_id}/owner-invitation/resend": "404",
    "POST /api/partner/invitations/{invitation_id}/resend": "404",
    "POST /api/payments": "404 409",
    "POST /api/payments/corridor-quotes": "404 409",
    "POST /api/payments/record-outside": "404",
    "POST /api/payments/runs/{run_id}/resume": "409",
    "POST /api/payments/{payment_id}/compliance/release": "409",
    "POST /api/payments/{payment_id}/settlement/accept": "409",
    "POST /api/payments/{payment_id}/void": "409",
    "POST /api/payments/{payment_id}/void/retry-card-cancel": "409",
    "POST /api/portal/auth/change-password": "400",
    "POST /api/portal/auth/mfa/challenge": "400",
    "POST /api/portal/auth/mfa/challenge/email": "400",
    "POST /api/portal/auth/mfa/disable": "400",
    "POST /api/portal/auth/mfa/enroll": "400",
    "POST /api/portal/auth/mfa/verify": "400",
    "POST /api/portal/auth/reset-password": "400",
    "POST /api/portal/auth/reset-password/check": "400",
    "POST /api/portal/company/bank-change": "400 404",
    "POST /api/portal/company/tax-form": "400 404",
    "POST /api/portal/company/tax-id-change": "404",
    "POST /api/portal/discount-offers/{offer_id}/accept": "409",
    "POST /api/portal/discount-offers/{offer_id}/decline": "409",
    "POST /api/portal/invoices": "400 404",
    "POST /api/portal/invoices/{invoice_id}/chat/attachments": "400",
    "POST /api/portal/invoices/{invoice_id}/resubmit": "400 404 409",
    "POST /api/portal/purchase-orders/{po_id}/flip": "404",
    "POST /api/positive-pay/payment-runs/{run_id}/check-issue": "404",
    "POST /api/privacy/dsar": "404",
    "POST /api/privacy/erasure": "404",
    "POST /api/privacy/requests/{request_id}/extension": "409",
    "POST /api/privacy/requests/{request_id}/override": "409",
    "POST /api/purchase-orders/sync-erp": "400",
    "POST /api/signup/start": "400",
    "POST /api/tax/1099/file": "400 409",
    "POST /api/tax/1099/filings/{filing_id}/check-status": "409",
    "POST /api/tax/vendors/{vendor_id}/tin-verify": "400",
    "POST /api/tax/vendors/{vendor_id}/w9": "400",
    "POST /api/vendor-statements/upload": "404",
    "POST /api/vendor-statements/{recon_id}/lines/{line_id}/resolve": "404",
    "POST /api/vendors/bulk/export": "404",
    "POST /api/vendors/change-requests/{request_id}/reject": "409",
    "POST /api/vendors/import-csv": "400",
    "POST /api/vendors/sync-erp": "400",
    "POST /api/vendors/{vendor_id}/bank-change": "404",
    "POST /api/vendors/{vendor_id}/cancel-cards": "409",
    "POST /api/vendors/{vendor_id}/portal-users": "409",
    "POST /api/vendors/{vendor_id}/portal-users/{vendor_user_id}/reactivate": "409",
    "POST /api/vendors/{vendor_id}/portal-users/{vendor_user_id}/reset-password": "404 409",
    "POST /api/vendors/{vendor_id}/reject": "404",
    "POST /api/vendors/{vendor_id}/screen": "404",
    "POST /api/vendors/{vendor_id}/verify": "404",
    "POST /api/workflows/from-template": "404",
    "POST /api/workflows/{workflow_id}/restore/{version_id}": "404",
    "POST /api/workflows/{workflow_id}/simulate": "404",
    "POST /api/workspace-lookup": "400",
    "PUT /api/commerce/locations": "409",
    "PUT /api/commerce/sku-mappings": "409",
    "PUT /api/invoices/{invoice_id}/file": "400 404",
    "PUT /api/invoices/{invoice_id}/line-items": "409",
    "PUT /api/organization/branding/custom-domains": "409",
    "PUT /api/organization/credentials/{block}": "404",
}


def _status_of(node: ast.expr) -> int | None:
    if isinstance(node, ast.Constant) and isinstance(node.value, int):
        return node.value
    name = None
    if isinstance(node, ast.Attribute):
        name = node.attr
    elif isinstance(node, ast.Name):
        name = node.id
    if name:
        match = _STATUS_NAME.match(name)
        if match:
            return int(match.group(1))
    return None


def _is_http_exception(func: ast.expr) -> bool:
    if isinstance(func, ast.Name):
        return func.id == "HTTPException"
    if isinstance(func, ast.Attribute):
        return func.attr == "HTTPException"
    return False


@cache
def raised_statuses(endpoint: object) -> frozenset[int]:
    """The checked statuses ``endpoint``'s own body raises as ``HTTPException``."""
    target = inspect.unwrap(endpoint)  # type: ignore[arg-type]
    try:
        source = textwrap.dedent(inspect.getsource(target))
    except (OSError, TypeError):
        return frozenset()
    found: set[int] = set()
    for node in ast.walk(ast.parse(source)):
        if not isinstance(node, ast.Raise) or not isinstance(node.exc, ast.Call):
            continue
        call = node.exc
        if not _is_http_exception(call.func):
            continue
        arg = call.args[0] if call.args else None
        for keyword in call.keywords:
            if keyword.arg == "status_code":
                arg = keyword.value
        code = _status_of(arg) if arg is not None else None
        if code in CHECKED_STATUSES:
            found.add(code)
    return frozenset(found)


def undeclared() -> tuple[dict[str, frozenset[int]], list[str]]:
    """Every published operation's raised-but-undeclared statuses, and the
    operations examined."""
    paths = app.openapi().get("paths") or {}
    gaps: dict[str, frozenset[int]] = {}
    seen: list[str] = []
    for ctx in iter_route_contexts(app.routes):
        item = paths.get(ctx.path)
        if item is None:
            continue
        for method in sorted(ctx.methods or ()):
            operation = item.get(method.lower())
            if not isinstance(operation, dict):
                continue
            seen.append(f"{method} {ctx.path}")
            declared = {int(k) for k in (operation.get("responses") or {}) if str(k).isdigit()}
            missing = raised_statuses(ctx.endpoint) - declared
            if missing:
                gaps[f"{method} {ctx.path}"] = frozenset(missing)
    return gaps, seen


def _fmt(statuses: frozenset[int]) -> str:
    return " ".join(str(s) for s in sorted(statuses))


def _parse(value: str) -> frozenset[int]:
    return frozenset(int(s) for s in value.split())


def test_scanner_reads_a_literal_and_a_named_status():
    def handler():
        if handler:
            raise HTTPException(404, "missing")  # noqa: F821
        if handler:
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="x")  # noqa: F821
        raise HTTPException(status.HTTP_403_FORBIDDEN)  # noqa: F821

    assert raised_statuses(handler) == {404, 409}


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
    assert new == {}, (
        "These routes raise a 400 / 404 / 409 their `responses=` does not "
        f"declare (decisions §960). Declare it on the route: {new}"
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


if __name__ == "__main__":  # prints the current gap in BASELINE's format
    current, _ = undeclared()
    for key in sorted(current):
        print(f"    {key!r}: {_fmt(current[key])!r},")

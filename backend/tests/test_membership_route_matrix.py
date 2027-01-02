"""The route-inventory isolation matrix #614 requires (Phase 2, decisions §698).

One account, two workspaces: the harness's ``a`` clerk, given an ADMIN
membership in ``b``. Every employee route the live app mounts — derived from
the route table by the same dependency walk ``test_tenant_auth_sweep.py`` uses,
so a new route is covered the day it is added — is called with that account's
tokens on the production dependency chain, and must refuse:

1. **A's token with B's slug** (and B's token with A's slug): 403
   ``token_tenant_mismatch``, or 401 — never anything a route answers after
   auth let it through. The account holds a live membership in BOTH
   workspaces, so this is the case the plain cross-tenant sweep cannot reach:
   the only thing standing between the clerk's session and the admin
   workspace is that a session acts through the ONE membership its token
   names.
2. **The clerk-in-A token, on A**, on every route whose gates the ``ap_clerk``
   role cannot pass: 403, even though the same account is admin in B. "Cannot
   pass" is read out of the route's own ``require_roles`` /
   ``require_permission`` / ``require_role_or_permission`` closures (the code-
   object identification ``tests/permission_gates.py`` documents), not a hand
   list.
3. **A token for an ENDED membership in A, on A**: 401 on every route.

Case 1 is about the routes that RESOLVE a tenant (``get_tenant`` is in their
dependency chain). The other employee routes (``GET /api/auth/me``, the
session and MFA routes, the admin roster, a handful of catalogues) never read
the tenant selector at all: they act through the one membership the token
names, so the same request with the other workspace's slug gets the answer the
token's own workspace would get, and nothing of the workspace it named. Case
1b pins that, so "A's token with B's slug answered 200" is a known shape with
a proven content, not a surprise.

Excluded, because they do not authenticate an employee session at all (they
are the routes on which ``get_authenticated_user`` is not reachable): public-
by-design routes, the supplier portal (``get_current_vendor_user``), SCIM's
bearer token, the ``/api/v1`` API-key surface, and the inbound webhooks.
``test_tenant_auth_sweep.py`` owns those surfaces' own isolation.

Requests are minimal: every path parameter a fresh UUID, an empty JSON body.
The assertion is only ever about the refusal, so a route answering 404 / 422
here is a FAILURE for cases 1 and 3 — it means auth let the request reach the
handler or its body validation.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass

import pytest
from fastapi.routing import APIRoute
from sqlalchemy import delete, select, update

from app.api.deps import (
    ALL_ROLES,
    ROLE_AP_CLERK,
    create_access_token,
    get_authenticated_user,
    require_role_or_permission,
)
from app.api.permissions import ROLE_DEFAULT_PERMISSIONS
from app.models.membership import Membership
from app.models.user import Role, UserRole
from app.tenant import get_tenant, get_tenant_db, get_tenant_slug
from tests._two_workspace import marker_value
from tests.permission_gates import iter_dependants, permission_gate_sets, role_gate_sets
from tests.test_tenant_auth_sweep import (
    _calls,
    _concrete,
    _iter_api_routes,
    _Outcomes,
    _production_chain_client,
)

RBAC_DETAIL = "Your role does not permit this action."

#: Every `require_role_or_permission(...)` closure shares this code object.
_ROLE_OR_PERMISSION_CODE = require_role_or_permission(
    roles=(ROLE_AP_CLERK,), permissions=("user.manage",)
).__code__

CLERK_ROLES = frozenset({ROLE_AP_CLERK})
CLERK_PERMISSIONS = ROLE_DEFAULT_PERMISSIONS[ROLE_AP_CLERK]


# ---------------------------------------------------------------------------
# Route inventory
# ---------------------------------------------------------------------------


def _employee_routes() -> list[tuple[str, str, APIRoute]]:
    """Every (method, path, route) that authenticates an employee session."""
    return [
        (method, path, route)
        for method, path, route in _iter_api_routes()
        if get_authenticated_user in _calls(route)
    ]


def _employee_tenant_routes() -> list[tuple[str, str, APIRoute]]:
    return [r for r in _employee_routes() if get_tenant in _calls(r[2])]


def _slug_blind_routes() -> list[tuple[str, str, APIRoute]]:
    """Employee routes with no ``get_tenant`` in their chain: the session's
    own membership is the only workspace they can act in."""
    return [r for r in _employee_routes() if get_tenant not in _calls(r[2])]


def _role_or_permission_gates(route: APIRoute) -> list[tuple[frozenset, frozenset]]:
    """(roles, permissions) each `require_role_or_permission` gate admits."""
    gates = []
    for dep in iter_dependants(route.dependant):
        call = getattr(dep, "call", None)
        if getattr(call, "__code__", None) is not _ROLE_OR_PERMISSION_CODE:
            continue
        sets = [
            c.cell_contents
            for c in call.__closure__ or ()
            if isinstance(c.cell_contents, frozenset)
        ]
        roles = next(s for s in sets if s and s <= frozenset(ALL_ROLES))
        perms = next(s for s in sets if s is not roles)
        gates.append((roles, perms))
    return gates


def _clerk_is_refused(route: APIRoute) -> bool:
    """Whether some gate on `route` refuses a holder of exactly the `ap_clerk`
    system role. Gates are any-of, and every gate on the route must pass."""
    if any(not (roles & CLERK_ROLES) for roles in role_gate_sets(route)):
        return True
    if any(not (perms & CLERK_PERMISSIONS) for perms in permission_gate_sets(route)):
        return True
    return any(
        not (roles & CLERK_ROLES or perms & CLERK_PERMISSIONS)
        for roles, perms in _role_or_permission_gates(route)
    )


def _clerk_refused_routes() -> list[tuple[str, str, APIRoute]]:
    return [r for r in _employee_routes() if _clerk_is_refused(r[2])]


def test_the_matrix_sees_the_surface():
    """A refactor that renamed the dependencies the selection keys on would
    leave the sweeps below sweeping nothing, green."""
    employee = {(m, p) for m, p, _ in _employee_routes()}
    tenant = {(m, p) for m, p, _ in _employee_tenant_routes()}
    clerk_refused = {(m, p) for m, p, _ in _clerk_refused_routes()}
    assert len(tenant) > 200
    assert len(employee) > len(tenant)
    assert len(clerk_refused) > 50
    # Known members of each set, one per gate kind.
    assert ("GET", "/api/admin/users") in clerk_refused  # permission gate
    assert ("GET", "/api/invoices") in tenant
    assert ("GET", "/api/invoices") not in clerk_refused
    assert not any(p.startswith(("/api/v1/", "/api/portal", "/api/scim")) for _, p in employee)


def test_role_or_permission_gates_are_read():
    """The `require_role_or_permission` closure holds two frozensets; the
    reader must tell roles from permissions, or case 2 silently misjudges."""
    found = [g for _, _, r in _employee_routes() for g in _role_or_permission_gates(r)]
    assert found, "no require_role_or_permission gate found — the reader has gone blind"
    for roles, perms in found:
        assert roles <= frozenset(ALL_ROLES)
        assert not perms & frozenset(ALL_ROLES)


# ---------------------------------------------------------------------------
# Fixture: one account, a clerk in `a` and an admin in `b`
# ---------------------------------------------------------------------------


@pytest.fixture
async def two_workspace_clerk(realdb):
    """The harness's `a` clerk, given an ADMIN membership in `b` as well
    (mirrors `test_membership_sessions.two_workspace_clerk`)."""
    a, b = realdb.info("a"), realdb.info("b")
    user_id = a.users["ap_clerk"]
    membership_b = uuid.uuid4()
    async with realdb.control_sessionmaker()() as s:
        admin_role = (
            await s.execute(
                select(Role).where(Role.name == "admin", Role.organization_id.is_(None))
            )
        ).scalar_one()
        s.add(Membership(id=membership_b, user_id=user_id, organization_id=b.org_id))
        await s.flush()
        s.add(UserRole(membership_id=membership_b, role_id=admin_role.id))
        membership_a = (
            await s.execute(
                select(Membership.id).where(
                    Membership.user_id == user_id, Membership.organization_id == a.org_id
                )
            )
        ).scalar_one()
        await s.commit()
    yield {
        "user_id": user_id,
        "a": a,
        "b": b,
        "token_a": create_access_token(user_id, a.org_id, membership_a),
        "token_b": create_access_token(user_id, b.org_id, membership_b),
        "membership_a": membership_a,
    }
    async with realdb.control_sessionmaker()() as s:
        await s.execute(delete(Membership).where(Membership.id == membership_b))
        await s.execute(
            update(Membership).where(Membership.id == membership_a).values(is_active=True)
        )
        await s.commit()


def _detail(resp) -> object:
    try:
        return resp.json().get("detail")
    except ValueError:
        return None


# ---------------------------------------------------------------------------
# 1. A's membership token with B's slug (both directions)
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
@pytest.mark.parametrize("direction", ["clerk_a_on_b", "admin_b_on_a"])
async def test_a_membership_token_never_opens_the_other_workspace(
    realdb, two_workspace_clerk, direction
):
    f = two_workspace_clerk
    if direction == "clerk_a_on_b":
        token, foreign = f["token_a"], f["b"].slug
    else:
        token, foreign = f["token_b"], f["a"].slug
    routes = _employee_tenant_routes()
    outcomes = _Outcomes()
    leaks, wrong_status = [], []
    async with _production_chain_client(realdb, token=token, slug=foreign, outcomes=outcomes) as c:
        for method, path, _ in routes:
            outcomes.reset()
            resp = await c.request(method, _concrete(path), json={})
            if outcomes.tenant_slug == foreign:
                leaks.append(f"{method} {path} -> {resp.status_code}")
                continue
            detail = _detail(resp)
            # The tenant guard's refusal, or the session's OWN membership's
            # role gate refusing before the tenant was ever resolved (a route
            # whose role dependency precedes `get_tenant`): neither reached
            # the foreign workspace.
            refused = (
                resp.status_code == 401
                or (
                    resp.status_code == 403
                    and isinstance(detail, dict)
                    and detail.get("code") == "token_tenant_mismatch"
                )
                or (resp.status_code == 403 and detail == RBAC_DETAIL)
            )
            if not refused:
                wrong_status.append(f"{method} {path} -> {resp.status_code} {detail!r}"[:200])
    assert not leaks, f"Routes that resolved {foreign} for the other membership:\n  " + "\n  ".join(
        leaks
    )
    assert not wrong_status, (
        f"{len(wrong_status)}/{len(routes)} routes answered something other than the "
        "tenant refusal:\n  " + "\n  ".join(wrong_status)
    )


# ---------------------------------------------------------------------------
# 1b. Routes that resolve no tenant: the other workspace's slug changes nothing
# ---------------------------------------------------------------------------


def test_a_route_either_resolves_the_tenant_or_reads_no_tenant_selector():
    """There is no third kind. A route that took the slug (or a tenant
    database) without `get_tenant` would act on a workspace the header chose
    with no check against the token; every employee route outside case 1 must
    therefore read neither."""
    blind = _slug_blind_routes()
    assert len(blind) > 20, len(blind)
    assert ("GET", "/api/auth/me") in {(m, p) for m, p, _ in blind}
    offenders = []
    for method, path, route in blind:
        calls = _calls(route)
        headers = {
            (h.alias or h.name).lower().replace("_", "-")
            for dep in iter_dependants(route.dependant)
            for h in dep.header_params
        }
        if get_tenant_slug in calls or get_tenant_db in calls or "x-tenant-slug" in headers:
            offenders.append(f"{method} {path}")
    assert not offenders, (
        "employee routes that read a tenant selector without `get_tenant`'s check of it "
        "against the token:\n  " + "\n  ".join(offenders)
    )


@pytest.mark.asyncio
@pytest.mark.parametrize("selector", ["other_slug", "no_selector", "unknown_slug"])
async def test_me_answers_for_the_tokens_own_membership_whatever_workspace_is_named(
    realdb, two_workspace_clerk, selector
):
    """The exact request a second browser tab can make: workspace A's session
    token sent with workspace B's `X-Tenant-Slug`. `GET /api/auth/me` answers
    200, and what it answers is A's membership: A's organization, the clerk
    role held in A, the clerk's permissions. The admin role the same account
    holds in B appears nowhere, and neither does B."""
    f = two_workspace_clerk
    a, b = f["a"], f["b"]
    for token, own, other, role in (
        (f["token_a"], a, b, ROLE_AP_CLERK),
        (f["token_b"], b, a, "admin"),
    ):
        outcomes = _Outcomes()
        named = other.slug if selector == "other_slug" else "no-such-workspace"
        async with _production_chain_client(
            realdb, token=token, slug=named, outcomes=outcomes
        ) as c:
            if selector == "no_selector":
                del c.headers["X-Tenant-Slug"]
            resp = await c.get("/api/auth/me")
        assert resp.status_code == 200, resp.text
        body = resp.json()
        assert outcomes.tenant_slug is None, "/me resolved a tenant from the request"
        assert outcomes.user_id == f["user_id"]
        assert body["id"] == str(f["user_id"])
        assert body["organization_id"] == str(own.org_id)
        assert body["roles"] == [role]
        assert set(body["permissions"]) == set(ROLE_DEFAULT_PERMISSIONS[role])
        assert str(other.org_id) not in resp.text
        # The harness address carries its home workspace's slug and is the
        # account's own to see anywhere; outside it, the other workspace's
        # slug appears nowhere in the answer.
        assert other.slug not in resp.text.replace(body["email"], "")


def test_no_app_code_reads_the_tenant_selector_from_the_raw_headers():
    """The check above reads what a route DECLARES (a ``Header`` parameter,
    ``get_tenant_slug``, ``get_tenant_db``). A handler that read
    ``request.headers["X-Tenant-Slug"]`` itself would declare nothing and pass
    it, while acting on whichever workspace the header named. So no module
    under ``app/`` spells the header name as a string (the only way to look
    it up raw): ``get_tenant_slug`` declares it as a parameter, and
    everything else depends on that."""
    import ast
    from pathlib import Path

    app_root = Path(__file__).resolve().parent.parent / "app"
    offenders = []
    for src in sorted(app_root.rglob("*.py")):
        for node in ast.walk(ast.parse(src.read_text(), filename=str(src))):
            if not isinstance(node, ast.Constant) or not isinstance(node.value, str):
                continue
            if node.value.strip().lower().replace("_", "-") == "x-tenant-slug":
                offenders.append(f"{src.relative_to(app_root.parent)}:{node.lineno}")
    assert not offenders, (
        "the tenant selector read as a string literal (a raw header lookup) rather than "
        "through `get_tenant_slug`:\n  " + "\n  ".join(offenders)
    )


@pytest.mark.asyncio
async def test_a_write_on_a_route_that_resolves_no_tenant_lands_in_the_tokens_own_workspace(
    realdb, two_workspace_clerk
):
    """Case 1b for writes, not only reads. The account's b (admin) session
    naming a creates a custom role in b and nowhere else; its a (clerk)
    session naming b changes its notification preferences in a, and b's
    membership keeps its own."""
    f = two_workspace_clerk
    a, b = f["a"], f["b"]
    name = f"Slug blind {uuid.uuid4().hex[:8]}"
    outcomes = _Outcomes()
    try:
        async with _production_chain_client(
            realdb, token=f["token_b"], slug=a.slug, outcomes=outcomes
        ) as c:
            created = await c.post("/api/admin/roles", json={"name": name, "permissions": []})
        assert created.status_code == 201, created.text
        assert outcomes.tenant_slug is None, "POST /api/admin/roles resolved a tenant"
        async with realdb.control_sessionmaker()() as s:
            owners = (
                (await s.execute(select(Role.organization_id).where(Role.name == name)))
                .scalars()
                .all()
            )
        assert owners == [b.org_id]
    finally:
        async with realdb.control_sessionmaker()() as s:
            await s.execute(delete(Role).where(Role.name == name))
            await s.commit()

    async def prefs_by_org() -> dict:
        async with realdb.control_sessionmaker()() as s:
            return dict(
                (
                    await s.execute(
                        select(Membership.organization_id, Membership.notification_prefs).where(
                            Membership.user_id == f["user_id"]
                        )
                    )
                ).all()
            )

    before = await prefs_by_org()
    outcomes = _Outcomes()
    try:
        async with _production_chain_client(
            realdb, token=f["token_a"], slug=b.slug, outcomes=outcomes
        ) as c:
            changed = await c.patch(
                "/api/notifications/preferences",
                json={"invoice_paid": {"email": False, "in_app": True}},
            )
        assert changed.status_code == 200, changed.text
        assert changed.json()["invoice_paid"] == {"email": False, "in_app": True}
        assert outcomes.tenant_slug is None, (
            "PATCH /api/notifications/preferences resolved a tenant"
        )
        after = await prefs_by_org()
        assert (after[a.org_id] or {}).get("invoice_paid") == {"email": False, "in_app": True}
        assert after[b.org_id] == before[b.org_id]
    finally:
        # The harness clerk is shared by later tests.
        async with realdb.control_sessionmaker()() as s:
            await s.execute(
                update(Membership)
                .where(Membership.id == f["membership_a"])
                .values(notification_prefs=before[a.org_id])
            )
            await s.commit()


@pytest.mark.asyncio
async def test_no_route_that_resolves_no_tenant_answers_with_the_named_workspace(
    realdb, marked_workspaces
):
    """Every GET outside case 1, read with the shared account's `a` session
    while naming `b`. Each answers exactly as it does when `a` is named (the
    header is not read), with `a`'s rows, and with nothing of `b`: not its
    members, its roles, its organization id or its slug. The control reads
    the same routes as `b`'s own admin, where `b`'s members and roles ARE
    shown, so the absence is not an empty render."""
    from tests._two_workspace import MARKER_B

    account, seeds, controls = marked_workspaces
    paths = [(path, route) for method, path, route in _slug_blind_routes() if method == "GET"]
    assert len(paths) > 10, len(paths)

    async def read(token: str, key: str, slug: str) -> dict[str, _Read]:
        from tests._two_workspace import searchable_text

        info = realdb.info(key)
        outcomes = _Outcomes()
        reads: dict[str, _Read] = {}
        async with _production_chain_client(realdb, token=token, slug=slug, outcomes=outcomes) as c:
            for path, route in paths:
                outcomes.reset()
                url, unresolved = _fill(path, seeds[key], controls[key], info.org_id)
                resp = await c.get(url, params=_query(path, route, seeds[key]))
                assert outcomes.tenant_slug is None, f"GET {path} resolved a tenant"
                reads[path] = _Read(
                    status=resp.status_code,
                    text=searchable_text(resp.content, resp.headers.get("content-type", "")),
                    unresolved=unresolved,
                )
        return reads

    # Control: b's own admin is shown b's members and roles by these routes.
    b_values = _marked_values(seeds["b"], controls["b"])
    shown_in_b = _sources_seen(await read(account.token_b_admin, "b", account.b.slug), b_values)
    assert {"control:member", "control:role"} <= shown_in_b, sorted(shown_in_b)

    own = await read(account.token_a, "a", account.a.slug)
    named_b = await read(account.token_a, "a", account.b.slug)

    assert {p: r.status for p, r in named_b.items()} == {p: r.status for p, r in own.items()}
    not_ok = {p: r.status for p, r in named_b.items() if not 200 <= r.status < 300}
    assert set(not_ok) <= set(_NOT_READ), f"not answered 2xx: {not_ok}"
    leaks = _foreign_hits(named_b, [MARKER_B.lower(), str(account.b.org_id), account.b.slug])
    assert not leaks, (
        f"{len(leaks)} routes answered the a session naming b with something of b's:\n  "
        + "\n  ".join(leaks)
    )
    a_values = _marked_values(seeds["a"], controls["a"])
    assert shown_in_b <= _sources_seen(named_b, a_values), (
        "shown to b's admin in b but not read from a here, so not proven"
    )


# ---------------------------------------------------------------------------
# 2. Clerk-in-A on A: refused wherever the clerk role is, admin in B or not
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_the_clerk_membership_is_refused_on_every_route_its_role_cannot_pass(
    realdb, two_workspace_clerk
):
    f = two_workspace_clerk
    routes = _clerk_refused_routes()
    wrong = []
    async with _production_chain_client(realdb, token=f["token_a"], slug=f["a"].slug) as c:
        for method, path, _ in routes:
            resp = await c.request(method, _concrete(path), json={})
            if resp.status_code != 403 or _detail(resp) != RBAC_DETAIL:
                wrong.append(f"{method} {path} -> {resp.status_code} {_detail(resp)!r}"[:200])
    assert not wrong, (
        f"{len(wrong)}/{len(routes)} clerk-refused routes did not answer the RBAC 403:\n  "
        + "\n  ".join(wrong)
    )


@pytest.mark.asyncio
async def test_positive_control_the_same_account_is_admin_in_b(realdb, two_workspace_clerk):
    """Without this, case 2 would pass for an account that is admin nowhere."""
    f = two_workspace_clerk
    async with _production_chain_client(realdb, token=f["token_b"], slug=f["b"].slug) as c:
        assert (await c.get("/api/admin/users")).status_code == 200
    async with _production_chain_client(realdb, token=f["token_a"], slug=f["a"].slug) as c:
        assert (await c.get("/api/invoices")).status_code == 200


# ---------------------------------------------------------------------------
# 3. An ended membership in A: 401 everywhere on A
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_an_ended_membership_is_refused_on_every_route(realdb, two_workspace_clerk):
    f = two_workspace_clerk
    async with realdb.control_sessionmaker()() as s:
        await s.execute(
            update(Membership).where(Membership.id == f["membership_a"]).values(is_active=False)
        )
        await s.commit()
    routes = _employee_routes()
    outcomes = _Outcomes()
    wrong = []
    async with _production_chain_client(
        realdb, token=f["token_a"], slug=f["a"].slug, outcomes=outcomes
    ) as c:
        for method, path, _ in routes:
            outcomes.reset()
            resp = await c.request(method, _concrete(path), json={})
            if outcomes.user_id is not None or outcomes.tenant_slug is not None:
                wrong.append(f"{method} {path} -> {resp.status_code} (auth resolved)")
            elif resp.status_code != 401:
                wrong.append(f"{method} {path} -> {resp.status_code} {_detail(resp)!r}"[:200])
    assert not wrong, (
        f"{len(wrong)}/{len(routes)} routes did not answer 401 to an ended membership:\n  "
        + "\n  ".join(wrong)
    )


# ---------------------------------------------------------------------------
# 4. A's token on A never returns a row that exists only in B
# ---------------------------------------------------------------------------
#
# Cases 1-3 are about the REFUSAL. This one is about what an ADMITTED request
# answers with: both workspaces hold one row in every tenant table and a set
# of control-plane rows, every free-text field carrying its workspace's
# marker (`tests/_two_workspace.py`), and every GET an employee session can
# make is read with the shared account's `a` token on `a`. No byte of any
# answer may carry `b`'s marker, `b`'s organization id or `b`'s slug.
#
# The account under test is the issue's own: an ADMIN in `a` (so nearly every
# gate admits it and the handler really runs) and an `ap_clerk` in `b` — and
# every person-id column of BOTH workspaces' rows names that one account, so
# a query keyed by user id alone, with no workspace, would find `b`'s row.

# One answer names the account's other workspaces ON PURPOSE: the workspace
# list (`GET /api/auth/memberships`) for a session the account itself
# established by password or passkey. The tokens here carry no sign-in
# method, which that route treats like a session an identity provider
# established, and answers with the current workspace alone — so it is swept
# with everything else, and the full list is the session tests' to prove.

#: (path prefix, parameter) -> the tenant table whose seeded row fills it,
#: where the parameter's own name does not say. First match wins.
_PARAM_TABLES: list[tuple[str, str, str]] = [
    ("/api/recurring/", "template_id", "recurring_invoice_templates"),
    ("/api/reports/", "report_id", "report_definitions"),
    ("/api/expense-reports/", "report_id", "expense_reports"),
    ("/api/workflows/", "workflow_id", "workflow_definitions"),
    ("/api/experiments/", "experiment_id", "workflow_experiments"),
    ("/api/payments/runs/", "run_id", "payment_runs"),
    ("/api/cards/", "card_id", "virtual_cards"),
    ("/api/credit-memos/", "memo_id", "credit_memos"),
    ("/api/discounts/", "offer_id", "discount_offers"),
    ("/api/analytics/scheduled-reports/", "schedule_id", "scheduled_reports"),
    ("/api/corporate-card-transactions/", "txn_id", "corporate_card_transactions"),
    ("/api/expense-policies/", "policy_id", "expense_policies"),
    ("/api/expense-preapprovals/", "preapproval_id", "expense_preapprovals"),
    ("/api/goods-receipts/", "gr_id", "goods_receipts"),
    ("/api/inspections/", "inspection_id", "quality_inspections"),
    ("/api/purchase-orders/", "po_id", "purchase_orders"),
    ("/api/requisitions/", "req_id", "purchase_requisitions"),
    ("/api/catalogs/punchout/sessions/", "session_id", "punchout_sessions"),
    ("/api/intake/", "intake_id", "intake_requests"),
    ("/api/vendor-statements/", "recon_id", "vendor_statement_reconciliations"),
    ("/api/bank-reconciliation/", "statement_id", "bank_statements"),
    ("/api/positive-pay/", "file_id", "positive_pay_files"),
    ("/api/privacy/dsar/", "request_id", "data_subject_requests"),
    ("/api/assistant/conversations/", "conversation_id", "assistant_conversations"),
]

#: Parameters that are not a row id: a fixed, valid value. Keyed like
#: `_PARAM_TABLES`.
_PARAM_LITERALS: list[tuple[str, str, str]] = [
    ("/api/organization/erp/oauth/", "provider", "xero"),
    ("/api/commerce/oauth/", "provider", "shopify"),
    ("/api/international-tax/", "country", "GB"),
    ("/api/analytics/export/", "report", "invoice_register"),
]

#: Query parameters a route cannot answer without, beyond the REQUIRED ones
#: (those are read off the route and filled by name, `_query`).
_EXTRA_QUERY: dict[str, dict[str, str]] = {
    "/api/audit/export": {"start": "2000-01-01", "end": "2100-01-01"},
    "/api/audit/verify-signatures": {"start": "2000-01-01"},
}

#: Routes the admin's read of its OWN workspace does not get a 2xx from, each
#: with why. Everything else must answer 2xx, so a route is either really read
#: or named here; an entry for a route that is gone, or that now answers 2xx,
#: fails `test_the_unread_list_is_current` / the sweep. A route that is not
#: read still has its (refusal) body checked for the other workspace's marker.
_NOT_READ: dict[str, str] = {
    "/api/platform-support/ownership-disputes": (
        "platform support only: the caller's workspace must be the operator-"
        "configured support workspace, which neither harness tenant is"
    ),
    "/api/platform-support/ownership-disputes/{dispute_id}/documents/{document_id}": (
        "platform support only, as above (and no dispute is seeded)"
    ),
    "/api/partner/children/{child_id}/branding": (
        "`a` has no child workspace: the harness has two tenants, and making "
        "`b` a child of `a` would make reading `b` legitimate"
    ),
    "/api/partner/children/{child_id}/detach-preview": "no child workspace, as above",
    "/api/organization/erp/oauth/pending": "409: no OAuth connection is mid-way",
    "/api/organization/erp/oauth/{provider}/authorize": (
        "the provider registry needs a configured OAuth client; none locally"
    ),
    "/api/commerce/oauth/{provider}/authorize": "no configured OAuth client, as above",
    "/api/commerce/locations": "409: no commerce platform is configured",
    "/api/payments/runs/{run_id}/remittance": "409: the seeded run has no sent payment",
    "/api/payments/runs/{run_id}/nacha": "409: the seeded run is not an exportable draft",
    "/api/invoices/{invoice_id}/erp-orphan-bill": "409: the seeded invoice has no failed push",
    "/api/invoices/{invoice_id}/erp-bill-confirmation": "409: no refused push to confirm",
    "/api/invoices/{invoice_id}/einvoice": "422: the seeded invoice is not a valid e-invoice",
    "/api/tax/vendors/{vendor_id}/1099": "400: the seeded vendor has no reportable payment",
    "/api/reports/{report_id}/export": "422: the seeded definition names no real data source",
    "/api/privacy/dsar/{request_id}/bundle": "404: the seeded request has no bundle built",
    "/api/contracts/file/{file_key:path}": "404: no object is stored under the key",
    "/api/expenses/receipt/{file_key:path}": "404: no object stored",
    "/api/invoices/file/{file_key:path}": "404: no object stored",
    "/api/invoices/chat/file/{file_key:path}": "404: no object stored",
    "/api/invoices/{invoice_id}/chat/file/{file_key:path}": "404: no object stored",
    "/api/vendor-statements/{recon_id}/file": "404: no object stored",
    "/api/positive-pay/{file_id}/download": "404: no object stored",
}


#: Marked sources no employee GET renders, each with why. Pinned exactly: one
#: that stops being rendered, or starts, fails the sweep.
_INTERNAL = "written and read by the app itself: no employee GET returns the table"
_UNSHOWN = "the marked text of the seeded row is in no employee GET answer"
_NOT_RENDERED: dict[str, str] = {
    "card_reveal_tokens": _INTERNAL,
    "card_transaction_events": _INTERNAL,
    "extraction_jobs": _INTERNAL,
    "extraction_usage": _INTERNAL,
    "invoice_embeddings": _INTERNAL,
    "pending_object_deletions": _INTERNAL,
    "processed_webhook_events": _INTERNAL,
    "vendor_extraction_priors": _INTERNAL,
    "card_rebates": _UNSHOWN,
    "gl_account_erp_links": _UNSHOWN,
    "intl_tax_records": _UNSHOWN,
    "payment_runs": _UNSHOWN,
    "payment_schedules": _UNSHOWN,
    "sanctions_adjudications": _UNSHOWN,
    "supplier_chat_threads": _UNSHOWN,
    "tax_1099_filed_forms": _UNSHOWN,
    "tax_1099_filings": _UNSHOWN,
    "workflow_instances": _UNSHOWN,
    "workflow_suggestions": _UNSHOWN,
    "commerce_sku_mappings": "needs a configured commerce platform (409 without one)",
    "vendor_user_legal_acceptances": "the supplier portal's record: no employee GET returns it",
}


def _employee_get_routes() -> list[tuple[str, APIRoute]]:
    return [(path, route) for method, path, route in _employee_routes() if method == "GET"]


def _required_query(route: APIRoute) -> list[str]:
    names: list[str] = []
    stack = [route.dependant]
    while stack:
        dep = stack.pop()
        names += [q.alias or q.name for q in dep.query_params if q.field_info.is_required()]
        stack.extend(dep.dependencies)
    return names


def _query(path: str, route: APIRoute, seeded) -> dict[str, str]:
    """The required query parameters, filled by name from the workspace's own
    seeded rows. An unknown required parameter raises: fill it here."""
    values = dict(_EXTRA_QUERY.get(path, {}))
    for name in _required_query(route):
        if name.endswith("_id") and name[:-3] + "s" in seeded.ids:
            values[name] = str(seeded.ids[name[:-3] + "s"])
        elif name in ("year",):
            values[name] = "2026"
        elif name == "amount":
            values[name] = "1"
        elif name == "from" and path.startswith("/api/workflows/"):
            values[name] = str(seeded.ids["workflow_versions"])
        elif name in ("period_start",):
            values[name] = "2000-01-01"
        elif name in ("period_end",):
            values[name] = "2100-01-01"
        else:
            raise AssertionError(f"GET {path} requires ?{name}=: teach `_query` its value")
    return values


def _cash_plan_id_length() -> int | None:
    from app.models.cash_plan import CashPlan

    return CashPlan.__table__.columns["plan_id"].type.length


_CASH_PLAN_ID_LENGTH = _cash_plan_id_length()


def _fill(path: str, seeded, control, org_id) -> tuple[str, list[str]]:
    """`path` with every parameter filled from the workspace's OWN seeded
    rows, and the parameters that could not be (filled with a fresh UUID)."""
    import re

    unresolved: list[str] = []

    def value(match) -> str:
        name = match.group(1)
        if name.endswith(":path"):
            # An object key under the workspace's own prefix. Nothing is
            # stored there: the route's own scoping is what answers.
            return f"{org_id}/{seeded.marker.lower()}-file.pdf"
        if name == "plan_id" and path.startswith("/api/cash-flow/"):
            # A saved plan is addressed by its `plan_id` string, not its key.
            return marker_value(seeded.marker, "cash_plans", "plan_id", _CASH_PLAN_ID_LENGTH)
        if name == "key_id":
            return str(control.api_key_id)
        for prefix, param, literal in _PARAM_LITERALS:
            if name == param and path.startswith(prefix):
                return literal
        for prefix, param, table in _PARAM_TABLES:
            if name == param and path.startswith(prefix):
                return str(seeded.ids[table])
        table = name[:-3] + "s" if name.endswith("_id") else None
        if table in seeded.ids:
            return str(seeded.ids[table])
        unresolved.append(name)
        return str(uuid.uuid4())

    return re.sub(r"\{([^}]+)\}", value, path), unresolved


@pytest.fixture
async def marked_workspaces(realdb):
    """The two-workspace account, both workspaces seeded and marked, and `a`
    made a partner so the partner console's reads really run."""
    from app.models.organization import Organization
    from tests._two_workspace import marked_workspaces as marked

    async def set_partner(value: bool, org_id) -> None:
        async with realdb.control_sessionmaker()() as s:
            await s.execute(
                update(Organization).where(Organization.id == org_id).values(is_partner=value)
            )
            await s.commit()

    async with marked(realdb) as (account, seeds, controls):
        await set_partner(True, account.a.org_id)
        try:
            yield account, seeds, controls
        finally:
            await set_partner(False, account.a.org_id)


@dataclass
class _Read:
    status: int
    text: str
    unresolved: list[str]


async def _read_every_get(realdb, *, token: str, key: str, seeds, controls) -> dict[str, _Read]:
    """Every employee GET, as `token` on workspace `key`, on the production
    dependency chain, with parameters from that workspace's own rows."""
    from tests._two_workspace import searchable_text

    info = realdb.info(key)
    reads: dict[str, _Read] = {}
    async with _production_chain_client(realdb, token=token, slug=info.slug) as c:
        for path, route in _employee_get_routes():
            url, unresolved = _fill(path, seeds[key], controls[key], info.org_id)
            resp = await c.get(url, params=_query(path, route, seeds[key]))
            reads[path] = _Read(
                status=resp.status_code,
                text=searchable_text(resp.content, resp.headers.get("content-type", "")),
                unresolved=unresolved,
            )
    return reads


def _marked_values(seeded, control) -> dict[str, list[str]]:
    """source -> the marked values seeded for it (lower-cased), long enough
    to name their source: every tenant table, plus the control-plane rows."""
    from app.models import Base
    from tests._two_workspace import marker_value

    low = seeded.marker.lower()
    values: dict[str, list[str]] = {}
    for table, columns in seeded.marked.items():
        cols = Base.metadata.tables[table].columns
        found = [
            marker_value(seeded.marker, table, c, getattr(cols[c].type, "length", None)).lower()
            for c in columns
        ]
        # A value cut to under the table's name cannot say which table.
        values[table] = [v for v in found if len(v) > len(low) + 1 + len(table)]
    values["control:member"] = [f"{low} only member", control.member_email]
    values["control:role"] = [f"{low}-custom-role"]
    values["control:api_key"] = [f"{low} api key"]
    values["control:webhook"] = [f"{low} webhook", f"{low}.example.test"]
    values["control:invitation"] = [f"{low} invited person", f"{low}-invited@"]
    values["control:branding"] = [f"{low} ledger"]
    return values


def _sources_seen(reads: dict[str, _Read], values: dict[str, list[str]]) -> set[str]:
    return {
        source
        for source, wanted in values.items()
        if any(v in read.text for read in reads.values() for v in wanted)
    }


def _foreign_hits(reads: dict[str, _Read], needles: list[str]) -> list[str]:
    from tests._two_workspace import markers_in

    hits = []
    for path, read in reads.items():
        found = [n for n in needles if n in read.text]
        if found:
            shown = markers_in(read.text, found[0])[:3] or found
            hits.append(f"GET {path} -> {read.status} carries {shown}")
    return hits


def test_the_unread_list_is_current():
    """`_NOT_READ` may only name routes that exist."""
    paths = {path for path, _ in _employee_get_routes()}
    assert len(paths) > 200
    gone = sorted(set(_NOT_READ) - paths)
    assert not gone, f"_NOT_READ names routes that no longer exist: {gone}"
    for prefix, param, _ in [*_PARAM_TABLES, *_PARAM_LITERALS]:
        assert any(p.startswith(prefix) and f"{{{param}}}" in p for p in paths), (
            f"no GET route under {prefix} takes {{{param}}} any more: drop the entry"
        )


@pytest.mark.asyncio
async def test_a_token_for_a_on_a_never_returns_a_row_that_exists_only_in_b(
    realdb, marked_workspaces
):
    from tests._two_workspace import MARKER_B

    account, seeds, controls = marked_workspaces

    # The control first: `b`'s rows ARE there to be found, by the people who
    # may read `b` — its own admin, and the shared account's clerk session
    # there (the rows addressed to a person name the shared account).
    b_values = _marked_values(seeds["b"], controls["b"])
    b_reads = [
        await _read_every_get(realdb, token=t, key="b", seeds=seeds, controls=controls)
        for t in (account.token_b_admin, account.token_b)
    ]
    assert not seeds["a"].unseeded and not seeds["b"].unseeded, (
        "tenant tables the seeder could not write a row to (teach "
        f"`_two_workspace.COLUMN_OVERRIDES`): {seeds['a'].unseeded} {seeds['b'].unseeded}"
    )
    seen_by_b_admin = _sources_seen(b_reads[0], b_values)
    seen_in_b = seen_by_b_admin | _sources_seen(b_reads[1], b_values)
    never = set(b_values) - seen_in_b
    assert never == set(_NOT_RENDERED), (
        "marked sources no GET renders, against the pinned list. Newly unrendered (the "
        f"seeding or the reader has gone blind, or name it): {sorted(never - set(_NOT_RENDERED))}; "
        f"now rendered (drop it): {sorted(set(_NOT_RENDERED) - never)}"
    )
    must_see = {
        "vendors",
        "invoices",
        "purchase_orders",
        "contracts",
        "exceptions",
        "notifications",
        "audit_log",
        "control:member",
        "control:role",
        "control:api_key",
        "control:webhook",
        "control:invitation",
        "control:branding",
    }
    assert must_see <= seen_in_b, f"not readable in b itself: {sorted(must_see - seen_in_b)}"

    # The account's `a` session, on `a`.
    reads = await _read_every_get(
        realdb, token=account.token_a, key="a", seeds=seeds, controls=controls
    )
    needles = [MARKER_B.lower(), str(account.b.org_id), account.b.slug]
    leaks = _foreign_hits(reads, needles)
    assert not leaks, (
        f"{len(leaks)} routes answered the a session with something of b's:\n  "
        + "\n  ".join(leaks)
    )

    # ... and it was a real read: the handlers ran, over rows.
    a_values = _marked_values(seeds["a"], controls["a"])
    seen_in_a = _sources_seen(reads, a_values)
    assert must_see <= seen_in_a, f"a's own rows not read: {sorted(must_see - seen_in_a)}"
    # Parity: whatever b's own readers were shown of b, the a session's read
    # reached the same kind of row in a. So every source that could have
    # leaked was actually read on the side the leak would show on.
    assert seen_in_b <= seen_in_a, (
        f"read in b but not in a, so not proven for a: {sorted(seen_in_b - seen_in_a)}"
    )
    unread = {path for path, read in reads.items() if not 200 <= read.status < 300}
    surprise = {p: reads[p].status for p in sorted(unread - set(_NOT_READ))}
    assert not surprise, (
        f"GET routes the admin's own read did not get a 2xx from: {surprise}. Give the route "
        "what it needs (`_PARAM_TABLES`, `_query`), or name it in `_NOT_READ` with why."
    )
    stale = sorted(set(_NOT_READ) & {p for p in reads if p not in unread})
    assert not stale, f"_NOT_READ names routes that now answer 2xx: {stale}"
    unresolved = {p: r.unresolved for p, r in reads.items() if r.unresolved}
    assert set(unresolved) <= set(_NOT_READ), (
        f"path parameters with no seeded row to name: {unresolved}"
    )


@pytest.mark.asyncio
async def test_the_clerk_session_in_b_never_returns_a_row_that_exists_only_in_a(
    realdb, marked_workspaces
):
    """The other direction, through the weaker membership: what the clerk's
    role admits in `b` carries nothing of `a`, where the account is admin."""
    from tests._two_workspace import MARKER_A

    account, seeds, controls = marked_workspaces
    reads = await _read_every_get(
        realdb, token=account.token_b, key="b", seeds=seeds, controls=controls
    )
    # Not `a`'s slug: the harness account's own address is `admin@<a's slug>`,
    # and its own address is the account's to see in any of its workspaces.
    assert account.a.slug in account.email
    leaks = _foreign_hits(reads, [MARKER_A.lower(), str(account.a.org_id)])
    assert not leaks, (
        f"{len(leaks)} routes answered the b session with something of a's:\n  "
        + "\n  ".join(leaks)
    )
    assert sum(200 <= r.status < 300 for r in reads.values()) > 80
    # It read b's own rows, the ones addressed to the account included.
    seen = _sources_seen(reads, _marked_values(seeds["b"], controls["b"]))
    assert {"invoices", "vendors", "purchase_orders", "notifications"} <= seen, sorted(seen)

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
from app.tenant import get_tenant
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

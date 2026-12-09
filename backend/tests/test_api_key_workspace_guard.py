"""API keys belong to a workspace, never to an account (#614 Phase 5).

``docs/decisions.md`` §NEW-F-1. An ``X-API-Key`` request is the WORKSPACE
acting, not a person: the key row names one organization, and that
organization alone picks the tenant database. Nothing about the person who
minted the key is consulted — not their account, not their membership, not
their roles — so:

* a key minted by someone who belongs to two workspaces acts in the one it
  was minted in, whatever slug or session is sent with it;
* a key outlives its minter's membership (the integration it serves is the
  workspace's; revoking it is an admin act, and the one automatic revocation,
  a departing partner staffer's keys, is §703's and happens at removal, not
  at authentication).

Two halves: the behaviour on the production key path, and a source guard that
the key-auth dependencies never reach for a user, a membership or a
header-chosen tenant.
"""

from __future__ import annotations

import ast
from pathlib import Path

import pytest
from sqlalchemy import delete, update

from app.main import app
from tests._two_workspace import two_workspace_account
from tests.test_tenant_auth_sweep import _calls, _iter_api_routes

BACKEND = Path(__file__).resolve().parents[1]
DEPS = BACKEND / "app" / "api" / "deps.py"

#: The dependencies that authenticate and scope an API-key request, each with
#: what it is for. A new one must be listed (and so read by the guard below).
KEY_AUTH_DEPENDENCIES: dict[str, str] = {
    "get_api_key_principal": "resolves the key row, then ITS organization",
    "get_api_key_db": "opens the tenant database the principal's organization names",
    "require_api_scope": "checks the key's own scopes",
    "require_api_entitlement": "checks the plan of the key's organization",
    "_record_api_key_usage": "meters the request against the key and its organization",
}

#: Names none of them may reference: every way the employee path turns a
#: person, a membership or a request header into a workspace.
PERSON_OR_HEADER_RESOLVERS: dict[str, str] = {
    "User": "the account model",
    "Membership": "the membership model",
    "UserRole": "role grants",
    "get_current_user": "the employee session",
    "get_authenticated_user": "the employee session, under the legal gate",
    "resolve_session_membership": "the session's membership",
    "bind_membership": "binds a membership to an account",
    "membership_in": "an account's membership in a workspace",
    "membership_by_id": "a membership by id",
    "active_memberships": "an account's memberships",
    "memberships": "the membership service module",
    "decode_token": "reads a JWT",
    "jwt_hs256": "reads a JWT",
    "authorization": "the Authorization header",
    "get_tenant": "the header-chosen tenant, cross-checked with a JWT",
    "get_tenant_slug": "the X-Tenant-Slug header / host",
    "get_tenant_db": "the header-chosen tenant's database",
    "get_org_id": "the employee session's workspace",
    "created_by_id": "who minted the key: recorded, never an authority",
}


# ---------------------------------------------------------------------------
# Source guard
# ---------------------------------------------------------------------------


def _functions() -> dict[str, ast.AST]:
    tree = ast.parse(DEPS.read_text(), filename=str(DEPS))
    return {n.name: n for n in tree.body if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))}


def _names(node: ast.AST) -> set[str]:
    """Every identifier the function reads: names, attributes, parameters,
    and anything it imports locally (the module path's parts included)."""
    out: set[str] = set()
    for n in ast.walk(node):
        if isinstance(n, ast.Name):
            out.add(n.id)
        elif isinstance(n, ast.Attribute):
            out.add(n.attr)
        elif isinstance(n, ast.arg):
            out.add(n.arg)
        elif isinstance(n, ast.ImportFrom):
            out.update((n.module or "").split("."))
            out.update(a.name for a in n.names)
        elif isinstance(n, ast.Import):
            for a in n.names:
                out.update(a.name.split("."))
    return out


def test_the_key_auth_dependencies_exist():
    missing = sorted(set(KEY_AUTH_DEPENDENCIES) - set(_functions()))
    assert not missing, f"key-auth dependencies no longer in app/api/deps.py: {missing}"


def test_every_api_key_function_in_deps_is_listed():
    """A new key-auth helper is read by the guard the day it is added."""
    found = {name for name in _functions() if "api_key" in name or name.startswith("require_api_")}
    assert found == set(KEY_AUTH_DEPENDENCIES), (
        f"unlisted: {sorted(found - set(KEY_AUTH_DEPENDENCIES))}; "
        f"gone: {sorted(set(KEY_AUTH_DEPENDENCIES) - found)}"
    )


def test_key_auth_never_reaches_for_a_person_a_membership_or_a_header():
    functions = _functions()
    wrong = {}
    for name in KEY_AUTH_DEPENDENCIES:
        reached = _names(functions[name]) & set(PERSON_OR_HEADER_RESOLVERS)
        if reached:
            wrong[name] = sorted(reached)
    assert not wrong, (
        f"API-key auth references a person / membership / header resolver: {wrong}. A key "
        "acts as its own workspace (`ApiKey.organization_id`), never through whoever "
        "minted it (decisions §NEW-F-1)."
    )


def test_the_guard_can_see_a_violation():
    """The name reader is not blind: the employee path, read the same way,
    reaches exactly the resolvers the key path may not."""
    reached = _names(_functions()["get_authenticated_user"]) & set(PERSON_OR_HEADER_RESOLVERS)
    assert {"User", "authorization", "resolve_session_membership"} <= reached


def test_the_principal_takes_its_workspace_from_the_key_row():
    """Positive form of the guard above: the organization is loaded by the
    matched key's own `organization_id`, and the database by that
    organization's name."""
    src = DEPS.read_text()
    functions = _functions()
    principal = ast.get_source_segment(src, functions["get_api_key_principal"])
    assert "db.get(Organization, matched.organization_id)" in principal
    assert "db_name=org.db_name" in principal
    key_db = ast.get_source_segment(src, functions["get_api_key_db"])
    assert "get_tenant_engine(principal.db_name)" in key_db


def test_the_key_model_has_no_authority_column_naming_a_person():
    """`created_by_id` records the minter and is deliberately not a foreign
    key; nothing else on the row names a person or a membership."""
    from app.models.api_key import ApiKey

    columns = {c.name: c for c in ApiKey.__table__.columns}
    assert not columns["organization_id"].nullable
    assert not {"user_id", "membership_id", "owner_id"} & set(columns)
    assert not columns["created_by_id"].foreign_keys
    fks = {fk.column.table.name for c in columns.values() for fk in c.foreign_keys}
    assert fks == {"organizations"}


def test_no_api_key_route_also_resolves_a_person_or_a_header_tenant():
    """Every route that authenticates by key, wherever it is mounted (the
    sweep's own check is limited to `/api/v1/`)."""
    from app.api import deps
    from app.tenant import get_tenant, get_tenant_db, get_tenant_slug

    forbidden = {
        deps.get_current_user,
        deps.get_authenticated_user,
        deps.get_org_id,
        get_tenant,
        get_tenant_db,
        get_tenant_slug,
    }
    routes = [
        (m, p, r) for m, p, r in _iter_api_routes() if deps.get_api_key_principal in _calls(r)
    ]
    assert routes, "no API-key routes found: the selection has gone blind"
    wrong = [f"{m} {p}" for m, p, r in routes if _calls(r) & forbidden]
    assert not wrong, f"API-key routes that also resolve a person or a header tenant: {wrong}"


# ---------------------------------------------------------------------------
# Behaviour
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_a_key_minted_by_a_two_workspace_account_acts_only_in_its_workspace(realdb):
    """The shared account (admin in `a`, clerk in `b`) mints a key in `a`.
    Sent with `b`'s slug and the account's own `b` session, it still reads
    `a` and only `a`; and it goes on doing so after the minter's membership
    in `a` has ended."""
    from app.api.deps import get_api_key_db
    from app.models.api_key import ApiKey, ApiKeyUsage
    from app.models.membership import Membership
    from tests.test_public_api_keys import _PLAN_PREFIX, _grant_public_api, _seed_invoice

    inv_a = await _seed_invoice(realdb.sessionmaker("a"), realdb.info("a").org_id, number="KEY-A")
    inv_b = await _seed_invoice(realdb.sessionmaker("b"), realdb.info("b").org_id, number="KEY-B")
    await _grant_public_api(realdb, "a")

    async with two_workspace_account(realdb) as account:
        key_id = None
        try:
            # Minted through the account's `a` session.
            client = realdb.client(key="a", role=None)
            client.headers["Authorization"] = f"Bearer {account.token_a}"
            async with client as c:
                minted = await c.post("/api/api-keys", json={"name": "two-workspace minter"})
            assert minted.status_code == 201, minted.text
            key_id = minted.json()["api_key"]["id"]
            plaintext = minted.json()["key"]

            async with realdb.control_sessionmaker()() as s:
                row = await s.get(ApiKey, key_id)
                assert row.organization_id == account.a.org_id
                assert row.created_by_id == account.user_id

            # The clerk membership cannot mint one in `b` at all.
            client = realdb.client(key="b", role=None)
            client.headers["Authorization"] = f"Bearer {account.token_b}"
            async with client as c:
                assert (await c.post("/api/api-keys", json={"name": "x"})).status_code == 403

            async def read_with_b_slug_and_b_session() -> None:
                client = realdb.client(key="b", role=None)
                # The harness points `get_api_key_db` at the client's tenant
                # (`b` here); drop it so the KEY's organization picks the
                # database, as in production.
                app.dependency_overrides.pop(get_api_key_db, None)
                client.headers["Authorization"] = f"Bearer {account.token_b}"
                client.headers["X-API-Key"] = plaintext
                async with client as c:
                    listed = await c.get("/api/v1/invoices")
                    direct_a = await c.get(f"/api/v1/invoices/{inv_a}")
                    direct_b = await c.get(f"/api/v1/invoices/{inv_b}")
                assert listed.status_code == 200, listed.text
                numbers = {row["invoice_number"] for row in listed.json()["data"]}
                assert numbers == {"KEY-A"}
                assert "KEY-B" not in listed.text
                assert direct_a.status_code == 200
                assert direct_b.status_code == 404

            await read_with_b_slug_and_b_session()

            # The key is not a session: alone, it opens no employee route.
            client = realdb.client(key="b", role=None)
            client.headers["X-API-Key"] = plaintext
            async with client as c:
                assert (await c.get("/api/invoices")).status_code == 401
                assert (await c.get("/api/api-keys")).status_code == 401

            # The minter's membership in `a` ends. The key is the workspace's.
            async with realdb.control_sessionmaker()() as s:
                await s.execute(
                    update(Membership)
                    .where(Membership.id == account.membership_a)
                    .values(is_active=False)
                )
                await s.commit()
            client = realdb.client(key="a", role=None)
            client.headers["Authorization"] = f"Bearer {account.token_a}"
            async with client as c:
                assert (await c.get("/api/auth/me")).status_code == 401
            await read_with_b_slug_and_b_session()
        finally:
            async with realdb.control_sessionmaker()() as s:
                await s.execute(
                    update(Membership)
                    .where(Membership.id == account.membership_a)
                    .values(is_active=True)
                )
                if key_id is not None:
                    await s.execute(delete(ApiKeyUsage).where(ApiKeyUsage.api_key_id == key_id))
                    await s.execute(delete(ApiKey).where(ApiKey.id == key_id))
                await s.commit()
            await realdb.purge_plans(_PLAN_PREFIX, org_ids=[realdb.info("a").org_id])

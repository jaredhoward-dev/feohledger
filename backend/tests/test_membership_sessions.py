"""Sessions are per membership (#614 Phase 2, decisions §692).

The fixture at the centre of #614's test plan: ONE account with memberships in
two workspaces — a clerk in its home workspace ``a`` and an admin in ``b`` —
and every check that the two never combine. Phase 3 is what will create the
second membership through an invite; here it is inserted directly, so the
session machinery is proven before any path can create one.
"""

from __future__ import annotations

import uuid

import pytest
from sqlalchemy import delete, select, update

from app.api.deps import create_access_token
from app.models.membership import Membership
from app.models.user import Role, UserRole

PASSWORD = "Passw0rd!xyz"


@pytest.fixture
def session_redis(monkeypatch):
    """Sign-in registers a session: the zset + hash stand-in, not the
    key/value-only autouse stub."""
    from tests.test_session_management import FakeRedis

    fake = FakeRedis()

    async def _get_redis():
        return fake

    monkeypatch.setattr("app.redis.get_redis", _get_redis)
    return fake


@pytest.fixture
async def two_workspace_clerk(realdb):
    """The harness's `a` clerk, given an ADMIN membership in `b` as well."""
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
        "membership_a": membership_a,
        "membership_b": membership_b,
        "email": realdb.email("a", "ap_clerk"),
    }
    async with realdb.control_sessionmaker()() as s:
        await s.execute(delete(Membership).where(Membership.id == membership_b))
        await s.execute(
            update(Membership).where(Membership.id == membership_a).values(is_active=True)
        )
        await s.commit()


def _client_with(realdb, key: str, token: str):
    c = realdb.client(key=key, role=None)
    c.headers["Authorization"] = f"Bearer {token}"
    return c


@pytest.mark.asyncio
async def test_roles_come_from_the_membership_of_the_tokens_workspace(realdb, two_workspace_clerk):
    f = two_workspace_clerk
    token_a = create_access_token(f["user_id"], f["a"].org_id, f["membership_a"])
    token_b = create_access_token(f["user_id"], f["b"].org_id, f["membership_b"])

    async with _client_with(realdb, "b", token_b) as c:
        me = (await c.get("/api/auth/me")).json()
        assert me["organization_id"] == str(f["b"].org_id)
        assert me["roles"] == ["admin"]
        # An admin-only route in b admits the b admin.
        assert (await c.get("/api/admin/users")).status_code == 200

    async with _client_with(realdb, "a", token_a) as c:
        me = (await c.get("/api/auth/me")).json()
        assert me["organization_id"] == str(f["a"].org_id)
        assert me["roles"] == ["ap_clerk"]
        # Admin in b does not make the same account an admin in a.
        assert (await c.get("/api/admin/users")).status_code == 403


@pytest.mark.asyncio
async def test_a_token_for_one_workspace_never_opens_the_other(realdb, two_workspace_clerk):
    f = two_workspace_clerk
    token_a = create_access_token(f["user_id"], f["a"].org_id, f["membership_a"])
    async with _client_with(realdb, "b", token_a) as c:
        # A route the clerk's own role admits, so only the tenant guard can
        # refuse it.
        r = await c.get("/api/invoices")
        assert r.status_code == 403
        assert "token_tenant_mismatch" in r.text


@pytest.mark.asyncio
async def test_a_mid_naming_another_membership_is_refused(realdb, two_workspace_clerk):
    f = two_workspace_clerk
    # org b with a's membership id: the claims disagree, so no membership.
    forged = create_access_token(f["user_id"], f["b"].org_id, f["membership_a"])
    async with _client_with(realdb, "b", forged) as c:
        assert (await c.get("/api/auth/me")).status_code == 401


@pytest.mark.asyncio
async def test_ending_one_membership_ends_only_that_workspaces_sessions(
    realdb, two_workspace_clerk
):
    f = two_workspace_clerk
    token_a = create_access_token(f["user_id"], f["a"].org_id, f["membership_a"])
    token_b = create_access_token(f["user_id"], f["b"].org_id, f["membership_b"])
    async with realdb.control_sessionmaker()() as s:
        await s.execute(
            update(Membership).where(Membership.id == f["membership_b"]).values(is_active=False)
        )
        await s.commit()

    async with _client_with(realdb, "b", token_b) as c:
        assert (await c.get("/api/auth/me")).status_code == 401
        # get_tenant refuses too, for a route that reads the tenant first.
        assert (await c.get("/api/admin/users")).status_code == 401
    async with _client_with(realdb, "a", token_a) as c:
        assert (await c.get("/api/auth/me")).status_code == 200


@pytest.mark.asyncio
async def test_password_sign_in_enters_the_membership_of_the_page(
    realdb, two_workspace_clerk, session_redis
):
    from app.utils import jwt_hs256

    f = two_workspace_clerk
    body = {"email": f["email"], "password": PASSWORD}

    async with realdb.client(key="b", role=None) as c:
        r = await c.post("/api/auth/login", json=body)
        assert r.status_code == 200, r.text
        claims = jwt_hs256.decode(r.json()["access_token"])
        assert claims["org"] == str(f["b"].org_id)
        assert claims["mid"] == str(f["membership_b"])

    async with realdb.client(key="a", role=None) as c:
        r = await c.post("/api/auth/login", json=body)
        claims = jwt_hs256.decode(r.json()["access_token"])
        assert claims["org"] == str(f["a"].org_id)
        assert claims["mid"] == str(f["membership_a"])

    # No workspace named and two to choose from: refused, naming neither.
    async with realdb.client(key="a", role=None) as c:
        del c.headers["X-Tenant-Slug"]
        r = await c.post("/api/auth/login", json=body)
        assert r.status_code == 400
        assert r.json()["detail"]["code"] == "workspace_required"


@pytest.mark.asyncio
async def test_a_workspace_the_account_is_not_in_is_the_wrong_workspace_refusal(
    realdb, two_workspace_clerk
):
    from app.models.organization import Organization

    f = two_workspace_clerk
    body = {"email": f["email"], "password": PASSWORD}
    # A third workspace the account has no membership in. Sign-in reads only
    # its row (the refusal's audit goes to the account's own workspace).
    slug = f"pytestc{uuid.uuid4().hex[:8]}"
    async with realdb.control_sessionmaker()() as s:
        s.add(Organization(name="Third", slug=slug, plan="free", db_name=f"feoh_{slug}"))
        await s.commit()
    try:
        async with realdb.client(key="a", role=None) as c:
            c.headers["X-Tenant-Slug"] = slug
            r = await c.post("/api/auth/login", json=body)
    finally:
        async with realdb.control_sessionmaker()() as s:
            await s.execute(delete(Organization).where(Organization.slug == slug))
            await s.commit()
    assert r.status_code == 403
    detail = r.json()["detail"]
    assert detail["code"] == "wrong_workspace"
    # Two memberships: the refusal names neither workspace.
    assert detail["params"].get("sign_in_url") is None


@pytest.mark.asyncio
async def test_a_removed_member_with_no_other_workspace_signs_in_like_an_unknown_one(
    realdb, two_workspace_clerk
):
    f = two_workspace_clerk
    async with realdb.control_sessionmaker()() as s:
        await s.execute(
            update(Membership).where(Membership.user_id == f["user_id"]).values(is_active=False)
        )
        await s.commit()
    async with realdb.client(key="a", role=None) as c:
        r = await c.post("/api/auth/login", json={"email": f["email"], "password": PASSWORD})
    assert r.status_code == 401
    assert r.json()["detail"] == "Invalid credentials"
    async with realdb.control_sessionmaker()() as s:
        await s.execute(
            update(Membership).where(Membership.user_id == f["user_id"]).values(is_active=True)
        )
        await s.commit()


@pytest.mark.asyncio
async def test_membership_revocation_spares_the_other_workspaces_sessions(session_redis):
    """`revoke_membership_sessions` ends the sessions tagged with that
    workspace (and any untagged legacy one), never another workspace's."""
    from app.redis import get_session_meta, is_token_blocked
    from app.services.session_management import register_session, revoke_membership_sessions

    user_id, org_a, org_b = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    await register_session(user_id, "jti-a", organization_id=org_a)
    await register_session(user_id, "jti-b", organization_id=org_b)
    await register_session(user_id, "jti-legacy")

    revoked = await revoke_membership_sessions(user_id, org_b)

    assert sorted(revoked) == ["jti-b", "jti-legacy"]
    assert await is_token_blocked("jti-b")
    assert not await is_token_blocked("jti-a")
    assert "jti-a" in await get_session_meta(user_id)

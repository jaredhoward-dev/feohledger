"""Sessions are per membership (#614 Phase 2, decisions §698).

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
    workspace, never another workspace's."""
    from app.redis import get_session_meta, is_token_blocked
    from app.services.session_management import register_session, revoke_membership_sessions

    user_id, org_a, org_b = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    await register_session(user_id, "jti-a", organization_id=org_a)
    await register_session(user_id, "jti-b", organization_id=org_b)

    revoked = await revoke_membership_sessions(user_id, org_b)

    assert revoked == ["jti-b"]
    assert await is_token_blocked("jti-b")
    assert not await is_token_blocked("jti-a")
    assert "jti-a" in await get_session_meta(user_id)


# ---------------------------------------------------------------------------
# Sessions are capped, listed and revoked per membership (decisions §721)
# ---------------------------------------------------------------------------


async def _sign_in(realdb, key: str, f) -> str:
    """A password sign-in on workspace ``key``'s page; returns the token."""
    async with realdb.client(key=key, role=None) as c:
        r = await c.post("/api/auth/login", json={"email": f["email"], "password": PASSWORD})
        assert r.status_code == 200, r.text
        return r.json()["access_token"]


async def _idp_session(f, key: str) -> str:
    """A session in workspace ``key`` recorded as established by that
    workspace's identity provider, as the SSO callback records it."""
    from app.api.deps import create_access_token_with_jti
    from app.services.session_management import register_session

    org_id = f[key].org_id
    token, jti = create_access_token_with_jti(
        f["user_id"], org_id, membership_id=f[f"membership_{key}"], method="sso:okta"
    )
    await register_session(f["user_id"], jti, method="sso:okta", organization_id=org_id)
    return token


async def _session_rows(realdb, key: str, user_id) -> list[dict]:
    from app.models.workflow import AuditLog

    async with realdb.sessionmaker(key)() as s:
        rows = (
            (
                await s.execute(
                    select(AuditLog)
                    .where(AuditLog.action == "auth.session.revoked", AuditLog.actor_id == user_id)
                    .order_by(AuditLog.created_at)
                )
            )
            .scalars()
            .all()
        )
        return [dict(r.details or {}) for r in rows]


@pytest.mark.asyncio
async def test_the_session_cap_counts_per_membership(session_redis, monkeypatch):
    """Signing in to workspace b never evicts a session in a."""
    from app.config import settings
    from app.redis import get_session_meta, is_token_blocked
    from app.services.session_management import register_session

    monkeypatch.setattr(settings, "max_concurrent_sessions", 2)
    user_id, org_a, org_b = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    for jti in ("a1", "a2"):
        assert await register_session(user_id, jti, organization_id=org_a) == []
    for jti in ("b1", "b2"):
        assert await register_session(user_id, jti, organization_id=org_b) == []

    # A third in b pushes out b's oldest, and nothing of a's.
    assert await register_session(user_id, "b3", organization_id=org_b) == ["b1"]
    assert await is_token_blocked("b1")
    assert sorted(await get_session_meta(user_id)) == ["a1", "a2", "b2", "b3"]
    assert not await is_token_blocked("a1")


# ---------------------------------------------------------------------------
# No employee session without a workspace (decisions §890)
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
@pytest.mark.parametrize("named", [{}, {"organization_id": None}, {"organization_id": "acme"}])
async def test_a_session_cannot_be_recorded_without_its_workspace(session_redis, named):
    from app.redis import get_active_sessions
    from app.services.session_management import register_session

    user_id = uuid.uuid4()
    with pytest.raises(TypeError):
        await register_session(user_id, "jti", **named)
    assert await get_active_sessions(user_id) == []


async def _stray(user_id, jti: str, meta: str | None) -> None:
    """A tracked session `register_session` could not have written."""
    from app.redis import track_session

    await track_session(user_id, jti, ttl_seconds=1800, max_sessions=0, meta=meta)


#: Recorded before the workspace was, damaged, and lost altogether.
STRAY_RECORDS = ['{"method":"password","ip":"1.1.1.1"}', "{not json", None]


@pytest.mark.asyncio
@pytest.mark.parametrize("meta", STRAY_RECORDS)
@pytest.mark.parametrize(
    "door", ["list", "revoke_one", "revoke_others", "revoke_membership", "sign_in"]
)
async def test_a_session_with_no_workspace_is_ended_by_whatever_meets_it(session_redis, door, meta):
    """Never listed as some workspace's, never left live and out of sight; the
    sessions that do name a workspace are untouched by it."""
    from app.redis import get_active_sessions, is_token_blocked
    from app.services import session_management as sm

    user_id, org_a, org_b = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    await sm.register_session(user_id, "a", organization_id=org_a)
    await sm.register_session(user_id, "b", organization_id=org_b)
    await _stray(user_id, "stray", meta)

    left = ["a", "b"]
    if door == "list":
        assert [s.jti for s in await sm.list_sessions(user_id, org_a)] == ["a"]
    elif door == "revoke_one":
        assert await sm.revoke_one_session(user_id, "stray", org_a) is False
    elif door == "revoke_others":
        assert await sm.revoke_other_sessions(user_id, "a", org_a) == []
    elif door == "revoke_membership":
        assert await sm.revoke_membership_sessions(user_id, org_b) == ["b"]
        left = ["a"]
    else:
        assert await sm.register_session(user_id, "a2", organization_id=org_a) == []
        left = ["a", "b", "a2"]

    assert await is_token_blocked("stray")
    assert await get_active_sessions(user_id) == left
    assert not await is_token_blocked("a")


@pytest.mark.asyncio
@pytest.mark.parametrize("meta", STRAY_RECORDS)
@pytest.mark.parametrize("door", ["account_sign_out", "revoke_user"])
async def test_the_account_wide_endings_still_end_a_session_with_no_workspace(
    session_redis, door, meta
):
    from app.redis import is_token_blocked
    from app.services import session_management as sm

    user_id, org_a = uuid.uuid4(), uuid.uuid4()
    await sm.register_session(user_id, "a", organization_id=org_a)
    await _stray(user_id, "stray", meta)
    if door == "account_sign_out":
        assert await sm.revoke_other_account_sessions(user_id, "a") == {"stray": None}
    else:
        assert sorted(await sm.revoke_user_sessions(user_id)) == ["a", "stray"]
    assert await is_token_blocked("stray")


@pytest.mark.asyncio
async def test_a_sign_in_in_progress_is_never_taken_for_a_session_with_no_workspace(
    session_redis, monkeypatch
):
    """The record is written before the session is tracked, so a list that runs
    in between finds neither a stray to end nor a session to show."""
    from app.redis import is_token_blocked
    from app.services import session_management as sm

    user_id, org = uuid.uuid4(), uuid.uuid4()
    zadd, hset = session_redis.zadd, session_redis.hset

    async def _zadd(*args):
        added = await zadd(*args)
        await sm.list_sessions(user_id, org)
        return added

    async def _hset(*args):
        await sm.list_sessions(user_id, org)
        return await hset(*args)

    monkeypatch.setattr(session_redis, "zadd", _zadd)
    monkeypatch.setattr(session_redis, "hset", _hset)
    await sm.register_session(user_id, "new", organization_id=org)

    assert not await is_token_blocked("new")
    assert [s.jti for s in await sm.list_sessions(user_id, org)] == ["new"]


@pytest.mark.asyncio
async def test_a_suppliers_sessions_name_no_workspace_and_are_capped_together(
    session_redis, monkeypatch
):
    from app.config import settings
    from app.redis import get_active_sessions, get_session_meta
    from app.services.session_management import SUPPLIER_PORTAL, register_session

    monkeypatch.setattr(settings, "max_concurrent_sessions", 2)
    supplier = uuid.uuid4()
    for jti in ("s1", "s2"):
        assert await register_session(supplier, jti, organization_id=SUPPLIER_PORTAL) == []
    assert await register_session(supplier, "s3", organization_id=SUPPLIER_PORTAL) == ["s1"]
    assert await get_active_sessions(supplier) == ["s2", "s3"]
    assert all('"org"' not in raw for raw in (await get_session_meta(supplier)).values())


def test_only_the_supplier_portal_opts_out_of_naming_a_workspace():
    from pathlib import Path

    app = Path(__file__).resolve().parents[1] / "app"
    users = {
        str(p.relative_to(app))
        for p in app.rglob("*.py")
        if "organization_id=SUPPLIER_PORTAL" in p.read_text() or "SessionScope" in p.read_text()
    }
    assert users == {"api/portal_auth.py", "services/session_management.py"}


@pytest.mark.asyncio
async def test_the_list_and_both_revocations_stay_inside_the_sessions_workspace(
    realdb, two_workspace_clerk, session_redis
):
    from app.utils import jwt_hs256

    f = two_workspace_clerk
    a_one, a_two = await _sign_in(realdb, "a", f), await _sign_in(realdb, "a", f)
    b_one = await _sign_in(realdb, "b", f)
    b_jti = jwt_hs256.decode(b_one)["jti"]

    async with _client_with(realdb, "a", a_one) as c:
        listed = (await c.get("/api/auth/sessions")).json()
        assert {s["id"] for s in listed} == {
            jwt_hs256.decode(a_one)["jti"],
            jwt_hs256.decode(a_two)["jti"],
        }
        # b's session is not this membership's to end, by handle or in bulk:
        # the same 404 as a handle that does not exist.
        assert (await c.delete(f"/api/auth/sessions/{b_jti}")).status_code == 404
        assert (await c.delete("/api/auth/sessions/no-such-session")).status_code == 404
        r = await c.post("/api/auth/sessions/revoke-others")
        assert r.status_code == 200 and r.json() == {"revoked": 1}
        assert (await c.get("/api/auth/me")).status_code == 200

    async with _client_with(realdb, "a", a_two) as c:
        assert (await c.get("/api/auth/me")).status_code == 401
    async with _client_with(realdb, "b", b_one) as c:
        assert (await c.get("/api/auth/me")).status_code == 200
        assert [s["id"] for s in (await c.get("/api/auth/sessions")).json()] == [b_jti]
    # a's trail has the row; b's has none.
    assert await _session_rows(realdb, "a", f["user_id"]) == [{"scope": "others", "revoked": 1}]
    assert await _session_rows(realdb, "b", f["user_id"]) == []


@pytest.mark.asyncio
async def test_account_wide_sign_out_needs_the_accounts_own_proof(
    realdb, two_workspace_clerk, session_redis
):
    f = two_workspace_clerk
    a_password = await _sign_in(realdb, "a", f)
    a_other = await _sign_in(realdb, "a", f)
    b_password = await _sign_in(realdb, "b", f)
    a_idp = await _idp_session(f, "a")

    # A session a's identity provider established speaks for a only.
    async with _client_with(realdb, "a", a_idp) as c:
        r = await c.post("/api/auth/sessions/revoke-others", json={"scope": "account"})
        assert r.status_code == 403
        assert r.json()["detail"]["code"] == "account_proof_required"
    async with _client_with(realdb, "b", b_password) as c:
        assert (await c.get("/api/auth/me")).status_code == 200

    # The account's own password session ends every other one, everywhere.
    async with _client_with(realdb, "a", a_password) as c:
        r = await c.post("/api/auth/sessions/revoke-others", json={"scope": "account"})
        assert r.status_code == 200 and r.json() == {"revoked": 3}
        assert (await c.get("/api/auth/me")).status_code == 200
    for key, token in (("a", a_other), ("a", a_idp), ("b", b_password)):
        async with _client_with(realdb, key, token) as c:
            assert (await c.get("/api/auth/me")).status_code == 401, key
    # Each workspace's trail counts its own sessions only.
    assert await _session_rows(realdb, "a", f["user_id"]) == [{"scope": "account", "revoked": 2}]
    assert await _session_rows(realdb, "b", f["user_id"]) == [{"scope": "account", "revoked": 1}]


@pytest.mark.asyncio
async def test_a_password_session_is_not_own_proof_once_the_account_has_a_second_factor(
    realdb, two_workspace_clerk, session_redis, monkeypatch
):
    from app.config import settings
    from app.models.user import User

    f = two_workspace_clerk
    token = await _sign_in(realdb, "a", f)
    monkeypatch.setattr(settings, "mfa_enabled", True)
    async with realdb.control_sessionmaker()() as s:
        await s.execute(update(User).where(User.id == f["user_id"]).values(mfa_enabled=True))
        await s.commit()
    try:
        async with _client_with(realdb, "a", token) as c:
            r = await c.post("/api/auth/sessions/revoke-others", json={"scope": "account"})
            assert r.status_code == 403
            assert r.json()["detail"]["code"] == "account_proof_required"
    finally:
        async with realdb.control_sessionmaker()() as s:
            await s.execute(update(User).where(User.id == f["user_id"]).values(mfa_enabled=False))
            await s.commit()


@pytest.mark.asyncio
async def test_account_revocation_ends_the_sessions_of_every_workspace(session_redis):
    """The account-level events (password reset, erasure, an operator's
    revoke) keep ending both workspaces' sessions."""
    from app.redis import get_session_meta, is_token_blocked
    from app.services.session_management import register_session, revoke_user_sessions

    user_id, org_a, org_b = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    await register_session(user_id, "jti-a", organization_id=org_a)
    await register_session(user_id, "jti-b", organization_id=org_b)

    assert sorted(await revoke_user_sessions(user_id)) == ["jti-a", "jti-b"]
    assert await is_token_blocked("jti-a") and await is_token_blocked("jti-b")
    assert await get_session_meta(user_id) == {}

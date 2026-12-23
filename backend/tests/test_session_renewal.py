"""Session renewal (`POST /api/auth/session/renew`, `docs/decisions.md` §681).

A session renews while its holder is active: each renewal mints a token for the
SAME session (same JTI, same `org`, same absolute deadline) that expires one
idle window from now, never past the deadline. These tests pin that renewal
weakens nothing that ends a session:

  - it extends within the idle window and never past the absolute deadline;
  - a session past its deadline, logged out, revoked, evicted or deactivated is
    not renewed, and a token renewed BEFORE a revocation is refused after it
    (the renewal re-mints the revoked JTI, and the blocklist entry outlives
    every token of the session);
  - the renewed token's `org` is the account's, so `tenant.get_tenant`'s
    cross-check holds, and a token naming another org is not renewed;
  - a renewal grants no more than a sign-in would grant now: a password
    session is not extended once the org closes password sign-in, nor a
    password-only one once a second factor is required.

DB-free: the real `get_authenticated_user` runs against a mock control-plane
session that returns a stub account, and every Redis structure lives in the
in-memory `FakeRedis` shared with `test_session_management.py`.
"""

from __future__ import annotations

import base64
import json
import time
import uuid
from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import httpx
import pytest
from fastapi import HTTPException

from app.api import auth as auth_api
from app.api.deps import create_access_token_with_jti, get_authenticated_user, get_current_user
from app.config import settings
from app.utils import jwt_hs256
from tests.members import membership_double
from tests.test_session_management import FakeRedis

# Logout writes an auth audit row through its own sessions (tests/conftest.py).
pytestmark = pytest.mark.usefixtures("no_auth_audit_write")

ORG_ID = uuid.uuid4()
#: The browser a session signs in from and renews from.
UA = "Mozilla/5.0 (Macintosh; Intel Mac OS X 14_0) AppleWebKit/537.36 Chrome/120.0 Safari/537.36"
IP = "203.0.113.7"
IDLE = settings.access_token_expire_minutes * 60


@pytest.fixture
def fake_redis(monkeypatch):
    fake = FakeRedis()

    async def _get_redis():
        return fake

    monkeypatch.setattr("app.redis.get_redis", _get_redis)
    return fake


@pytest.fixture
def policy(monkeypatch):
    """The org + factor reads `_renewal_refusal` makes, set per test.

    Defaults: an org that neither closes password sign-in nor requires MFA,
    and an account with no passkey."""
    state = SimpleNamespace(sso_only=False, org_settings={}, passkeys=[], sso_available=True)

    async def _load_org(db, org_id):
        return SimpleNamespace(id=org_id, settings=state.org_settings)

    async def _entitlements(db, org):
        return {}

    async def _passkeys(db, user_id):
        return state.passkeys

    async def _account_requires(db, user_id):
        # The account's one workspace is the session's (decisions §768).
        from app.services import mfa

        return mfa.org_requires_mfa(state.org_settings)

    monkeypatch.setattr(auth_api, "_load_user_org", _load_org)
    monkeypatch.setattr(auth_api, "account_requires_second_factor", _account_requires)
    monkeypatch.setattr(auth_api, "_sso_only_entitlements", _entitlements)
    monkeypatch.setattr(auth_api, "_org_closes_password_sign_in", lambda org, ent: state.sso_only)
    monkeypatch.setattr(auth_api, "_user_passkeys", _passkeys)
    monkeypatch.setattr(auth_api, "get_entitlements", _entitlements)
    monkeypatch.setattr(auth_api, "plan_scoped_settings", lambda settings_, ent: settings_)
    monkeypatch.setattr(
        auth_api, "sso_sign_in_available", lambda settings_, protocol: state.sso_available
    )
    return state


class _Account(SimpleNamespace):
    """A stub account acting through its one membership (#614 Phase 2): the
    workspace and roles come from the membership the resolver binds, exactly
    as `User.workspace_id` / `User.roles` read them."""

    @property
    def workspace_id(self):
        return self.membership.organization_id

    @property
    def roles(self):
        return self.membership.roles


def _account(**overrides):
    account_id = overrides.pop("id", None) or uuid.uuid4()
    values = dict(
        id=account_id,
        organization_id=ORG_ID,
        is_active=True,
        mfa_enabled=False,
        legal_current_acceptances=99,
    )
    values.update(overrides)
    account = _Account(**values)
    # The membership the session acts through: in the account's home, as
    # every Phase 2 account has.
    account.home_membership = membership_double(
        id=uuid.uuid4(),
        user_id=account_id,
        organization_id=ORG_ID,
        is_active=True,
        roles=[],
        # Joined: the person has signed in through it before (#614 Phase 3).
        accepted_at=datetime(2026, 1, 1, tzinfo=UTC),
        invite_expires_at=None,
    )
    account.membership = None
    return account


def _fake_db(*, account=None, org=None):
    """A control-plane session answering each `select` by the entity it reads:
    the account, its membership, or the organization."""
    from app.models.membership import Membership
    from app.models.organization import Organization
    from app.models.user import User

    async def _execute(stmt, *args, **kwargs):
        entity = stmt.column_descriptions[0].get("entity")
        if entity is User:
            row = account
        elif entity is Membership:
            row = account.home_membership if account is not None else None
        elif entity is Organization:
            row = org
        else:
            row = None
        result = MagicMock()
        result.scalar_one_or_none = MagicMock(return_value=row)
        return result

    db = AsyncMock()
    db.execute = AsyncMock(side_effect=_execute)
    return db


def _db_returning(account):
    return _fake_db(account=account)


async def _sign_in(account, *, method="password+mfa:totp", user_agent=UA, **mint):
    """Mint a sign-in token for ``account`` and track it, as login does."""
    from app.services.session_management import register_session

    token, jti = create_access_token_with_jti(
        account.id,
        account.organization_id,
        membership_id=account.home_membership.id,
        method=method,
        **mint,
    )
    await register_session(
        account.id, jti, method=method, user_agent=user_agent, ip=IP, organization_id=ORG_ID
    )
    return token, jti


def _request(user_agent=UA, ip=IP):
    from starlette.requests import Request

    headers = [(b"user-agent", user_agent.encode())] if user_agent is not None else []
    return Request(
        {"type": "http", "method": "POST", "path": "/", "headers": headers, "client": (ip, 1)}
    )


async def _resolve(token, account):
    """The real access-token resolver, as every employee route runs it."""
    return await get_authenticated_user(authorization=f"Bearer {token}", db=_db_returning(account))


async def _renew(token, account, *, user_agent=UA, ip=IP):
    principal = await _resolve(token, account)
    return await auth_api.renew_session(
        request=_request(user_agent, ip), user=principal, db=_db_returning(account)
    )


# ---------------------------------------------------------------------------
# The token a sign-in mints
# ---------------------------------------------------------------------------


def test_sign_in_token_carries_its_session_deadline():
    before = int(time.time())
    token, jti = create_access_token_with_jti(uuid.uuid4(), ORG_ID, membership_id=uuid.uuid4())
    claims = jwt_hs256.decode(token)
    assert claims["jti"] == jti
    assert claims["rat"] >= before
    # One idle window, under an absolute deadline set at sign-in.
    assert claims["exp"] == claims["rat"] + IDLE
    assert claims["sxp"] == claims["rat"] + settings.session_absolute_max_minutes * 60
    assert claims["exp"] <= claims["sxp"]


def test_a_token_never_outlives_its_session_deadline():
    now = int(time.time())
    token, _ = create_access_token_with_jti(
        uuid.uuid4(),
        ORG_ID,
        membership_id=uuid.uuid4(),
        jti="j",
        session_expires_at=now + 60,
        issued_at=now,
    )
    claims = jwt_hs256.decode(token)
    assert claims["exp"] == now + 60 == claims["sxp"]


def test_absolute_limit_is_never_shorter_than_one_token():
    from app.services import session_management

    with patch("app.services.session_management.settings") as fake:
        fake.access_token_expire_minutes = 30
        fake.session_absolute_max_minutes = 5
        assert session_management.absolute_session_seconds() == 30 * 60


# ---------------------------------------------------------------------------
# Renewal extends, within the limits
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_renewal_extends_the_same_session(fake_redis, policy):
    from app.services.session_management import list_sessions

    account = _account()
    issued = int(time.time()) - 600
    token, jti = await _sign_in(account, issued_at=issued)
    old = jwt_hs256.decode(token)

    res = await _renew(token, account)
    new = jwt_hs256.decode(res.access_token)

    # Same session: same JTI, same org, same absolute deadline.
    assert new["jti"] == jti
    assert new["org"] == str(ORG_ID)
    assert new["sxp"] == old["sxp"]
    # Extended: a fresh idle window from now, later than the old expiry.
    assert new["exp"] > old["exp"]
    assert new["exp"] == new["rat"] + IDLE
    assert int(res.expires_at.timestamp()) == new["exp"]
    assert int(res.session_expires_at.timestamp()) == new["sxp"]
    # The renewed token authenticates.
    assert (await _resolve(res.access_token, account)).session_jti == jti
    # The session list shows the moved expiry rather than pruning the session
    # at sign-in + one window — a pruned session could not be revoked.
    [listed] = await list_sessions(account.id)
    assert listed.jti == jti
    assert int(listed.expires_at.timestamp()) == new["exp"]
    # And the set's TTL was re-armed, so a revocation still finds it.
    assert fake_redis.ttls[f"active_jtis:{account.id}"] == IDLE


@pytest.mark.asyncio
async def test_renewal_never_passes_the_absolute_deadline(fake_redis, policy):
    account = _account()
    now = int(time.time())
    token, _ = await _sign_in(account, session_expires_at=now + 90, issued_at=now)

    res = await _renew(token, account)
    claims = jwt_hs256.decode(res.access_token)

    assert claims["exp"] == now + 90 == claims["sxp"]
    assert res.expires_at == res.session_expires_at


@pytest.mark.asyncio
async def test_renewal_is_refused_past_the_absolute_deadline(fake_redis, policy):
    """The deadline recorded at sign-in binds even a token whose own claims
    (minted before `sxp` existed, or tampered with under a leaked key) say
    otherwise: the earlier of the two wins."""
    account = _account()
    token, jti = await _sign_in(account)
    meta_key = f"session_meta:{account.id}"
    record = json.loads(fake_redis.hashes[meta_key][jti])
    record["sxp"] = str(int(time.time()) - 1)
    fake_redis.hashes[meta_key][jti] = json.dumps(record).encode()

    with pytest.raises(HTTPException) as exc:
        await _renew(token, account)
    assert exc.value.status_code == 401


@pytest.mark.asyncio
async def test_a_legacy_token_takes_its_deadline_from_sign_in(fake_redis, policy, monkeypatch):
    """A token minted before `sxp` existed renews too, under sign-in + the
    current absolute limit — and the renewed token carries the claim."""
    from app.services.session_management import register_session

    # `register_session` reads the clock twice: once for the recorded deadline,
    # once for the sign-in score. Hold it, or a second boundary between the two
    # reads leaves the deadline one second short of the score's.
    signed_in_at = time.time()
    monkeypatch.setattr(time, "time", lambda: signed_in_at)
    account = _account()
    jti = str(uuid.uuid4())
    await register_session(
        account.id, jti, method="password+mfa:totp", user_agent=UA, organization_id=ORG_ID
    )
    signed_in = fake_redis.zsets[f"active_jtis:{account.id}"][0][0]
    legacy = jwt_hs256.encode(
        {
            "sub": str(account.id),
            "org": str(ORG_ID),
            "typ": "user",
            "jti": jti,
            "exp": int(time.time()) + 60,
        }
    )

    res = await _renew(legacy, account)
    claims = jwt_hs256.decode(res.access_token)
    assert claims["sxp"] == int(signed_in) + settings.session_absolute_max_minutes * 60


# ---------------------------------------------------------------------------
# Everything that ended a session still ends it
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_no_renewal_after_logout(fake_redis, policy):
    account = _account()
    token, jti = await _sign_in(account)
    await auth_api.logout(request=MagicMock(), authorization=f"Bearer {token}")

    # The token itself is refused…
    with pytest.raises(HTTPException) as exc:
        await _resolve(token, account)
    assert exc.value.status_code == 401
    # …and the blocklist entry lasts to the session's deadline, so no token of
    # it — however recently renewed — outlives the logout.
    deadline = jwt_hs256.decode(token)["sxp"]
    assert fake_redis.ttls[f"token:blocked:{jti}"] >= deadline - int(time.time()) - 1


@pytest.mark.asyncio
async def test_logout_of_a_legacy_token_blocks_for_the_full_absolute_limit(fake_redis, policy):
    """A token minted before `sxp` existed may since have been renewed under a
    derived deadline; its logout entry covers the whole absolute limit."""
    from app.redis import track_session
    from app.services.session_management import absolute_session_seconds

    account = _account()
    jti = str(uuid.uuid4())
    await track_session(account.id, jti, ttl_seconds=IDLE, max_sessions=5)
    legacy = jwt_hs256.encode(
        {
            "sub": str(account.id),
            "org": str(ORG_ID),
            "typ": "user",
            "jti": jti,
            "exp": int(time.time()) + 60,
        }
    )
    await auth_api.logout(request=MagicMock(), authorization=f"Bearer {legacy}")
    assert fake_redis.ttls[f"token:blocked:{jti}"] == absolute_session_seconds()


@pytest.mark.asyncio
async def test_a_supplier_portal_token_cannot_renew(fake_redis, policy):
    """A `typ=vendor` token never resolves through the employee resolver this
    route depends on: a supplier renews on its own route,
    `POST /api/portal/auth/session/renew` (decisions §780,
    `tests/test_portal_session_renewal.py`), never here."""
    from app.api.deps import create_vendor_access_token

    vendor_token = create_vendor_access_token(uuid.uuid4(), uuid.uuid4())
    with pytest.raises(HTTPException) as exc:
        await _resolve(vendor_token, _account())
    assert exc.value.status_code == 401


@pytest.mark.asyncio
async def test_a_renewal_that_loses_to_a_revocation_leaves_no_record(fake_redis, policy):
    """The revocation lands between the renewal's membership check and its
    write: the write is taken back, so no record of the revoked session (IP,
    device) is re-created."""
    from app.redis import refresh_session

    account = _account()
    _, jti = await _sign_in(account)
    key = f"active_jtis:{account.id}"
    real_hset = fake_redis.hset

    async def _hset_after_revocation(name, field, value):
        fake_redis.zsets[key] = []
        return await real_hset(name, field, value)

    fake_redis.hset = _hset_after_revocation
    assert not await refresh_session(account.id, jti, "{}", IDLE)
    assert jti not in fake_redis.hashes.get(f"session_meta:{account.id}", {})


@pytest.mark.asyncio
async def test_no_renewal_of_an_untracked_session(fake_redis, policy):
    """Not blocklisted but no longer tracked (pruned, or tracked by a set that
    expired): renewal must not bring it back."""
    account = _account()
    token, jti = await _sign_in(account)
    fake_redis.zsets[f"active_jtis:{account.id}"] = []

    with pytest.raises(HTTPException) as exc:
        await _renew(token, account)
    assert exc.value.status_code == 401


@pytest.mark.asyncio
async def test_revocation_beats_a_token_renewed_before_it(fake_redis, policy):
    """Deactivation, a role change and a password reset all revoke through
    `revoke_user_sessions`. A token renewed just before carries the same JTI,
    so it is refused too, for as long as it could ever be valid."""
    from app.services.session_management import revoke_user_sessions

    account = _account()
    token, jti = await _sign_in(account)
    renewed = (await _renew(token, account)).access_token

    await revoke_user_sessions(account.id)

    for presented in (token, renewed):
        with pytest.raises(HTTPException) as exc:
            await _resolve(presented, account)
        assert exc.value.status_code == 401
    deadline = jwt_hs256.decode(renewed)["sxp"]
    assert fake_redis.ttls[f"token:blocked:{jti}"] >= deadline - int(time.time()) - 1


@pytest.mark.asyncio
async def test_revocation_racing_a_renewal_wins(fake_redis, policy, monkeypatch):
    """The revocation lands between the renewal's checks and its record: the
    renewal must not hand out a token."""
    from app.services import session_management

    account = _account()
    token, _ = await _sign_in(account)
    real = session_management.renewable_session

    async def _then_revoke(user_id, jti, deadline):
        found = await real(user_id, jti, deadline)
        await session_management.revoke_user_sessions(user_id)
        return found

    monkeypatch.setattr(auth_api, "renewable_session", _then_revoke)
    with pytest.raises(HTTPException) as exc:
        await _renew(token, account)
    assert exc.value.status_code == 401


@pytest.mark.asyncio
async def test_an_evicted_session_stays_blocked_to_its_deadline(fake_redis, policy):
    from app.services.session_management import absolute_session_seconds

    account = _account()
    _, first = await _sign_in(account)
    with patch.object(settings, "max_concurrent_sessions", 1):
        await _sign_in(account)
    assert fake_redis.ttls[f"token:blocked:{first}"] == absolute_session_seconds()


@pytest.mark.asyncio
async def test_a_deactivated_account_cannot_renew(fake_redis, policy):
    account = _account()
    token, _ = await _sign_in(account)
    account.is_active = False
    with pytest.raises(HTTPException) as exc:
        await _renew(token, account)
    assert exc.value.status_code == 401


# ---------------------------------------------------------------------------
# The org cross-check
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_a_token_naming_another_org_is_not_renewed(fake_redis, policy):
    account = _account()
    _, jti = await _sign_in(account)
    forged = jwt_hs256.encode(
        {
            "sub": str(account.id),
            "org": str(uuid.uuid4()),
            "typ": "user",
            "jti": jti,
            "exp": int(time.time()) + 60,
        }
    )
    with pytest.raises(HTTPException) as exc:
        await _renew(forged, account)
    assert exc.value.status_code == 401


@pytest.mark.asyncio
async def test_a_renewed_token_still_fails_the_tenant_cross_check(fake_redis, policy):
    """`tenant.get_tenant` refuses the renewed token on another workspace and
    accepts it on its own, exactly as it treats the token it replaced."""
    from app.tenant import get_tenant

    account = _account()
    token, _ = await _sign_in(account)
    renewed = (await _renew(token, account)).access_token

    def _db_with_org(org_id):
        return _fake_db(account=account, org=SimpleNamespace(id=org_id))

    own = await get_tenant(slug="acme", db=_db_with_org(ORG_ID), authorization=f"Bearer {renewed}")
    assert own.id == ORG_ID
    with pytest.raises(HTTPException) as exc:
        await get_tenant(
            slug="other", db=_db_with_org(uuid.uuid4()), authorization=f"Bearer {renewed}"
        )
    assert exc.value.status_code == 403
    assert exc.value.detail["code"] == "token_tenant_mismatch"


# ---------------------------------------------------------------------------
# A renewal grants no more than a sign-in would grant now
# ---------------------------------------------------------------------------


def _refusal(exc: pytest.ExceptionInfo) -> str:
    assert exc.value.status_code == 403
    assert exc.value.detail["code"] == "session_renewal_refused"
    return exc.value.detail["params"]["reason"]


@pytest.mark.asyncio
@pytest.mark.parametrize("method", ["password", "password+mfa:totp", None])
async def test_password_sessions_stop_renewing_once_sso_is_required(fake_redis, policy, method):
    account = _account()
    token, _ = await _sign_in(account, method=method)
    policy.sso_only = True
    with pytest.raises(HTTPException) as exc:
        await _renew(token, account)
    assert _refusal(exc) == "password_sign_in_closed"
    # Not ended: the current token is still good until its own expiry.
    assert (await _resolve(token, account)).id == account.id


@pytest.mark.asyncio
@pytest.mark.parametrize("method", ["sso:okta", "saml:entra"])
async def test_sso_sessions_keep_renewing_under_sso_only(fake_redis, policy, method):
    account = _account()
    token, _ = await _sign_in(account, method=method)
    policy.sso_only = True
    policy.org_settings = {"mfa": {"required": True}}
    assert (await _renew(token, account)).access_token


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "requirement",
    ["org_requires_mfa", "account_has_totp", "account_has_passkey"],
)
async def test_password_only_sessions_stop_renewing_once_a_factor_is_required(
    fake_redis, policy, requirement
):
    account = _account()
    token, _ = await _sign_in(account, method="password")
    if requirement == "org_requires_mfa":
        policy.org_settings = {"mfa": {"required": True}}
    elif requirement == "account_has_totp":
        account.mfa_enabled = True
    else:
        policy.passkeys = [object()]
    with patch.object(settings, "mfa_enabled", True):
        with pytest.raises(HTTPException) as exc:
            await _renew(token, account)
    assert _refusal(exc) == "second_factor_required"


@pytest.mark.asyncio
async def test_a_two_factor_session_renews_under_an_mfa_requirement(fake_redis, policy):
    account = _account(mfa_enabled=True)
    token, _ = await _sign_in(account, method="password+mfa:totp")
    policy.org_settings = {"mfa": {"required": True}}
    with patch.object(settings, "mfa_enabled", True):
        assert (await _renew(token, account)).access_token


@pytest.mark.asyncio
async def test_password_only_sessions_renew_while_mfa_is_switched_off(fake_redis, policy):
    """`FEOH_MFA_ENABLED` off is the platform saying no sign-in asks for a
    second factor (local dev), so none is demanded of a renewal either."""
    account = _account(mfa_enabled=True)
    token, _ = await _sign_in(account, method="password")
    with patch.object(settings, "mfa_enabled", False):
        assert (await _renew(token, account)).access_token


# ---------------------------------------------------------------------------
# The route
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_route_is_mounted_behind_the_employee_resolver(fake_redis, policy):
    """Mounted at `/api/auth/session/renew` behind `get_current_user` (the
    Terms / Privacy gate included), and answers with the renewed token."""
    from app.database import get_control_db
    from app.main import app

    account = _account()
    token, jti = await _sign_in(account)
    principal = await _resolve(token, account)

    async def _user():
        return principal

    async def _db():
        yield _db_returning(account)

    app.dependency_overrides[get_current_user] = _user
    app.dependency_overrides[get_control_db] = _db
    try:
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test"
        ) as c:
            res = await c.post("/api/auth/session/renew", headers={"user-agent": UA})
    finally:
        app.dependency_overrides.clear()
    assert res.status_code == 200
    body = res.json()
    assert jwt_hs256.decode(body["access_token"])["jti"] == jti
    assert set(body) == {"access_token", "token_type", "expires_at", "session_expires_at"}


# ---------------------------------------------------------------------------
# SSO sessions (security review M1)
# ---------------------------------------------------------------------------


def test_an_sso_sign_in_takes_the_shorter_sso_limit():
    for method in ("sso:okta", "saml:entra"):
        token, _ = create_access_token_with_jti(
            uuid.uuid4(), ORG_ID, membership_id=uuid.uuid4(), method=method
        )
        claims = jwt_hs256.decode(token)
        assert claims["sxp"] == claims["rat"] + settings.sso_session_absolute_max_minutes * 60
    token, _ = create_access_token_with_jti(
        uuid.uuid4(), ORG_ID, membership_id=uuid.uuid4(), method="password"
    )
    claims = jwt_hs256.decode(token)
    assert claims["sxp"] == claims["rat"] + settings.session_absolute_max_minutes * 60
    assert settings.sso_session_absolute_max_minutes < settings.session_absolute_max_minutes


def test_the_sso_limit_never_exceeds_the_general_one():
    from app.services import session_management

    with patch("app.services.session_management.settings") as fake:
        fake.access_token_expire_minutes = 30
        fake.session_absolute_max_minutes = 120
        fake.sso_session_absolute_max_minutes = 480
        assert session_management.absolute_session_seconds("sso:okta") == 120 * 60


@pytest.mark.asyncio
@pytest.mark.parametrize("method", ["sso:okta", "saml:entra"])
async def test_sso_sessions_stop_renewing_once_sso_sign_in_is_gone(fake_redis, policy, method):
    account = _account()
    token, _ = await _sign_in(account, method=method)
    assert (await _renew(token, account)).access_token
    policy.sso_available = False
    with pytest.raises(HTTPException) as exc:
        await _renew(token, account)
    assert _refusal(exc) == "sso_sign_in_unavailable"


@pytest.mark.asyncio
async def test_the_sso_check_asks_for_the_session_protocol(fake_redis, policy, monkeypatch):
    asked: list[str] = []

    def _available(settings_, protocol):
        asked.append(protocol)
        return True

    monkeypatch.setattr(auth_api, "sso_sign_in_available", _available)
    account = _account()
    for method in ("sso:okta", "saml:entra"):
        token, _ = await _sign_in(account, method=method)
        await _renew(token, account)
    assert asked == ["oidc", "saml"]


def _oidc_block(**over):
    block = {
        "enabled": True,
        "discovery_url": "https://idp.example.com/.well-known/openid-configuration",
        "client_id": "feoh",
        "client_secret_configured": True,
    }
    block.update(over)
    return {"sso": block}


def _saml_block(**over):
    import base64

    block = {
        "enabled": True,
        "protocol": "saml",
        "provider": "saml",
        "idp_entity_id": "https://idp.example.com/saml",
        "idp_sso_url": "https://idp.example.com/saml/sso",
        "idp_x509_cert": base64.b64encode(b"fake-but-valid-base64-der-bytes").decode(),
    }
    block.update(over)
    return {"sso": block}


@pytest.mark.parametrize(
    "org_settings,protocol,expected",
    [
        (_oidc_block(), "oidc", True),
        (_oidc_block(), "saml", False),  # the org moved protocol
        (_oidc_block(enabled=False), "oidc", False),  # switched off
        (_oidc_block(discovery_url="file:///etc/passwd"), "oidc", False),  # no longer resolves
        (_oidc_block(client_id=""), "oidc", False),
        (_saml_block(), "saml", True),
        (_saml_block(), "oidc", False),
        (_saml_block(idp_sso_url=""), "saml", False),
        ({}, "oidc", False),  # removed
        (None, "saml", False),
    ],
)
def test_sso_sign_in_available(org_settings, protocol, expected):
    from app.services.sso import sso_sign_in_available

    assert sso_sign_in_available(org_settings, protocol) is expected


# ---------------------------------------------------------------------------
# A trace of every renewal, and only from the signing-in client (M2)
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_every_renewal_is_audited_without_the_token(fake_redis, policy, monkeypatch):
    rows: list[dict] = []

    async def _capture(**kwargs):
        rows.append(kwargs)

    monkeypatch.setattr(auth_api, "dispatch_auth_audit", _capture)
    account = _account()
    token, _ = await _sign_in(account)
    res = await _renew(token, account, ip="198.51.100.9")

    [row] = rows
    assert row["action"] == "auth.session.renewed"
    assert row["actor_id"] == account.id
    assert row["details"] == {"ip": "198.51.100.9", "device": "Chrome on macOS"}
    assert token not in repr(row) and res.access_token not in repr(row)
    assert UA not in repr(row)


@pytest.mark.asyncio
async def test_the_session_list_shows_the_latest_renewal(fake_redis, policy):
    from app.services.session_management import list_sessions

    account = _account()
    token, _ = await _sign_in(account)
    [before] = await list_sessions(account.id)
    assert before.last_renewed_at is None and before.last_ip is None

    await _renew(token, account, ip="198.51.100.9")
    [after] = await list_sessions(account.id)
    assert after.ip == IP  # sign-in network kept
    assert after.last_ip == "198.51.100.9"
    assert after.last_device == "Chrome on macOS"
    assert abs(after.last_renewed_at.timestamp() - time.time()) < 5
    # The raw User-Agent is never stored, only its keyed digest.
    stored = fake_redis.hashes[f"session_meta:{account.id}"]
    assert UA not in repr(stored)


@pytest.mark.asyncio
async def test_the_sessions_route_returns_the_latest_renewal(fake_redis, policy):
    account = _account()
    token, jti = await _sign_in(account)
    await _renew(token, account, ip="198.51.100.9")
    principal = await _resolve(token, account)
    [listed] = await auth_api.list_my_sessions(user=principal)
    assert listed.id == jti
    assert listed.last_ip == "198.51.100.9"
    assert listed.last_device == "Chrome on macOS"
    assert listed.last_renewed_at is not None


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "renewing_ua",
    ["Mozilla/5.0 (Windows NT 10.0) Firefox/121.0", "curl/8.4.0", None],
)
async def test_renewal_from_another_client_is_refused(fake_redis, policy, renewing_ua):
    account = _account()
    token, _ = await _sign_in(account)
    with pytest.raises(HTTPException) as exc:
        await _renew(token, account, user_agent=renewing_ua)
    assert _refusal(exc) == "client_changed"
    # Not ended: the token lives out its own exp, as a copied token always did.
    assert (await _resolve(token, account)).id == account.id


@pytest.mark.asyncio
async def test_a_client_that_sends_no_user_agent_matches_itself(fake_redis, policy):
    account = _account()
    token, _ = await _sign_in(account, user_agent=None)
    assert (await _renew(token, account, user_agent=None)).access_token


@pytest.mark.asyncio
async def test_a_session_recorded_without_a_client_digest_is_not_renewed(fake_redis, policy):
    """A session tracked before the digest was recorded cannot prove its client;
    it lives out its token, as every session did before renewal existed. Its
    own reason, so the trail does not read it as a replay."""
    from app.redis import track_session

    account = _account()
    token, jti = create_access_token_with_jti(
        account.id, ORG_ID, membership_id=account.home_membership.id
    )
    await track_session(account.id, jti, ttl_seconds=IDLE, max_sessions=5)
    with pytest.raises(HTTPException) as exc:
        await _renew(token, account)
    assert _refusal(exc) == "client_unverifiable"


@pytest.mark.asyncio
async def test_a_browser_updating_itself_keeps_renewing(fake_redis, policy):
    """The digest covers the client class (browser family, OS / device class),
    not the version: an auto-update mid-session must not sign anyone out."""
    account = _account()
    token, _ = await _sign_in(account)
    updated = UA.replace("Chrome/120.0", "Chrome/131.0.6778.86")
    assert (await _renew(token, account, user_agent=updated)).access_token


def test_the_client_digest_is_keyed_by_a_derived_key():
    """HMAC(HMAC(secret, "session-ua"), label): the secret keys only its own
    derivation, and neither the raw UA nor the label is recoverable."""
    import hashlib
    import hmac

    from app.services.session_management import user_agent_digest

    key = hmac.new(settings.secret_key.encode(), b"session-ua", hashlib.sha256).digest()
    expected = hmac.new(key, b"Chrome on macOS", hashlib.sha256).hexdigest()[:32]
    assert user_agent_digest(UA) == expected
    assert user_agent_digest(None) == user_agent_digest("")
    assert user_agent_digest(UA) != user_agent_digest("Mozilla/5.0 (Windows NT 10.0) Firefox/121")


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "setup,reason",
    [("client", "client_changed"), ("sso", "sso_sign_in_unavailable")],
)
async def test_a_refused_renewal_is_audited(fake_redis, policy, monkeypatch, setup, reason):
    rows: list[dict] = []

    async def _capture(**kwargs):
        rows.append(kwargs)

    monkeypatch.setattr(auth_api, "dispatch_auth_audit", _capture)
    account = _account()
    if setup == "client":
        token, _ = await _sign_in(account)
        renewing_ua = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) Firefox/121.0"
    else:
        token, _ = await _sign_in(account, method="sso:okta")
        policy.sso_available = False
        renewing_ua = UA
    with pytest.raises(HTTPException) as exc:
        await _renew(token, account, user_agent=renewing_ua, ip="198.51.100.66")
    assert _refusal(exc) == reason

    [row] = rows
    assert row["action"] == "auth.session.renewal_refused"
    assert row["actor_id"] == account.id
    assert row["details"]["reason"] == reason
    assert row["details"]["ip"] == "198.51.100.66"
    assert row["details"]["device"] in {"Firefox on Windows", "Chrome on macOS"}
    assert token not in repr(row) and renewing_ua not in repr(row)


@pytest.mark.asyncio
async def test_a_replaying_client_cannot_spend_the_owners_budget(fake_redis, policy):
    """A copied token looping from another client is metered on its own IP and
    refused; the owner's per-account budget is untouched, so the owner keeps
    renewing (and the session does not end because a thief was noisy)."""
    from app.services.rate_limit import RateLimitExceeded

    account = _account()
    token, _ = await _sign_in(account)
    thief_ua = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) Firefox/121.0"
    with patch.object(settings, "rate_limit_enabled", True):
        for _ in range(auth_api.SESSION_RENEW_REFUSED_RATE_LIMIT_PER_MINUTE):
            with pytest.raises(HTTPException) as exc:
                await _renew(token, account, user_agent=thief_ua, ip="198.51.100.66")
            assert exc.value.status_code == 403
        with pytest.raises(RateLimitExceeded):
            await _renew(token, account, user_agent=thief_ua, ip="198.51.100.66")
        # The owner, on its own client, still has its whole budget.
        for _ in range(auth_api.SESSION_RENEW_RATE_LIMIT_PER_MINUTE):
            assert (await _renew(token, account)).access_token


# ---------------------------------------------------------------------------
# Throttle (L1)
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_renewal_is_throttled_per_account(fake_redis, policy, monkeypatch):
    calls: list[dict] = []

    async def _capture(endpoint, request=None, **kwargs):
        calls.append({"endpoint": endpoint, **kwargs})

    monkeypatch.setattr(auth_api, "check_rate_limit", _capture)
    account = _account()
    token, _ = await _sign_in(account)
    await _renew(token, account)
    # Only the account budget is charged for the session's own client.
    assert calls == [
        {
            "endpoint": "auth_session_renew",
            "limit": auth_api.SESSION_RENEW_RATE_LIMIT_PER_MINUTE,
            "window_seconds": 60,
            # The account in the session's workspace.
            "subject": f"{account.id}:{account.workspace_id}",
        }
    ]
    assert auth_api.SESSION_RENEW_RATE_LIMIT_PER_MINUTE == 12


@pytest.mark.asyncio
async def test_the_thirteenth_renewal_in_a_minute_is_refused(fake_redis, policy):
    from app.services.rate_limit import RateLimitExceeded

    account = _account()
    token, _ = await _sign_in(account)
    with patch.object(settings, "rate_limit_enabled", True):
        for _ in range(auth_api.SESSION_RENEW_RATE_LIMIT_PER_MINUTE):
            await _renew(token, account)
        with pytest.raises(RateLimitExceeded):
            await _renew(token, account)


# ---------------------------------------------------------------------------
# A lowered limit bites at the next renewal (L3)
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_a_lowered_absolute_limit_applies_at_the_next_renewal(fake_redis, policy):
    account = _account()
    token, _ = await _sign_in(account)
    signed_in = int(fake_redis.zsets[f"active_jtis:{account.id}"][0][0])
    assert jwt_hs256.decode(token)["sxp"] >= signed_in + 12 * 3600 - 1

    with patch.object(settings, "session_absolute_max_minutes", 60):
        res = await _renew(token, account)
    assert jwt_hs256.decode(res.access_token)["sxp"] == signed_in + 3600


@pytest.mark.asyncio
async def test_a_lowered_limit_already_passed_ends_the_session(fake_redis, policy):
    account = _account()
    token, _ = await _sign_in(account)
    key = f"active_jtis:{account.id}"
    score, member = fake_redis.zsets[key][0]
    fake_redis.zsets[key][0] = (score - 2 * 3600, member)  # signed in two hours ago
    with patch.object(settings, "session_absolute_max_minutes", 60):
        with pytest.raises(HTTPException) as exc:
            await _renew(token, account)
    assert exc.value.status_code == 401


@pytest.mark.asyncio
async def test_raising_the_limit_moves_no_deadline(fake_redis, policy):
    account = _account()
    token, _ = await _sign_in(account)
    before = jwt_hs256.decode(token)["sxp"]
    with patch.object(settings, "session_absolute_max_minutes", 24 * 60):
        res = await _renew(token, account)
    assert jwt_hs256.decode(res.access_token)["sxp"] == before


# ---------------------------------------------------------------------------
# exp never passes sxp, on any minting path (L5)
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("method", [None, "password", "password+mfa:totp", "sso:okta", "saml:x"])
@pytest.mark.parametrize("deadline_offset", [None, -60, 0, 1, 60, IDLE - 1, IDLE, IDLE + 1, 86400])
@pytest.mark.parametrize("idle_minutes", [1, 30, 24 * 60])
def test_every_minted_access_token_expires_by_its_session_deadline(
    method, deadline_offset, idle_minutes
):
    now = int(time.time())
    with patch.object(settings, "access_token_expire_minutes", idle_minutes):
        token, _ = create_access_token_with_jti(
            uuid.uuid4(),
            ORG_ID,
            membership_id=uuid.uuid4(),
            method=method,
            issued_at=now,
            session_expires_at=None if deadline_offset is None else now + deadline_offset,
        )
    # Read without verifying: a token already past its exp would not decode.
    payload = token.split(".")[1]
    claims = json.loads(base64.urlsafe_b64decode(payload + "=" * (-len(payload) % 4)))
    assert claims["typ"] == "user"
    assert claims["exp"] <= claims["sxp"]
    assert claims["exp"] <= claims["rat"] + idle_minutes * 60


def test_create_access_token_with_jti_is_the_only_employee_token_minter():
    """A second place minting `typ=user` tokens could skip the `sxp` cap; the
    drift guard above only covers this one."""
    import pathlib
    import re

    app_dir = pathlib.Path(__file__).resolve().parents[1] / "app"
    pattern = re.compile(r"""["']typ["']\s*:\s*["']user["']""")
    minters = sorted(
        str(src_file.relative_to(app_dir))
        for src_file in app_dir.rglob("*.py")
        if pattern.search(src_file.read_text(encoding="utf-8"))
    )
    assert minters == ["api/deps.py"]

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

import json
import time
import uuid
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import httpx
import pytest
from fastapi import HTTPException

from app.api import auth as auth_api
from app.api.deps import create_access_token_with_jti, get_authenticated_user, get_current_user
from app.config import settings
from app.utils import jwt_hs256
from tests.test_session_management import FakeRedis

# Logout writes an auth audit row through its own sessions (tests/conftest.py).
pytestmark = pytest.mark.usefixtures("no_auth_audit_write")

ORG_ID = uuid.uuid4()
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
    state = SimpleNamespace(sso_only=False, org_settings={}, passkeys=[])

    async def _load_org(db, org_id):
        return SimpleNamespace(id=org_id, settings=state.org_settings)

    async def _entitlements(db, org):
        return {}

    async def _passkeys(db, user_id):
        return state.passkeys

    monkeypatch.setattr(auth_api, "_load_user_org", _load_org)
    monkeypatch.setattr(auth_api, "_sso_only_entitlements", _entitlements)
    monkeypatch.setattr(auth_api, "_org_closes_password_sign_in", lambda org, ent: state.sso_only)
    monkeypatch.setattr(auth_api, "_user_passkeys", _passkeys)
    return state


def _account(**overrides):
    values = dict(
        id=uuid.uuid4(),
        organization_id=ORG_ID,
        is_active=True,
        roles=[],
        mfa_enabled=False,
        legal_current_acceptances=99,
    )
    values.update(overrides)
    return SimpleNamespace(**values)


def _db_returning(account):
    result = MagicMock()
    result.scalar_one_or_none = MagicMock(return_value=account)
    db = AsyncMock()
    db.execute = AsyncMock(return_value=result)
    return db


async def _sign_in(account, *, method="password+mfa:totp", **mint):
    """Mint a sign-in token for ``account`` and track it, as login does."""
    from app.services.session_management import register_session

    token, jti = create_access_token_with_jti(account.id, account.organization_id, **mint)
    await register_session(account.id, jti, method=method)
    return token, jti


async def _resolve(token, account):
    """The real access-token resolver, as every employee route runs it."""
    return await get_authenticated_user(authorization=f"Bearer {token}", db=_db_returning(account))


async def _renew(token, account):
    principal = await _resolve(token, account)
    return await auth_api.renew_session(user=principal, db=_db_returning(account))


# ---------------------------------------------------------------------------
# The token a sign-in mints
# ---------------------------------------------------------------------------


def test_sign_in_token_carries_its_session_deadline():
    before = int(time.time())
    token, jti = create_access_token_with_jti(uuid.uuid4(), ORG_ID)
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
        uuid.uuid4(), ORG_ID, jti="j", session_expires_at=now + 60, issued_at=now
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
async def test_a_legacy_token_takes_its_deadline_from_sign_in(fake_redis, policy):
    """A token minted before `sxp` existed renews too, under sign-in + the
    current absolute limit — and the renewed token carries the claim."""
    from app.redis import track_session

    account = _account()
    jti = str(uuid.uuid4())
    await track_session(account.id, jti, ttl_seconds=IDLE, max_sessions=5)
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
    """Portal sessions are not renewable (decisions §681): a `typ=vendor` token
    never resolves through the employee resolver the route depends on."""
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
        result = MagicMock()
        result.scalar_one_or_none = MagicMock(return_value=SimpleNamespace(id=org_id))
        db = AsyncMock()
        db.execute = AsyncMock(return_value=result)
        return db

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
            res = await c.post("/api/auth/session/renew")
    finally:
        app.dependency_overrides.clear()
    assert res.status_code == 200
    body = res.json()
    assert jwt_hs256.decode(body["access_token"])["jti"] == jti
    assert set(body) == {"access_token", "token_type", "expires_at", "session_expires_at"}

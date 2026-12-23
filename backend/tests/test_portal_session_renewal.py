"""Supplier-portal session renewal (`POST /api/portal/auth/session/renew`,
`docs/decisions.md` §780 — the portal twin of §681's employee renewal).

A portal session renews on the employee rules, through the same
`session_management` helpers: the same JTI re-minted for one more idle window,
never past the absolute deadline (`sxp`) fixed at sign-in, from the session's
own client only, and never more than a portal sign-in would grant now. These
tests pin:

  - the sign-in token carries `rat` / `sxp`, and a renewal keeps `sub`, `ven`,
    `typ`, `jti` and `sxp` (widens nothing) while moving `exp`;
  - a renewal straight after sign-in (well before the keeper's own
    renew-after point, `rat` + 5 min) is still bounded by the same rules;
  - a session past its deadline, logged out or untracked is not renewed, and
    the portal logout blocklists to the deadline, so no renewed token of the
    session outlives it;
  - a password-only session stops renewing once the supplier has a second
    factor; a session that completed it renews;
  - an employee token never reaches the portal renew, and a vendor token never
    reaches the employee one.

DB-free: the real `get_authenticated_vendor_user` runs against a mock tenant
session returning a stub supplier, and every Redis structure lives in the
in-memory `FakeRedis` shared with `test_session_management.py`.
"""

from __future__ import annotations

import json
import time
import uuid
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fastapi import HTTPException

from app.api import portal_auth
from app.api.deps import create_access_token_with_jti, create_vendor_access_token
from app.api.portal_deps import get_authenticated_vendor_user
from app.config import settings
from app.utils import jwt_hs256
from tests.test_session_management import FakeRedis

pytestmark = pytest.mark.usefixtures("no_auth_audit_write")

ORG_ID = uuid.uuid4()
UA = "Mozilla/5.0 (Macintosh; Intel Mac OS X 14_0) AppleWebKit/537.36 Chrome/120.0 Safari/537.36"
OTHER_UA = "Mozilla/5.0 (X11; Linux x86_64; rv:120.0) Gecko/20100101 Firefox/120.0"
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
def audits(monkeypatch):
    rows: list[dict] = []

    async def _capture(**kwargs):
        rows.append(kwargs)

    monkeypatch.setattr(portal_auth, "dispatch_auth_audit", _capture)
    return rows


def _supplier(**overrides):
    values = dict(
        id=uuid.uuid4(),
        vendor_id=uuid.uuid4(),
        organization_id=ORG_ID,
        is_active=True,
        must_change_password=False,
        mfa_enabled=False,
        mfa_secret=None,
    )
    values.update(overrides)
    return SimpleNamespace(**values)


def _tenant():
    return SimpleNamespace(id=ORG_ID)


def _db(vu):
    result = MagicMock()
    result.scalar_one_or_none = MagicMock(return_value=vu)
    db = AsyncMock()
    db.execute = AsyncMock(return_value=result)
    return db


def _request(user_agent=UA, ip=IP):
    from starlette.requests import Request

    headers = [(b"user-agent", user_agent.encode())] if user_agent is not None else []
    return Request(
        {"type": "http", "method": "POST", "path": "/", "headers": headers, "client": (ip, 1)}
    )


async def _sign_in(vu, *, method="password", user_agent=UA):
    """Sign in exactly as `portal_login` / the MFA challenge do."""
    res = await portal_auth._mint_portal_session(vu, _request(user_agent), method=method)
    return res.access_token, jwt_hs256.decode(res.access_token)["jti"]


async def _resolve(token, vu):
    """The real portal resolver every `/portal/auth` route runs."""
    return await get_authenticated_vendor_user(
        authorization=f"Bearer {token}", tenant=_tenant(), db=_db(vu)
    )


async def _renew(token, vu, *, user_agent=UA):
    principal = await _resolve(token, vu)
    return await portal_auth.portal_renew_session(
        request=_request(user_agent), vu=principal, tenant=_tenant()
    )


def _refusal(exc: pytest.ExceptionInfo) -> str:
    assert exc.value.status_code == 403
    assert exc.value.detail["code"] == "session_renewal_refused"
    return exc.value.detail["params"]["reason"]


# ---------------------------------------------------------------------------
# The token a portal sign-in mints
# ---------------------------------------------------------------------------


def test_vendor_sign_in_token_carries_rat_and_sxp():
    before = int(time.time())
    token = create_vendor_access_token(uuid.uuid4(), uuid.uuid4())
    claims = jwt_hs256.decode(token)
    assert claims["typ"] == "vendor"
    assert claims["rat"] >= before
    assert claims["exp"] == claims["rat"] + IDLE
    # The general limit: the portal has no SSO.
    assert claims["sxp"] == claims["rat"] + settings.session_absolute_max_minutes * 60


def test_a_vendor_token_never_outlives_its_session_deadline():
    now = int(time.time())
    token = create_vendor_access_token(
        uuid.uuid4(), uuid.uuid4(), jti="j", session_expires_at=now + 60, issued_at=now
    )
    claims = jwt_hs256.decode(token)
    assert claims["exp"] == now + 60 == claims["sxp"]


# ---------------------------------------------------------------------------
# Renewal extends the same session, and widens nothing
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_portal_renewal_extends_the_same_session(fake_redis, audits):
    vu = _supplier()
    token, jti = await _sign_in(vu)
    old = jwt_hs256.decode(token)
    res = await _renew(token, vu)
    new = jwt_hs256.decode(res.access_token)

    # Same supplier, same vendor, same type, same session, same deadline.
    for claim in ("sub", "ven", "typ", "jti", "sxp"):
        assert new[claim] == old[claim], claim
    assert new["jti"] == jti
    assert set(new) == set(old), "a renewal adds no claim"
    assert new["exp"] >= old["exp"]
    assert new["exp"] == min(new["rat"] + IDLE, new["sxp"])
    assert int(res.expires_at.timestamp()) == new["exp"]
    assert int(res.session_expires_at.timestamp()) == new["sxp"]
    # The renewed token authenticates on the portal, under this tenant.
    principal = await _resolve(res.access_token, vu)
    assert principal.session_jti == jti
    assert [a["action"] for a in audits] == ["portal.session.renewed"]
    assert audits[0]["organization_id"] == ORG_ID
    assert UA not in repr(audits) and res.access_token not in repr(audits)


@pytest.mark.asyncio
async def test_renewal_before_the_renew_after_point_stays_within_the_rules(fake_redis, audits):
    """A renewal straight after sign-in — before `rat` + the keeper's renew-after
    point is reached — is bounded exactly like a later one: same session, same
    deadline, one idle window from now. Nothing about an early call widens it."""
    vu = _supplier()
    token, jti = await _sign_in(vu)
    old = jwt_hs256.decode(token)
    res = await _renew(token, vu)
    new = jwt_hs256.decode(res.access_token)
    assert new["jti"] == jti and new["sxp"] == old["sxp"]
    assert new["rat"] >= old["rat"]
    assert new["exp"] <= new["rat"] + IDLE


@pytest.mark.asyncio
async def test_portal_renewal_never_passes_the_absolute_deadline(fake_redis, audits):
    vu = _supplier()
    token, jti = await _sign_in(vu)
    deadline = int(time.time()) + 90
    record = json.loads(fake_redis.hashes[f"session_meta:{vu.id}"][jti])
    record["sxp"] = str(deadline)
    fake_redis.hashes[f"session_meta:{vu.id}"][jti] = json.dumps(record).encode()

    res = await _renew(token, vu)
    claims = jwt_hs256.decode(res.access_token)
    assert claims["exp"] == deadline == claims["sxp"]


@pytest.mark.asyncio
async def test_portal_renewal_is_refused_past_sxp(fake_redis, audits):
    vu = _supplier()
    token, jti = await _sign_in(vu)
    record = json.loads(fake_redis.hashes[f"session_meta:{vu.id}"][jti])
    record["sxp"] = str(int(time.time()) - 1)
    fake_redis.hashes[f"session_meta:{vu.id}"][jti] = json.dumps(record).encode()

    with pytest.raises(HTTPException) as exc:
        await _renew(token, vu)
    assert exc.value.status_code == 401


@pytest.mark.asyncio
async def test_a_token_whose_own_sxp_has_passed_is_not_renewed(fake_redis, audits):
    """The token's own `sxp` binds too: the earlier deadline wins."""
    vu = _supplier()
    token, jti = await _sign_in(vu)
    now = int(time.time())
    # Same session, but a token whose claims put the deadline in the past
    # (still inside its `exp` — signed with the real key, as a stolen one is).
    stale = jwt_hs256.encode({**jwt_hs256.decode(token), "sxp": now - 1, "exp": now + 60})
    with pytest.raises(HTTPException) as exc:
        await _renew(stale, vu)
    assert exc.value.status_code == 401


@pytest.mark.asyncio
async def test_a_token_minted_before_sxp_renews_to_the_recorded_deadline(fake_redis, audits):
    """A vendor token from before the claims existed renews, as on the employee route.

    The deadline comes from the session recorded at sign-in, so the renewed
    token gains an `sxp` no later than a sign-in would have granted, and the
    supplier active across the deploy is not signed out mid-form.
    """
    vu = _supplier()
    token, jti = await _sign_in(vu)
    recorded_sxp = jwt_hs256.decode(token)["sxp"]
    legacy = jwt_hs256.encode(
        {
            "sub": str(vu.id),
            "ven": str(vu.vendor_id),
            "typ": "vendor",
            "jti": jti,
            "exp": int(time.time()) + 60,
        }
    )
    res = await _renew(legacy, vu)
    new = jwt_hs256.decode(res.access_token)
    assert new["jti"] == jti
    assert new["sxp"] == recorded_sxp
    assert new["exp"] <= new["sxp"]


@pytest.mark.asyncio
async def test_a_token_naming_another_vendor_is_not_renewed(fake_redis, audits):
    vu = _supplier()
    token, _ = await _sign_in(vu)
    other = jwt_hs256.encode({**jwt_hs256.decode(token), "ven": str(uuid.uuid4())})
    with pytest.raises(HTTPException) as exc:
        await _renew(other, vu)
    assert exc.value.status_code == 401


@pytest.mark.asyncio
async def test_portal_renewal_from_another_client_is_refused(fake_redis, audits):
    vu = _supplier()
    token, _ = await _sign_in(vu)
    with pytest.raises(HTTPException) as exc:
        await _renew(token, vu, user_agent=OTHER_UA)
    assert _refusal(exc) == "client_changed"
    assert [a["action"] for a in audits] == ["portal.session.renewal_refused"]


# ---------------------------------------------------------------------------
# Everything that ended a session still ends it
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_no_portal_renewal_after_logout_and_the_block_lasts_to_sxp(fake_redis, audits):
    vu = _supplier()
    token, jti = await _sign_in(vu)
    renewed = (await _renew(token, vu)).access_token
    await portal_auth.portal_logout(authorization=f"Bearer {token}")

    # The renewed token shares the JTI, so it is refused too…
    with pytest.raises(HTTPException) as exc:
        await _resolve(renewed, vu)
    assert exc.value.status_code == 401
    # …and the blocklist entry lasts to the session's deadline, not the
    # presented token's `exp`, so no renewed token outlives the logout.
    deadline = jwt_hs256.decode(token)["sxp"]
    assert fake_redis.ttls[f"token:blocked:{jti}"] >= deadline - int(time.time()) - 1


@pytest.mark.asyncio
async def test_an_untracked_portal_session_is_not_renewed(fake_redis, audits):
    vu = _supplier()
    token = create_vendor_access_token(vu.id, vu.vendor_id)  # never registered
    with pytest.raises(HTTPException) as exc:
        await _renew(token, vu)
    assert exc.value.status_code == 401


# ---------------------------------------------------------------------------
# No more than a sign-in would grant now (§681's second-factor rule)
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
@pytest.mark.parametrize("method", ["password", None, "something-new"])
async def test_password_only_portal_session_stops_once_the_supplier_has_a_factor(
    fake_redis, audits, method
):
    """A sign-in by this supplier would now be asked for a second factor, so a
    session that never completed one is not extended. An unrecorded or unknown
    method reads as a bare password (fail closed)."""
    vu = _supplier()
    token, _ = await _sign_in(vu, method=method or "password")
    if method != "password":
        jti = jwt_hs256.decode(token)["jti"]
        record = json.loads(fake_redis.hashes[f"session_meta:{vu.id}"][jti])
        if method is None:
            record.pop("method", None)
            record.pop("m", None)
        else:
            for key in ("method", "m"):
                if key in record:
                    record[key] = method
        fake_redis.hashes[f"session_meta:{vu.id}"][jti] = json.dumps(record).encode()
    vu.mfa_enabled, vu.mfa_secret = True, "SECRETSEED"
    with patch.object(settings, "mfa_enabled", True):
        with pytest.raises(HTTPException) as exc:
            await _renew(token, vu)
    assert _refusal(exc) == "second_factor_required"
    assert audits[-1]["action"] == "portal.session.renewal_refused"
    assert audits[-1]["details"]["reason"] == "second_factor_required"


@pytest.mark.asyncio
async def test_a_portal_session_that_completed_its_factor_renews(fake_redis, audits):
    vu = _supplier(mfa_enabled=True, mfa_secret="SECRETSEED")
    token, _ = await _sign_in(vu, method="mfa")
    with patch.object(settings, "mfa_enabled", True):
        assert (await _renew(token, vu)).access_token


@pytest.mark.asyncio
async def test_password_session_renews_while_mfa_is_switched_off(fake_redis, audits):
    """Mirrors `portal_login`: with the platform switch off a sign-in asks for
    no factor, so neither does a renewal."""
    vu = _supplier(mfa_enabled=True, mfa_secret="SECRETSEED")
    token, _ = await _sign_in(vu)
    with patch.object(settings, "mfa_enabled", False):
        assert (await _renew(token, vu)).access_token


# ---------------------------------------------------------------------------
# Cross-type refusal, both directions
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_an_employee_token_cannot_renew_on_the_portal(fake_redis, audits):
    from app.services.session_management import register_session

    staff_user_id = uuid.uuid4()
    token, jti = create_access_token_with_jti(staff_user_id, ORG_ID, membership_id=uuid.uuid4())
    await register_session(
        staff_user_id, jti, method="password", user_agent=UA, organization_id=ORG_ID
    )
    with pytest.raises(HTTPException) as exc:
        await _resolve(token, _supplier(id=staff_user_id))
    assert exc.value.status_code == 401
    assert audits == []


@pytest.mark.asyncio
async def test_a_vendor_token_cannot_renew_on_the_employee_route(fake_redis, audits):
    from app.api.deps import get_authenticated_user

    vu = _supplier()
    token, _ = await _sign_in(vu)
    with pytest.raises(HTTPException) as exc:
        await get_authenticated_user(authorization=f"Bearer {token}", db=_db(vu))
    assert exc.value.status_code == 401


def test_the_portal_renew_route_is_mounted_behind_the_vendor_resolver():
    """The route resolves its caller only through `get_current_vendor_user`
    (Privacy gate + `typ=vendor` + tenant binding), never the employee one."""
    from fastapi.routing import APIRoute, iter_route_contexts

    from app.api.deps import get_authenticated_user
    from app.api.portal_deps import get_current_vendor_user
    from app.main import app

    [route] = [
        ctx.route
        for ctx in iter_route_contexts(app.routes)
        if isinstance(ctx.route, APIRoute)
        and ctx.path == "/api/portal/auth/session/renew"
        and "POST" in (ctx.methods or ())
    ]
    seen, stack = set(), list(route.dependant.dependencies)
    while stack:
        dep = stack.pop()
        seen.add(dep.call)
        stack.extend(dep.dependencies)
    assert get_current_vendor_user in seen
    assert get_authenticated_user not in seen

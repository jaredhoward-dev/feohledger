"""Sessions with real records, for tests of what a session may do by how it
signed in.

The harness's own tokens (``realdb.client(role=...)``) are not tracked: no
session record says how they signed in, which the account-level rules read as
"not the account's own proof". A test about those rules signs in for real
(:func:`password_session`) or records the session the way the SSO callback
does (:func:`idp_session`).
"""

from __future__ import annotations

import uuid

from sqlalchemy import select

#: The password every harness account is seeded with (``tests/conftest.py``).
PASSWORD = "Passw0rd!xyz"


def install_session_store(monkeypatch):
    """The session store's zset + hash stand-in, so sign-in can register a
    session and the routes can read its record back. Call it from a fixture."""
    from tests.test_session_management import FakeRedis

    fake = FakeRedis()

    async def _get_redis():
        return fake

    monkeypatch.setattr("app.redis.get_redis", _get_redis)
    return fake


async def password_session(realdb, key: str, email: str) -> str:
    """A password sign-in on workspace ``key``'s own page; the access token."""
    async with realdb.client(key=key, role=None) as c:
        r = await c.post("/api/auth/login", json={"email": email, "password": PASSWORD})
        assert r.status_code == 200, r.text
        return r.json()["access_token"]


async def membership_id(realdb, key: str, user_id: uuid.UUID) -> uuid.UUID:
    from app.models.membership import Membership

    async with realdb.control_sessionmaker()() as s:
        return (
            await s.execute(
                select(Membership.id).where(
                    Membership.user_id == user_id,
                    Membership.organization_id == realdb.info(key).org_id,
                )
            )
        ).scalar_one()


async def idp_session(
    realdb, key: str, user_id: uuid.UUID, *, method: str = "sso:okta", membership=None
) -> str:
    """A session in workspace ``key`` recorded as established by that
    workspace's identity provider, exactly as the SSO callback records it."""
    from app.api.deps import create_access_token_with_jti
    from app.services.session_management import register_session

    org_id = realdb.info(key).org_id
    membership = membership or await membership_id(realdb, key, user_id)
    token, jti = create_access_token_with_jti(
        user_id, org_id, membership_id=membership, method=method
    )
    await register_session(user_id, jti, method=method, organization_id=org_id)
    return token


def client_with(realdb, key: str, token: str):
    """A client on workspace ``key``'s host carrying ``token``."""
    c = realdb.client(key=key, role=None)
    c.headers["Authorization"] = f"Bearer {token}"
    return c

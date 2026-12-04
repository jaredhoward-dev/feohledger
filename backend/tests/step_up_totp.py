"""A real TOTP factor on a seeded admin, for the sensitive step-up route tests.

`require_sensitive_step_up` (`api/auth.py`) is skipped while the MFA master
switch is off, which is the harness default. A route test that wants the gate
live switches it on (local dev, so not the deployed fail-closed branch) and puts
a real TOTP secret on the tenant's admin, restoring both afterwards: the
control-plane database outlives the test.

The seed is stored sealed, as the real column holds it (decisions §665): a
plaintext seed no longer opens, and the step-up answers `mfa_unavailable`.

A fresh secret per use, so a code one test consumed (codes are single-use,
claimed in Redis by `mfa.verify_totp`) can never collide with another test's.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

import pyotp

from app.api import auth as auth_api
from app.models.user import User
from tests.sealed_fakes import sealed_user_seed


@asynccontextmanager
async def admin_totp(realdb, monkeypatch, key: str = "a") -> AsyncIterator[pyotp.TOTP]:
    """Yield the TOTP generator for tenant `key`'s admin, MFA switched on."""
    monkeypatch.setattr(auth_api.settings, "mfa_enabled", True)
    monkeypatch.setattr(auth_api.settings, "environment", "development")
    secret = pyotp.random_base32()
    mk = realdb.control_sessionmaker()
    admin_id = realdb.info(key).users["admin"]
    async with mk() as s:
        u = await s.get(User, admin_id)
        saved = (u.mfa_enabled, u.mfa_secret)
        u.mfa_enabled, u.mfa_secret = True, sealed_user_seed(admin_id, secret)
        await s.commit()
    try:
        yield pyotp.TOTP(secret)
    finally:
        async with mk() as s:
            u = await s.get(User, admin_id)
            u.mfa_enabled, u.mfa_secret = saved
            await s.commit()

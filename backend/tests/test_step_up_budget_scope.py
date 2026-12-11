"""The step-up budget is spent per account AND workspace (#614).

Every re-proof a signed-in session is asked for (the current password on a
password change, a second factor on a factor change or a sensitive action)
draws on one small budget, `api/auth._throttle_step_up`. A session acts in
one workspace, so the budget is that workspace's: a session in workspace A
that uses it up leaves the same person's session in B its own attempts.

The sign-in failure budgets stay per account (`tests/test_auth_throttle.py`):
they are spent before a session exists, against the account's one password
and one second factor.
"""

from __future__ import annotations

import pytest

from tests._session_records import (
    client_with,
    idp_session,
    install_session_store,
    password_session,
)
from tests._two_workspace import two_workspace_account

pytestmark = pytest.mark.asyncio

WRONG = {"current_password": "not-the-password", "new_password": "An0ther!Passw0rd"}


@pytest.fixture
def session_redis(monkeypatch):
    return install_session_store(monkeypatch)


@pytest.fixture
def limiter_on(monkeypatch):
    from app.config import settings

    monkeypatch.setattr(settings, "rate_limit_enabled", True)


async def test_one_workspaces_session_cannot_spend_the_budget_of_another(
    realdb, session_redis, limiter_on
):
    from app.api.auth import STEP_UP_RATE_LIMIT_PER_MINUTE

    async with two_workspace_account(realdb) as account:
        a_token = await idp_session(realdb, "a", account.user_id, membership=account.membership_a)
        b_token = await password_session(realdb, "b", account.email)
        async with client_with(realdb, "a", a_token) as a:
            for _ in range(STEP_UP_RATE_LIMIT_PER_MINUTE):
                r = await a.post("/api/auth/change-password", json=WRONG)
                assert r.status_code == 400, r.text
                assert r.json() == {"detail": "Current password is incorrect"}
            spent = await a.post("/api/auth/change-password", json=WRONG)
            assert spent.status_code == 429, spent.text
            assert spent.json()["detail"]["code"] == "rate_limited"
        # The person's own session in the other workspace still has all of
        # its attempts: the first is judged on the password, not the budget.
        async with client_with(realdb, "b", b_token) as b:
            for _ in range(STEP_UP_RATE_LIMIT_PER_MINUTE):
                r = await b.post("/api/auth/change-password", json=WRONG)
                assert r.status_code == 400, r.text
                assert r.json() == {"detail": "Current password is incorrect"}
            assert (await b.post("/api/auth/change-password", json=WRONG)).status_code == 429
        # And a's is still spent: the two never merged.
        async with client_with(realdb, "a", a_token) as a:
            assert (await a.post("/api/auth/change-password", json=WRONG)).status_code == 429


async def test_the_passkey_challenge_brake_is_per_workspace_too(
    realdb, session_redis, limiter_on, monkeypatch
):
    from app.config import settings

    monkeypatch.setattr(settings, "mfa_enabled", True)
    body = {"operation": "passkey_register"}
    async with two_workspace_account(realdb) as account:
        a_token = await idp_session(realdb, "a", account.user_id, membership=account.membership_a)
        b_token = await idp_session(realdb, "b", account.user_id, membership=account.membership_b)
        async with client_with(realdb, "a", a_token) as a:
            for _ in range(10):
                r = await a.post("/api/auth/mfa/step-up/passkey", json=body)
                assert r.status_code == 400, r.text
            assert (await a.post("/api/auth/mfa/step-up/passkey", json=body)).status_code == 429
        async with client_with(realdb, "b", b_token) as b:
            r = await b.post("/api/auth/mfa/step-up/passkey", json=body)
            assert r.status_code == 400, r.text
            assert r.json()["detail"]["code"] == "passkey_not_registered"


async def test_the_acceptance_budget_is_per_workspace_too(realdb, session_redis, limiter_on):
    """`POST /auth/legal-acceptance` is capped per signed-in account; that cap
    is the workspace's as well."""
    from app.api.auth import LEGAL_ACCEPTANCE_RATE_LIMIT_PER_MINUTE

    stale = {"accepted_terms_version": "0000-00-00", "accepted_privacy_version": "0000-00-00"}
    async with two_workspace_account(realdb) as account:
        a_token = await idp_session(realdb, "a", account.user_id, membership=account.membership_a)
        b_token = await password_session(realdb, "b", account.email)
        async with client_with(realdb, "a", a_token) as a:
            for _ in range(LEGAL_ACCEPTANCE_RATE_LIMIT_PER_MINUTE):
                r = await a.post("/api/auth/legal-acceptance", json=stale)
                assert r.status_code == 422, r.text
            assert (await a.post("/api/auth/legal-acceptance", json=stale)).status_code == 429
        async with client_with(realdb, "b", b_token) as b:
            r = await b.post("/api/auth/legal-acceptance", json=stale)
            assert r.status_code == 422, r.text
            assert r.json()["detail"]["code"] == "legal_acceptance_required"

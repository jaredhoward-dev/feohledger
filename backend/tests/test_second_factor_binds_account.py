# ruff: noqa: F811 -- shared fixtures imported from test_membership_sessions
"""A workspace's second-factor requirement applies to the account wherever it
signs in (#614, ``docs/decisions.md`` §768).

The fixture is the one at the centre of #614's test plan
(``tests/test_membership_sessions.py``): ONE account that is a clerk in its
home workspace ``a`` and an admin in ``b``. Here ``b`` requires a second
factor of its members and ``a`` does not, and the account has none yet.
Sessions are real: each signs in through the routes, so the session record
says how.

* a password sign-in on ``a``'s page is asked for the code mailed to the
  account, exactly as on ``b``'s own page;
* a password-only session cannot enrol the account's first factor, is not
  the account's own proof, and stops renewing;
* the session the mailed code opens enrols the factor, and the person then
  signs in to each workspace with it;
* a factor cannot be turned off from ``a`` while ``b`` requires one;
* ``a``'s audit trail records nothing that says another workspace asked;
* an account with one workspace is treated as it always was.
"""

from __future__ import annotations

import time
import uuid
from contextlib import asynccontextmanager
from unittest.mock import AsyncMock, patch

import pyotp
import pytest
from sqlalchemy import delete, select, update
from sqlalchemy.orm.attributes import flag_modified

from app.api import auth as auth_api
from app.config import settings
from app.models.membership import Membership
from app.models.organization import Organization
from app.models.user import User
from app.models.webauthn_credential import WebAuthnCredential
from app.models.workflow import AuditLog
from app.services import mfa as mfa_service
from app.services.account_second_factor import account_requires_second_factor
from app.services.audit_dispatch import drain_auth_audits
from tests.test_membership_sessions import (  # noqa: F401
    PASSWORD,
    _client_with,
    _idp_session,
    session_redis,
    two_workspace_clerk,
)

pytestmark = pytest.mark.asyncio

SIGN_IN_AGAIN = "mfa_enroll_sign_in_again"


def _assert_still_required(response, realdb) -> None:
    """The coded refusal of a factor's removal (decisions §906): one neutral
    sentence that names neither workspace, the same whichever requires it."""
    detail = response.json()["detail"]
    assert detail["code"] == "second_factor_still_required"
    assert detail["message"].startswith("A workspace you belong to requires")
    assert detail["params"] == {}
    for name in ("a", "b"):
        assert realdb.info(name).slug not in response.text


async def test_the_removal_refusal_is_coded_and_names_no_workspace():
    """No database: the constant both removal routes raise."""
    from app.api.auth import SECOND_FACTOR_REQUIRED_DETAIL, SECOND_FACTOR_STILL_REQUIRED

    assert SECOND_FACTOR_REQUIRED_DETAIL == {
        "code": SECOND_FACTOR_STILL_REQUIRED,
        "message": (
            "A workspace you belong to requires a second factor, so this one can't be removed."
        ),
        "params": {},
    }
    assert "organization" not in SECOND_FACTOR_REQUIRED_DETAIL["message"].lower()


@asynccontextmanager
async def _requires_a_factor(realdb, key: str):
    """Workspace ``key`` requires a second factor of its members."""
    async with realdb.control_sessionmaker()() as s:
        org = await s.get(Organization, realdb.info(key).org_id)
        saved = dict(org.settings or {})
        org.settings = {**saved, "mfa": {"required": True}}
        flag_modified(org, "settings")
        await s.commit()
    try:
        yield
    finally:
        async with realdb.control_sessionmaker()() as s:
            org = await s.get(Organization, realdb.info(key).org_id)
            org.settings = saved
            flag_modified(org, "settings")
            await s.commit()


@pytest.fixture
def mailed_codes(monkeypatch):
    """MFA on, and the codes mailed to an account kept instead of sent."""
    monkeypatch.setattr(settings, "mfa_enabled", True)
    codes: dict[uuid.UUID, str] = {}

    async def _keep(user, code):
        codes[user.id] = code

    monkeypatch.setattr(auth_api, "_send_email_otp", _keep)
    return codes


@pytest.fixture
async def no_factor(realdb, two_workspace_clerk):
    """The account starts and ends each test with no second factor."""

    async def _clear():
        async with realdb.control_sessionmaker()() as s:
            await s.execute(
                delete(WebAuthnCredential).where(
                    WebAuthnCredential.user_id == two_workspace_clerk["user_id"]
                )
            )
            await s.execute(
                update(User)
                .where(User.id == two_workspace_clerk["user_id"])
                .values(mfa_enabled=False, mfa_secret=None, mfa_enrolled_at=None)
            )
            await s.commit()

    await _clear()
    yield two_workspace_clerk
    await _clear()


async def _login(realdb, key: str, email: str, password: str = PASSWORD):
    async with realdb.client(key=key, role=None) as c:
        return await c.post("/api/auth/login", json={"email": email, "password": password})


async def _bare_session(realdb, key: str, email: str) -> str:
    """A password-only session: the sign-in answered with a token outright."""
    r = await _login(realdb, key, email)
    assert r.status_code == 200 and "access_token" in r.json(), r.text
    return r.json()["access_token"]


async def _mailed_code_session(realdb, key: str, f, codes) -> str:
    """Sign in on ``key``'s page with the password and the mailed code."""
    r = await _login(realdb, key, f["email"])
    assert r.status_code == 200, r.text
    challenge = r.json()
    assert "access_token" not in challenge
    assert challenge["methods"] == ["email"]
    async with realdb.client(key=key, role=None) as c:
        sent = await c.post(
            "/api/auth/mfa/challenge/email",
            json={"challenge_token": challenge["mfa_challenge_token"]},
        )
        assert sent.status_code == 204, sent.text
        done = await c.post(
            "/api/auth/mfa/verify",
            json={
                "challenge_token": challenge["mfa_challenge_token"],
                "method": "email",
                "code": codes[f["user_id"]],
            },
        )
    assert done.status_code == 200, done.text
    return done.json()["access_token"]


async def _unused_code(totp: pyotp.TOTP) -> str:
    """The current code, with the record that it was already used dropped: a
    code is single-use, and these tests sign in several times inside one
    thirty-second step. (`verify_totp` accepts the step either side, so a
    step that turns over before the request lands still verifies.)"""
    store = await mfa_service.get_redis()
    # The harness's in-memory stand-in; a real store would need its own way.
    assert hasattr(store, "_kv")
    for key in [k for k in store._kv if k.startswith("mfa:totp_used:")]:
        del store._kv[key]
    return totp.now()


async def _account(realdb, user_id) -> User:
    async with realdb.control_sessionmaker()() as s:
        return await s.get(User, user_id)


async def _audit_rows(realdb, key: str, action: str, user_id) -> list[dict]:
    await drain_auth_audits()
    async with realdb.sessionmaker(key)() as s:
        rows = (
            (
                await s.execute(
                    select(AuditLog)
                    .where(AuditLog.action == action, AuditLog.actor_id == user_id)
                    .order_by(AuditLog.created_at)
                )
            )
            .scalars()
            .all()
        )
    return [dict(r.details or {}) for r in rows]


# ---------------------------------------------------------------------------
# Sign-in
# ---------------------------------------------------------------------------


async def test_the_password_alone_opens_neither_workspace(
    realdb, no_factor, session_redis, mailed_codes
):
    f = no_factor
    async with _requires_a_factor(realdb, "b"):
        on_a = await _login(realdb, "a", f["email"])
        on_b = await _login(realdb, "b", f["email"])

    for r in (on_a, on_b):
        assert r.status_code == 200, r.text
        body = r.json()
        assert "access_token" not in body
        # No factor yet: the mailed code is the only way through, and the
        # person is sent to enrol once it has proved the mailbox.
        assert body["methods"] == ["email"]
        assert body["must_enroll"] is True


async def test_the_lax_workspaces_trail_does_not_say_another_workspace_asked(
    realdb, no_factor, session_redis, mailed_codes
):
    """``a`` does not require a factor. Its own row for the challenge records
    its own setting, as it would for an account challenged for a factor this
    page cannot offer."""
    f = no_factor
    before = len(await _audit_rows(realdb, "a", "auth.mfa.challenge_issued", f["user_id"]))
    async with _requires_a_factor(realdb, "b"):
        await _login(realdb, "a", f["email"])
    rows = await _audit_rows(realdb, "a", "auth.mfa.challenge_issued", f["user_id"])

    assert len(rows) == before + 1
    assert rows[-1]["must_enroll"] is False
    assert rows[-1]["methods"] == ["email"]
    assert realdb.info("b").slug not in str(rows[-1])


async def test_a_wrong_password_is_answered_as_it_always_was(
    realdb, no_factor, session_redis, mailed_codes
):
    """Nothing about the requirement is said before the password verifies."""
    f = no_factor
    async with _requires_a_factor(realdb, "b"):
        strict = await _login(realdb, "a", f["email"], "not-the-password")
    lax = await _login(realdb, "a", f["email"], "not-the-password")

    assert strict.status_code == lax.status_code == 401
    assert strict.json() == lax.json() == {"detail": "Invalid credentials"}


# ---------------------------------------------------------------------------
# A password-only session, once a factor is required of the account
# ---------------------------------------------------------------------------


async def test_a_password_only_session_cannot_enrol_the_first_factor(
    realdb, no_factor, session_redis, mailed_codes
):
    """The session predates the requirement (after it, no password sign-in
    yields one). Re-typing the password changes nothing: the mailbox is what
    has not been proved."""
    f = no_factor
    token = await _bare_session(realdb, "a", f["email"])
    async with _requires_a_factor(realdb, "b"):
        async with _client_with(realdb, "a", token) as c:
            plain = await c.post("/api/auth/mfa/enroll")
            with_password = await c.post("/api/auth/mfa/enroll", json={"password": PASSWORD})
            passkey = await c.post("/api/auth/mfa/passkey/register", json={"password": PASSWORD})
            # Nothing was started, so there is nothing to confirm either.
            confirm = await c.post("/api/auth/mfa/enroll/verify", json={"code": "123456"})

    for r in (plain, with_password, passkey):
        assert r.status_code == 403, r.text
        assert r.json()["detail"]["code"] == SIGN_IN_AGAIN
        assert r.json()["detail"]["params"] == {}
        assert realdb.info("b").slug not in r.text
    assert confirm.status_code == 400
    account = await _account(realdb, f["user_id"])
    assert account.mfa_enabled is False and account.mfa_secret is None


async def test_an_enrolment_started_before_the_requirement_does_not_complete_after_it(
    realdb, no_factor, session_redis, mailed_codes
):
    """An enrolment is two requests. One started by a password-only session
    while nothing was required is held to the rule again when it completes:
    refused with the same sentence, the candidate dropped, nothing written.
    Once nothing is required again, a fresh enrolment goes through."""
    f = no_factor
    token = await _bare_session(realdb, "a", f["email"])
    async with _client_with(realdb, "a", token) as c:
        start = await c.post("/api/auth/mfa/enroll")
        assert start.status_code == 200, start.text
        totp = pyotp.TOTP(start.json()["secret"])
        async with _requires_a_factor(realdb, "b"):
            near = {totp.at(time.time() + drift) for drift in (-60, -30, 0, 30, 60)}
            not_the_code = next(
                c for c in ("000000", *map(str, range(111111, 111120))) if c not in near
            )
            wrong = await c.post("/api/auth/mfa/enroll/verify", json={"code": not_the_code})
            refused = await c.post("/api/auth/mfa/enroll/verify", json={"code": totp.now()})
            again = await c.post(
                "/api/auth/mfa/enroll/verify", json={"code": await _unused_code(totp)}
            )
            # A passkey registration reads the same rule before it stores
            # anything (the ceremony itself is stubbed: it has been answered).
            finish = AsyncMock(
                return_value={
                    "credential_id": "cred-late",
                    "public_key": "pk",
                    "sign_count": 0,
                    "transports": [],
                    "rp_id": None,
                }
            )
            with patch.object(auth_api.webauthn, "finish_registration", finish):
                passkey = await c.post(
                    "/api/auth/mfa/passkey/register/verify",
                    json={"credential": {"id": "cred-late"}, "name": "Late"},
                )

        # A wrong code is answered as it always was: the refusal is told only
        # to whoever holds the candidate.
        assert wrong.status_code == 400
        assert wrong.json()["detail"] != refused.json()["detail"]
        assert refused.status_code == 403, refused.text
        assert refused.json()["detail"]["code"] == SIGN_IN_AGAIN
        assert realdb.info("b").slug not in refused.text
        # The candidate went with the refusal.
        assert again.status_code == 400
        assert again.json()["detail"] == "Start enrollment first"
        assert passkey.status_code == 403, passkey.text
        assert passkey.json()["detail"]["code"] == SIGN_IN_AGAIN
        finish.assert_awaited_once()

        account = await _account(realdb, f["user_id"])
        assert account.mfa_enabled is False and account.mfa_secret is None
        async with realdb.control_sessionmaker()() as s:
            stored = (
                await s.execute(
                    select(WebAuthnCredential).where(WebAuthnCredential.user_id == f["user_id"])
                )
            ).all()
        assert stored == []

        # Nothing required any more: the same session enrols afresh.
        fresh = await c.post("/api/auth/mfa/enroll")
        assert fresh.status_code == 200, fresh.text
        done = await c.post(
            "/api/auth/mfa/enroll/verify",
            json={"code": pyotp.TOTP(fresh.json()["secret"]).now()},
        )
        assert done.status_code == 200, done.text


async def test_an_identity_provider_session_is_held_to_the_rule_when_it_completes(
    realdb, no_factor, session_redis, mailed_codes
):
    """``a``'s identity provider signed the session in and the account's
    password started the enrolment while nothing was required. Completed
    after ``b`` requires a factor, it is refused like the password session."""
    f = no_factor
    token = await _idp_session(f, "a")
    async with _client_with(realdb, "a", token) as c:
        start = await c.post("/api/auth/mfa/enroll", json={"password": PASSWORD})
        assert start.status_code == 200, start.text
        totp = pyotp.TOTP(start.json()["secret"])
        async with _requires_a_factor(realdb, "b"):
            refused = await c.post("/api/auth/mfa/enroll/verify", json={"code": totp.now()})
    assert refused.status_code == 403, refused.text
    assert refused.json()["detail"]["code"] == SIGN_IN_AGAIN
    assert (await _account(realdb, f["user_id"])).mfa_enabled is False


async def test_a_password_only_session_is_not_the_accounts_own_proof(
    realdb, no_factor, session_redis, mailed_codes
):
    """It is told its own workspace alone, and cannot export, erase or sign
    out the account, exactly as the sign-in picker names nothing to it."""
    f = no_factor
    token = await _bare_session(realdb, "a", f["email"])
    async with _requires_a_factor(realdb, "b"):
        async with _client_with(realdb, "a", token) as c:
            listed = await c.get("/api/auth/memberships")
            export = await c.post("/api/auth/account/export", json={})
            erasure = await c.post("/api/auth/account/erasure", json={"confirm": True})
            everywhere = await c.post("/api/auth/sessions/revoke-others", json={"scope": "account"})
            renewal = await c.post("/api/auth/session/renew")

    assert listed.status_code == 200
    assert [w["slug"] for w in listed.json()] == [realdb.info("a").slug]
    assert realdb.info("b").slug not in listed.text
    for r in (export, erasure, everywhere):
        assert r.status_code == 403, r.text
        assert r.json()["detail"]["code"] == "account_proof_required"
    assert renewal.status_code == 403
    assert renewal.json()["detail"]["params"]["reason"] == "second_factor_required"


async def test_the_picker_names_no_workspace_for_a_password_alone(
    realdb, no_factor, session_redis, mailed_codes, monkeypatch
):
    monkeypatch.setattr(settings, "tenant_url_template", "https://{slug}.feohledger.test")
    f = no_factor
    slug = f"pytestc{uuid.uuid4().hex[:8]}"
    async with realdb.control_sessionmaker()() as s:
        s.add(Organization(name="Third", slug=slug, plan="free", db_name=f"feoh_{slug}"))
        await s.commit()
    try:
        async with _requires_a_factor(realdb, "b"):
            async with realdb.client(key="a", role=None) as c:
                c.headers["X-Tenant-Slug"] = slug
                r = await c.post(
                    "/api/auth/login", json={"email": f["email"], "password": PASSWORD}
                )
    finally:
        async with realdb.control_sessionmaker()() as s:
            await s.execute(delete(Organization).where(Organization.slug == slug))
            await s.commit()

    assert r.status_code == 403
    assert r.json()["detail"]["code"] == "wrong_workspace"
    assert r.json()["detail"]["params"] == {"sign_in_url": None, "slug": None, "workspaces": []}


async def test_an_identity_provider_session_cannot_enrol_it_either(
    realdb, no_factor, session_redis, mailed_codes
):
    """``a``'s identity provider signed the session in. Without the account's
    password it is answered exactly as it is when no workspace requires a
    factor; with it, it is told to sign in with the password."""
    f = no_factor
    token = await _idp_session(f, "a")
    async with _client_with(realdb, "a", token) as c:
        lax_without = await c.post("/api/auth/mfa/enroll")
    async with _requires_a_factor(realdb, "b"):
        async with _client_with(realdb, "a", token) as c:
            without = await c.post("/api/auth/mfa/enroll")
            wrong = await c.post("/api/auth/mfa/enroll", json={"password": "not-the-password"})
            proved = await c.post("/api/auth/mfa/enroll", json={"password": PASSWORD})

    assert without.status_code == lax_without.status_code == 400
    assert without.json() == lax_without.json()
    assert without.json()["detail"]["code"] == "step_up_failed"
    assert wrong.json() == without.json()
    assert proved.status_code == 403
    assert proved.json()["detail"]["code"] == SIGN_IN_AGAIN
    assert (await _account(realdb, f["user_id"])).mfa_enabled is False


# ---------------------------------------------------------------------------
# The person themselves: mailed code, enrol, then both workspaces
# ---------------------------------------------------------------------------


async def test_the_mailed_code_session_enrols_and_then_signs_in_to_each_workspace(
    realdb, no_factor, session_redis, mailed_codes
):
    f = no_factor
    async with _requires_a_factor(realdb, "b"):
        token = await _mailed_code_session(realdb, "a", f, mailed_codes)
        async with _client_with(realdb, "a", token) as c:
            # The account's own proof: it is told every workspace.
            listed = await c.get("/api/auth/memberships")
            assert {w["slug"] for w in listed.json()} == {
                realdb.info("a").slug,
                realdb.info("b").slug,
            }
            # No password is asked for again: the session signed in with it.
            start = await c.post("/api/auth/mfa/enroll")
            assert start.status_code == 200, start.text
            totp = pyotp.TOTP(start.json()["secret"])
            done = await c.post("/api/auth/mfa/enroll/verify", json={"code": totp.now()})
            assert done.status_code == 200, done.text
            assert done.json()["mfa_enabled"] is True

        for key in ("b", "a"):
            r = await _login(realdb, key, f["email"])
            challenge = r.json()
            assert "access_token" not in challenge
            assert "totp" in challenge["methods"] and challenge["must_enroll"] is False
            code = await _unused_code(totp)
            async with realdb.client(key=key, role=None) as c:
                signed_in = await c.post(
                    "/api/auth/mfa/verify",
                    json={
                        "challenge_token": challenge["mfa_challenge_token"],
                        "method": "totp",
                        "code": code,
                    },
                )
            assert signed_in.status_code == 200, signed_in.text
            async with _client_with(realdb, key, signed_in.json()["access_token"]) as c:
                me = (await c.get("/api/auth/me")).json()
            assert me["organization_id"] == str(f[key].org_id)


async def test_a_factor_stays_on_while_any_workspace_requires_one(
    realdb, no_factor, session_redis, mailed_codes
):
    """Signed in to ``a``, which asks for none: TOTP cannot be turned off and
    the last passkey cannot be removed while ``b`` requires a factor. Once
    ``b`` stops asking, both can."""
    f = no_factor
    async with _requires_a_factor(realdb, "b"):
        token = await _mailed_code_session(realdb, "a", f, mailed_codes)
        async with _client_with(realdb, "a", token) as c:
            start = await c.post("/api/auth/mfa/enroll")
            totp = pyotp.TOTP(start.json()["secret"])
            await c.post("/api/auth/mfa/enroll/verify", json={"code": totp.now()})

            refused = await c.post("/api/auth/mfa/disable", json={"password": PASSWORD})
            assert refused.status_code == 400
            _assert_still_required(refused, realdb)
            # The page is not told ahead of the step-up: `/auth/me` carries
            # this workspace's own setting and nothing account-wide (§906).
            me = (await c.get("/api/auth/me")).json()
            assert me["mfa_required_by_org"] is False
            assert {k for k in me if "mfa" in k or "factor" in k} == {
                "mfa_enabled",
                "mfa_required_by_org",
            }
            assert (await _account(realdb, f["user_id"])).mfa_enabled is True

        # A passkey as the only factor: the same rule on its removal.
        passkey_id = uuid.uuid4()
        async with realdb.control_sessionmaker()() as s:
            await s.execute(
                update(User)
                .where(User.id == f["user_id"])
                .values(mfa_enabled=False, mfa_secret=None)
            )
            s.add(
                WebAuthnCredential(
                    id=passkey_id,
                    user_id=f["user_id"],
                    credential_id=f"cred-{passkey_id.hex}",
                    public_key="pk",
                    sign_count=0,
                    name="Laptop",
                )
            )
            await s.commit()
        async with _client_with(realdb, "a", token) as c:
            kept = await c.request(
                "DELETE", f"/api/auth/mfa/passkey/{passkey_id}", json={"password": PASSWORD}
            )
        assert kept.status_code == 400
        _assert_still_required(kept, realdb)

    async with _client_with(realdb, "a", token) as c:
        gone = await c.request(
            "DELETE", f"/api/auth/mfa/passkey/{passkey_id}", json={"password": PASSWORD}
        )
    assert gone.status_code == 204, gone.text


# ---------------------------------------------------------------------------
# What does not change
# ---------------------------------------------------------------------------


async def test_an_account_with_one_workspace_is_decided_by_that_workspace(
    realdb, no_factor, session_redis, mailed_codes
):
    """``b`` requiring a factor says nothing about someone only ``a`` has, and
    someone only ``b`` has is challenged on ``b``'s page as before."""
    only_a = realdb.email("a", "ap_manager")
    only_b = realdb.email("b", "ap_manager")
    async with _requires_a_factor(realdb, "b"):
        token = await _bare_session(realdb, "a", only_a)
        async with _client_with(realdb, "a", token) as c:
            start = await c.post("/api/auth/mfa/enroll")
            renewal = await c.post("/api/auth/session/renew")
        in_b = await _login(realdb, "b", only_b)

    assert start.status_code == 200, start.text
    assert renewal.status_code == 200, renewal.text
    assert "access_token" not in in_b.json()
    assert in_b.json()["must_enroll"] is True and in_b.json()["methods"] == ["email"]


async def test_with_no_requirement_anywhere_the_first_factor_asks_nothing_more(
    realdb, no_factor, session_redis, mailed_codes
):
    """A session the account's password opened enrols the first factor on a
    shared account as it does on a sole one. A session a workspace's identity
    provider opened still needs the account's password on a shared account."""
    f = no_factor
    own = await _bare_session(realdb, "a", f["email"])
    async with _client_with(realdb, "a", own) as c:
        assert (await c.post("/api/auth/mfa/enroll")).status_code == 200

    via_idp = await _idp_session(f, "a")
    async with _client_with(realdb, "a", via_idp) as c:
        assert (await c.post("/api/auth/mfa/enroll")).status_code == 400
        assert (
            await c.post("/api/auth/mfa/enroll", json={"password": PASSWORD})
        ).status_code == 200


async def test_only_a_membership_in_force_binds_the_account(
    realdb, no_factor, mailed_codes, monkeypatch
):
    f = no_factor
    async with _requires_a_factor(realdb, "b"):
        async with realdb.control_sessionmaker()() as s:
            assert await account_requires_second_factor(s, f["user_id"]) is True
            # Someone only `a` has.
            assert await account_requires_second_factor(s, f["a"].users["ap_manager"]) is False
            await s.execute(
                update(Membership).where(Membership.id == f["membership_b"]).values(is_active=False)
            )
            await s.commit()
        try:
            async with realdb.control_sessionmaker()() as s:
                assert await account_requires_second_factor(s, f["user_id"]) is False
        finally:
            async with realdb.control_sessionmaker()() as s:
                await s.execute(
                    update(Membership)
                    .where(Membership.id == f["membership_b"])
                    .values(is_active=True)
                )
                await s.commit()
        # The platform switch off: nothing is required anywhere.
        monkeypatch.setattr(settings, "mfa_enabled", False)
        async with realdb.control_sessionmaker()() as s:
            assert await account_requires_second_factor(s, f["user_id"]) is False

"""Per-identity authentication-failure throttle.

The per-IP limiter (`test_rate_limit_security.py`) stops one host hammering an
endpoint. It is blind to the shape these tests cover: ONE account attacked from
many source addresses, each staying under the per-IP cap. The primitives under
test add the missing axis — a failure budget keyed on the identity being
authenticated, shared across every source IP.

Covered here:
  - the pure key derivation (case/whitespace normalisation, multi-part
    tenant scoping, no raw identifier in the key)
  - check / record / clear semantics, including "checking never records"
  - the window rolls off
  - the employee login + MFA-verify wiring in `app/api/auth.py`, incl. the
    two properties that make it safe to sit in front of a login form: an
    unknown address throttles identically (no existence oracle), and a correct
    password clears the budget.
  - the same wiring on the supplier portal (`app/api/portal_auth.py`), whose
    buckets are additionally tenant-scoped.

Both surfaces live here rather than in a `test_portal_*` twin: they are two
call sites of ONE contract, and splitting them would mean maintaining a second
copy of the Redis fake and letting the two halves drift.
"""

from __future__ import annotations

import uuid
from unittest.mock import AsyncMock, MagicMock

import pytest
from fastapi import HTTPException

from tests.members import membership_double
from tests.sealed_fakes import sealed_user_seed, sealed_vendor_seed

# Mock-DB tests: login writes an auth audit row through its own control-plane/tenant sessions
# (tests/conftest.py).
pytestmark = pytest.mark.usefixtures("no_auth_audit_write")

# ---------------------------------------------------------------------------
# Redis fake (sorted-set semantics + DEL), mirroring test_rate_limit_security
# ---------------------------------------------------------------------------


class _FakeSortedSet:
    def __init__(self):
        self.store: dict[str, list[tuple[str, float]]] = {}

    def zadd(self, key, mapping):
        # Redis semantics: a member is held once; re-adding it moves its score.
        entries = self.store.setdefault(key, [])
        for member, score in mapping.items():
            entries[:] = [(m, s) for m, s in entries if m != member]
            entries.append((member, score))

    def zremrangebyscore(self, key, low, high):
        if key in self.store:
            self.store[key] = [(m, s) for m, s in self.store[key] if not (low <= s <= high)]

    def zcard(self, key):
        return len(self.store.get(key, []))

    def zrange(self, key, start, stop, withscores=False):
        items = sorted(self.store.get(key, []), key=lambda t: t[1])
        slice_ = items[start : stop + 1 if stop >= 0 else None]
        if withscores:
            return list(slice_)
        return [m for m, _ in slice_]

    def delete(self, key):
        return 1 if self.store.pop(key, None) is not None else 0


class _FakePipeline:
    def __init__(self, sset: _FakeSortedSet):
        self._sset = sset
        self._calls: list = []

    async def __aenter__(self):
        return self

    async def __aexit__(self, *_args):
        return False

    def zremrangebyscore(self, key, low, high):
        self._calls.append(("zremrangebyscore", key, low, high))

    def zadd(self, key, mapping):
        self._calls.append(("zadd", key, mapping))

    def zcard(self, key):
        self._calls.append(("zcard", key))

    def expire(self, key, ttl):
        self._calls.append(("expire", key, ttl))

    async def execute(self):
        results = []
        for call in self._calls:
            op = call[0]
            if op == "zremrangebyscore":
                self._sset.zremrangebyscore(call[1], call[2], call[3])
                results.append(None)
            elif op == "zadd":
                self._sset.zadd(call[1], call[2])
                results.append(None)
            elif op == "zcard":
                results.append(self._sset.zcard(call[1]))
            elif op == "expire":
                results.append(True)
        return results


class _FakeRedis:
    def __init__(self):
        self.sset = _FakeSortedSet()

    def pipeline(self, transaction: bool = True):  # noqa: ARG002
        return _FakePipeline(self.sset)

    async def zrange(self, key, start, stop, withscores=False):
        return self.sset.zrange(key, start, stop, withscores=withscores)

    async def delete(self, *keys):
        return sum(self.sset.delete(k) for k in keys)


@pytest.fixture
def fake_redis(monkeypatch):
    fake = _FakeRedis()

    async def _get_redis():
        return fake

    monkeypatch.setattr("app.services.rate_limit.get_redis", _get_redis)
    return fake


def _fake_request(ip: str = "203.0.113.1"):
    req = MagicMock()
    req.client = MagicMock()
    req.client.host = ip
    req.headers = {}
    return req


# ---------------------------------------------------------------------------
# auth_identity_key — the pure part
# ---------------------------------------------------------------------------


def test_identity_key_never_contains_the_raw_identifier():
    """An email must not survive into the Redis keyspace."""
    from app.services.rate_limit import auth_identity_key

    key = auth_identity_key("ada@example.com")
    assert "ada" not in key
    assert "@" not in key
    assert len(key) == 32


def test_identity_key_normalises_case_and_whitespace():
    """Otherwise the throttle is side-stepped by varying capitalisation."""
    from app.services.rate_limit import auth_identity_key

    assert auth_identity_key("Ada@Example.COM") == auth_identity_key("  ada@example.com ")


def test_identity_key_is_scoped_by_every_part():
    """Two tenants' suppliers can share an address — they must not share a
    budget, or one tenant's traffic throttles the other's supplier."""
    from app.services.rate_limit import auth_identity_key

    assert auth_identity_key("acme", "ada@example.com") != auth_identity_key(
        "techflow", "ada@example.com"
    )


# ---------------------------------------------------------------------------
# check / record / clear
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_checking_never_records(fake_redis):
    """`check_auth_failures` is read-only: a user who signs in correctly a
    thousand times must never accumulate a budget."""
    from app.services.rate_limit import check_auth_failures

    for _ in range(50):
        await check_auth_failures("auth_login", "ident", limit=3, window_seconds=900)

    assert fake_redis.sset.store == {}


@pytest.mark.asyncio
async def test_throttles_once_the_limit_is_reached(fake_redis):
    """Recorded failures below the limit pass; the one that reaches it blocks
    the NEXT attempt (the check is `>= limit`, since it doesn't self-count)."""
    from app.services.rate_limit import check_auth_failures, record_auth_failure

    for _ in range(3):
        await check_auth_failures("auth_login", "ident", limit=3, window_seconds=900)
        await record_auth_failure("auth_login", "ident", window_seconds=900)

    with pytest.raises(HTTPException) as exc:
        await check_auth_failures("auth_login", "ident", limit=3, window_seconds=900)
    assert exc.value.status_code == 429
    assert "Retry-After" in exc.value.headers
    # The SAME coded refusal the per-IP cap answers with — an identity budget
    # must not be told apart from a request cap (nor a known account from an
    # unknown one) by its body. Only the wait varies, and it is the header's.
    assert exc.value.detail["code"] == "rate_limited"
    assert exc.value.detail["params"] == {
        "retry_after_seconds": int(exc.value.headers["Retry-After"])
    }


@pytest.mark.asyncio
async def test_budget_is_per_identity(fake_redis):
    """A spray against one account must not lock every other account out."""
    from app.services.rate_limit import check_auth_failures, record_auth_failure

    for _ in range(5):
        await record_auth_failure("auth_login", "victim", window_seconds=900)

    with pytest.raises(HTTPException):
        await check_auth_failures("auth_login", "victim", limit=3, window_seconds=900)

    # Untouched neighbour still passes.
    await check_auth_failures("auth_login", "bystander", limit=3, window_seconds=900)


@pytest.mark.asyncio
async def test_scopes_are_independent(fake_redis):
    """Burning the login budget must not lock the same person out of the MFA
    step (they are separate credentials with separate keyspaces)."""
    from app.services.rate_limit import check_auth_failures, record_auth_failure

    for _ in range(5):
        await record_auth_failure("auth_login", "ident", window_seconds=900)

    await check_auth_failures("auth_mfa", "ident", limit=3, window_seconds=900)


@pytest.mark.asyncio
async def test_a_member_is_counted_once_however_often_it_is_recorded():
    """With ``member=`` the budget counts DISTINCT things that failed, not
    attempts: re-recording one member refreshes its single entry, and only a
    new member adds to the count (the ERP webhooks' per-source tenant budget,
    decisions §525). Deliberately runs on the conftest's autouse fake rather
    than this module's, so it also pins that shared fake's ZADD semantics,
    which every webhook test's budget assertions rest on."""
    from app.services.rate_limit import check_auth_failures, record_auth_failure

    scope = "erp_webhook_unseal_source"
    for _ in range(5):
        await record_auth_failure(scope, "src", window_seconds=900, member="tenant-a")
    # Five recordings of one member are one entry: under a limit of 2.
    await check_auth_failures(scope, "src", limit=2, window_seconds=900)

    await record_auth_failure(scope, "src", window_seconds=900, member="tenant-b")
    with pytest.raises(HTTPException):
        await check_auth_failures(scope, "src", limit=2, window_seconds=900)

    # Without ``member`` each call is its own entry, as for a login.
    for _ in range(2):
        await record_auth_failure(scope, "plain", window_seconds=900)
    with pytest.raises(HTTPException):
        await check_auth_failures(scope, "plain", limit=2, window_seconds=900)


@pytest.mark.asyncio
async def test_success_clears_the_budget(fake_redis):
    """The right credential wipes earlier typos — a legitimate user is never
    locked out by their own fumbling, or by someone else's spray."""
    from app.services.rate_limit import (
        check_auth_failures,
        clear_auth_failures,
        record_auth_failure,
    )

    for _ in range(5):
        await record_auth_failure("auth_login", "ident", window_seconds=900)
    with pytest.raises(HTTPException):
        await check_auth_failures("auth_login", "ident", limit=3, window_seconds=900)

    await clear_auth_failures("auth_login", "ident")
    await check_auth_failures("auth_login", "ident", limit=3, window_seconds=900)


@pytest.mark.asyncio
async def test_window_rolls_off(fake_redis):
    """Failures older than the window are trimmed — the throttle is a rolling
    window, never a sticky lock."""
    import time

    from app.services.rate_limit import check_auth_failures, record_auth_failure

    for _ in range(5):
        await record_auth_failure("auth_login", "ident", window_seconds=900)
    with pytest.raises(HTTPException):
        await check_auth_failures("auth_login", "ident", limit=3, window_seconds=900)

    # Age every recorded entry past the window.
    stale = time.time() - 5_000
    for key, entries in fake_redis.sset.store.items():
        fake_redis.sset.store[key] = [(m, stale) for m, _ in entries]

    await check_auth_failures("auth_login", "ident", limit=3, window_seconds=900)


@pytest.mark.asyncio
async def test_noop_when_the_limiter_is_disabled(fake_redis, monkeypatch):
    """The master switch (CI e2e turns it off) must disable this too."""
    from app.config import settings
    from app.services.rate_limit import check_auth_failures, record_auth_failure

    monkeypatch.setattr(settings, "rate_limit_enabled", False)
    for _ in range(50):
        await record_auth_failure("auth_login", "ident", window_seconds=900)
    await check_auth_failures("auth_login", "ident", limit=3, window_seconds=900)
    assert fake_redis.sset.store == {}


# ---------------------------------------------------------------------------
# Wiring — employee login
# ---------------------------------------------------------------------------


def _login_body(email="ada@example.com", password="wrong-password", known_client=None):
    body = MagicMock()
    body.email = email
    body.password = password
    body.known_client = known_client
    body.device_session = False
    return body


def _db_returning(user):
    """Answers login's account read with ``user`` and its memberships read
    with the account's home membership (#614 Phase 2), or none for no user."""
    from app.models.membership import Membership

    async def _execute(stmt, *args, **kwargs):
        result = MagicMock()
        if stmt.column_descriptions[0].get("entity") is Membership:
            membership = getattr(user, "home_membership", None)
            result.scalars.return_value.all.return_value = [membership] if membership else []
            result.scalar_one_or_none.return_value = membership
        else:
            result.scalar_one_or_none.return_value = user
        return result

    db = MagicMock()
    db.execute = AsyncMock(side_effect=_execute)
    return db


def _user(*, password_hash="$2b$12$fake", org_id=None):
    u = MagicMock()
    u.id = uuid.uuid4()
    u.organization_id = org_id or uuid.uuid4()
    u.hashed_password = password_hash
    u.is_active = True
    u.mfa_enabled = False
    u.must_change_password = False
    u.home_membership = membership_double(
        id=uuid.uuid4(), user_id=u.id, organization_id=u.organization_id, is_active=True
    )
    # Unbound, as a freshly loaded `User` is (class-level None): a MagicMock
    # attribute would read as already bound to some other workspace.
    u.membership = None
    return u


@pytest.mark.asyncio
async def test_login_throttles_after_repeated_wrong_passwords(fake_redis, monkeypatch):
    """The distributed-spray case: every attempt arrives from a DIFFERENT IP,
    so the per-IP brake never fires. The per-account budget must still stop it."""
    from app.api import auth as auth_api
    from app.services.rate_limit import LOGIN_FAILURE_LIMIT

    monkeypatch.setattr(auth_api, "dispatch_auth_audit", AsyncMock())
    monkeypatch.setattr("app.utils.passwords.pwd_context.verify", lambda *_a, **_k: False)

    user = _user()
    for i in range(LOGIN_FAILURE_LIMIT):
        with pytest.raises(HTTPException) as exc:
            await auth_api.login(
                _login_body(), _fake_request(ip=f"198.51.100.{i}"), db=_db_returning(user)
            )
        assert exc.value.status_code == 401, "should still be a plain credential rejection"

    with pytest.raises(HTTPException) as exc:
        await auth_api.login(
            _login_body(), _fake_request(ip="198.51.100.250"), db=_db_returning(user)
        )
    assert exc.value.status_code == 429


@pytest.mark.asyncio
async def test_login_throttle_does_not_leak_account_existence(fake_redis, monkeypatch):
    """The 429 must arrive for an address with NO account too — otherwise the
    throttle itself becomes the enumeration oracle the 401 path avoids."""
    from app.api import auth as auth_api
    from app.services.rate_limit import LOGIN_FAILURE_LIMIT

    monkeypatch.setattr(auth_api, "dispatch_auth_audit", AsyncMock())

    for i in range(LOGIN_FAILURE_LIMIT):
        with pytest.raises(HTTPException) as exc:
            await auth_api.login(
                _login_body(email="nobody@example.com"),
                _fake_request(ip=f"198.51.100.{i}"),
                db=_db_returning(None),
            )
        assert exc.value.status_code == 401

    with pytest.raises(HTTPException) as exc:
        await auth_api.login(
            _login_body(email="nobody@example.com"),
            _fake_request(ip="198.51.100.250"),
            db=_db_returning(None),
        )
    assert exc.value.status_code == 429


@pytest.mark.asyncio
async def test_successful_login_clears_the_budget(fake_redis, monkeypatch):
    """Someone else's spray against your address must not keep you out once you
    supply the right password."""
    from app.api import auth as auth_api
    from app.services.rate_limit import LOGIN_FAILURE_LIMIT

    monkeypatch.setattr(auth_api, "dispatch_auth_audit", AsyncMock())
    monkeypatch.setattr(auth_api, "register_session", AsyncMock())
    monkeypatch.setattr(auth_api, "_load_user_org", AsyncMock(return_value=None))
    monkeypatch.setattr(auth_api.settings, "mfa_enabled", False)

    user = _user()

    monkeypatch.setattr("app.utils.passwords.pwd_context.verify", lambda *_a, **_k: False)
    for i in range(LOGIN_FAILURE_LIMIT - 1):
        with pytest.raises(HTTPException):
            await auth_api.login(
                _login_body(), _fake_request(ip=f"198.51.100.{i}"), db=_db_returning(user)
            )

    monkeypatch.setattr("app.utils.passwords.pwd_context.verify", lambda *_a, **_k: True)
    token = await auth_api.login(_login_body(), _fake_request(), db=_db_returning(user))
    assert token.access_token

    # Budget wiped: a fresh run of wrong guesses gets the full allowance again.
    monkeypatch.setattr("app.utils.passwords.pwd_context.verify", lambda *_a, **_k: False)
    for i in range(LOGIN_FAILURE_LIMIT):
        with pytest.raises(HTTPException) as exc:
            await auth_api.login(
                _login_body(), _fake_request(ip=f"198.51.100.{i}"), db=_db_returning(user)
            )
        assert exc.value.status_code == 401


# ---------------------------------------------------------------------------
# Known-client proof (decisions §892): someone else's wrong passwords must not
# refuse a client that has proven the password before
# ---------------------------------------------------------------------------


HASH = "$2b$12$fake"  # what `_user()` / `_vendor_user()` store


def test_known_client_proof_round_trips_for_its_own_identity_only():
    from app.services.rate_limit import auth_identity_key, known_client_id, mint_known_client

    ada = auth_identity_key("ada@example.com")
    bob = auth_identity_key("bob@example.com")
    proof = mint_known_client("auth_login", ada, HASH)

    assert known_client_id("auth_login", ada, proof, HASH)
    # Bound to the identity and the scope: worthless for another address, and
    # an employee proof is worthless on a supplier portal (and vice versa).
    assert known_client_id("auth_login", bob, proof, HASH) is None
    assert known_client_id("portal_login", ada, proof, HASH) is None
    # And to the stored hash: a changed or reset password ends every proof of
    # the old one, and an address with no account/password has none.
    assert known_client_id("auth_login", ada, proof, "$2b$12$other") is None
    assert known_client_id("auth_login", ada, proof, None) is None


@pytest.mark.parametrize(
    "proof",
    [
        None,
        "",
        "x",
        "a.b.c",
        "a.9999999999.deadbeef",
        "a.+9999999999.deadbeef",
        "a.\u0669\u0669\u0669\u0669\u0669\u0669\u0669\u0669\u0669\u0669.deadbeef",
        42,
        MagicMock(),
        "a" * 500,
        "a.b.c.d",
        # A non-ASCII MAC would make hmac.compare_digest raise, a 500 only an
        # address with a password could reach (an account-existence oracle).
        "AAAAAAAAAAAAAAAA.9999999999.\u00e9",
        "AAAAAAAAAAAAAAAA.9999999999." + "\u00e9" * 32,
        "\u00e9" * 16 + ".9999999999." + "0" * 32,
        "AAAAAAAAAAAAAAAA.9999999999." + "0" * 31,
        "AAAAAAAAAAAAAAAA.9999999999." + "G" * 32,
    ],
)
def test_a_bad_proof_is_never_an_error_only_the_shared_budget(proof):
    from app.services.rate_limit import auth_identity_key, login_failure_bucket

    ada = auth_identity_key("ada@example.com")
    assert login_failure_bucket("auth_login", ada, proof, HASH) == ("auth_login", ada)


def test_a_tampered_or_expired_proof_is_refused(monkeypatch):
    from app.services import rate_limit
    from app.services.rate_limit import auth_identity_key, known_client_id, mint_known_client

    ada = auth_identity_key("ada@example.com")
    client_id, expires, mac = mint_known_client("auth_login", ada, HASH).split(".")
    # A later expiry under the old MAC is a forgery.
    forged = f"{client_id}.{int(expires) + 1}.{mac}"
    assert known_client_id("auth_login", ada, forged, HASH) is None
    assert known_client_id("auth_login", ada, f"{client_id}x.{expires}.{mac}", HASH) is None

    monkeypatch.setattr(rate_limit.time, "time", lambda: int(expires) + 1)
    assert known_client_id("auth_login", ada, f"{client_id}.{expires}.{mac}", HASH) is None


def test_a_valid_proof_selects_a_budget_of_that_client_alone():
    from app.services.rate_limit import (
        auth_identity_key,
        login_failure_bucket,
        mint_known_client,
    )

    ada = auth_identity_key("ada@example.com")
    first = login_failure_bucket(
        "auth_login", ada, mint_known_client("auth_login", ada, HASH), HASH
    )
    second = login_failure_bucket(
        "auth_login", ada, mint_known_client("auth_login", ada, HASH), HASH
    )
    assert first[0] == second[0] == "auth_login_client"
    assert first[1] != ada and second[1] != ada
    assert first != second, "each client its own budget"


@pytest.mark.asyncio
async def test_login_returns_a_known_client_proof_and_it_survives_a_spray(fake_redis, monkeypatch):
    """The follow-up's case: failed attempts by anyone, from anywhere, spend the
    address's budget. The owner's browser, which signed in before, still signs
    in — and its own wrong guesses still meet the same limit."""
    from app.api import auth as auth_api
    from app.services.rate_limit import LOGIN_FAILURE_LIMIT, auth_identity_key, known_client_id

    monkeypatch.setattr(auth_api, "dispatch_auth_audit", AsyncMock())
    monkeypatch.setattr(auth_api, "register_session", AsyncMock())
    monkeypatch.setattr(auth_api, "_load_user_org", AsyncMock(return_value=None))
    monkeypatch.setattr(auth_api.settings, "mfa_enabled", False)
    user = _user()

    monkeypatch.setattr("app.utils.passwords.pwd_context.verify", lambda *_a, **_k: True)
    first = await auth_api.login(_login_body(), _fake_request(), db=_db_returning(user))
    proof = first.known_client
    assert known_client_id("auth_login", auth_identity_key("ada@example.com"), proof, HASH)

    # Someone else spends the address's budget.
    monkeypatch.setattr("app.utils.passwords.pwd_context.verify", lambda *_a, **_k: False)
    for i in range(LOGIN_FAILURE_LIMIT):
        with pytest.raises(HTTPException):
            await auth_api.login(
                _login_body(), _fake_request(ip=f"198.51.100.{i}"), db=_db_returning(user)
            )
    with pytest.raises(HTTPException) as exc:
        await auth_api.login(_login_body(), _fake_request(), db=_db_returning(user))
    assert exc.value.status_code == 429, "a client with no proof is still refused"

    # The owner's client: its own typos count against its own budget...
    for i in range(LOGIN_FAILURE_LIMIT - 1):
        with pytest.raises(HTTPException) as exc:
            await auth_api.login(
                _login_body(known_client=proof),
                _fake_request(ip=f"192.0.2.{i}"),
                db=_db_returning(user),
            )
        assert exc.value.status_code == 401

    # ...and the right password signs it in while the address's budget is spent.
    monkeypatch.setattr("app.utils.passwords.pwd_context.verify", lambda *_a, **_k: True)
    token = await auth_api.login(
        _login_body(known_client=proof), _fake_request(), db=_db_returning(user)
    )
    assert token.access_token


@pytest.mark.asyncio
async def test_a_known_clients_own_budget_still_runs_out(fake_redis, monkeypatch):
    """A proof is not a pass: whoever holds it meets the same limit."""
    from app.api import auth as auth_api
    from app.services.rate_limit import LOGIN_FAILURE_LIMIT, auth_identity_key, mint_known_client

    monkeypatch.setattr(auth_api, "dispatch_auth_audit", AsyncMock())
    monkeypatch.setattr("app.utils.passwords.pwd_context.verify", lambda *_a, **_k: False)
    user = _user()
    proof = mint_known_client("auth_login", auth_identity_key("ada@example.com"), HASH)

    for i in range(LOGIN_FAILURE_LIMIT):
        with pytest.raises(HTTPException) as exc:
            await auth_api.login(
                _login_body(known_client=proof),
                _fake_request(ip=f"192.0.2.{i}"),
                db=_db_returning(user),
            )
        assert exc.value.status_code == 401
    with pytest.raises(HTTPException) as exc:
        await auth_api.login(
            _login_body(known_client=proof),
            _fake_request(ip="192.0.2.200"),
            db=_db_returning(user),
        )
    assert exc.value.status_code == 429
    # And it never spent the shared budget: a proof-less client still has all of it.
    with pytest.raises(HTTPException) as exc:
        await auth_api.login(_login_body(), _fake_request(ip="192.0.2.201"), db=_db_returning(user))
    assert exc.value.status_code == 401


@pytest.mark.asyncio
async def test_a_proof_of_a_changed_password_meets_the_shared_budget(fake_redis, monkeypatch):
    """Someone who once knew the password must not keep the proofs they minted
    as extra budgets after it is changed or reset."""
    from app.api import auth as auth_api
    from app.services.rate_limit import LOGIN_FAILURE_LIMIT, auth_identity_key, mint_known_client

    monkeypatch.setattr(auth_api, "dispatch_auth_audit", AsyncMock())
    monkeypatch.setattr("app.utils.passwords.pwd_context.verify", lambda *_a, **_k: False)
    user = _user(password_hash="$2b$12$reset")
    stale = mint_known_client("auth_login", auth_identity_key("ada@example.com"), HASH)

    for i in range(LOGIN_FAILURE_LIMIT):
        with pytest.raises(HTTPException):
            await auth_api.login(
                _login_body(), _fake_request(ip=f"198.51.100.{i}"), db=_db_returning(user)
            )
    with pytest.raises(HTTPException) as exc:
        await auth_api.login(
            _login_body(known_client=stale),
            _fake_request(ip="192.0.2.1"),
            db=_db_returning(user),
        )
    assert exc.value.status_code == 429


# ---------------------------------------------------------------------------
# Wiring — employee MFA verify
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_mfa_verify_throttles_totp_guessing(fake_redis, monkeypatch):
    """A 6-digit code is only safe if online guessing is capped per ACCOUNT.
    Per-IP alone lets an attacker holding the password (and a few hundred
    proxies) sweep a meaningful slice of the keyspace inside one challenge TTL.
    """
    from app.api import auth as auth_api
    from app.services.rate_limit import MFA_FAILURE_LIMIT

    monkeypatch.setattr(auth_api, "dispatch_auth_audit", AsyncMock())
    monkeypatch.setattr(auth_api.settings, "mfa_enabled", True)

    user = _user()
    user.mfa_enabled = True
    user.mfa_secret = sealed_user_seed(user.id, "SECRET")

    claims = MagicMock()
    claims.subject_id = user.id
    claims.membership_id = user.home_membership.id
    claims.jti = "challenge-jti"
    monkeypatch.setattr(auth_api.mfa, "decode_challenge_token", AsyncMock(return_value=claims))
    monkeypatch.setattr(auth_api.mfa, "verify_totp", AsyncMock(return_value=False))

    body = MagicMock()
    body.challenge_token = "tok"
    body.method = "totp"
    body.code = "000000"

    for i in range(MFA_FAILURE_LIMIT):
        with pytest.raises(HTTPException) as exc:
            await auth_api.verify_mfa(
                body, _fake_request(ip=f"198.51.100.{i}"), db=_db_returning(user)
            )
        assert exc.value.status_code == 401

    with pytest.raises(HTTPException) as exc:
        await auth_api.verify_mfa(body, _fake_request(ip="198.51.100.250"), db=_db_returning(user))
    assert exc.value.status_code == 429


@pytest.mark.asyncio
async def test_mfa_verify_success_clears_the_budget(fake_redis, monkeypatch):
    from app.api import auth as auth_api
    from app.services.rate_limit import MFA_FAILURE_LIMIT, check_auth_failures

    monkeypatch.setattr(auth_api, "dispatch_auth_audit", AsyncMock())
    monkeypatch.setattr(auth_api, "register_session", AsyncMock())
    monkeypatch.setattr(auth_api.settings, "mfa_enabled", True)

    user = _user()
    user.mfa_enabled = True
    user.mfa_secret = sealed_user_seed(user.id, "SECRET")

    claims = MagicMock()
    claims.subject_id = user.id
    claims.membership_id = user.home_membership.id
    claims.jti = "challenge-jti"
    monkeypatch.setattr(auth_api.mfa, "decode_challenge_token", AsyncMock(return_value=claims))
    monkeypatch.setattr(auth_api.mfa, "consume_challenge_token", AsyncMock())
    monkeypatch.setattr(auth_api.mfa, "verify_totp", AsyncMock(return_value=False))

    body = MagicMock()
    body.challenge_token = "tok"
    body.method = "totp"
    body.code = "000000"

    for i in range(MFA_FAILURE_LIMIT - 1):
        with pytest.raises(HTTPException):
            await auth_api.verify_mfa(
                body, _fake_request(ip=f"198.51.100.{i}"), db=_db_returning(user)
            )

    monkeypatch.setattr(auth_api.mfa, "verify_totp", AsyncMock(return_value=True))
    result = await auth_api.verify_mfa(body, _fake_request(), db=_db_returning(user))
    assert result.access_token

    from app.services.rate_limit import auth_identity_key

    await check_auth_failures(
        "auth_mfa",
        auth_identity_key(str(user.id)),
        limit=MFA_FAILURE_LIMIT,
        window_seconds=900,
    )


# ---------------------------------------------------------------------------
# Wiring — supplier portal
# ---------------------------------------------------------------------------


def _vendor_user(*, mfa_enabled=False, mfa_secret=None):
    vu = MagicMock()
    vu.id = uuid.uuid4()
    vu.email = "supplier@example.com"
    vu.vendor_id = uuid.uuid4()
    vu.organization_id = uuid.uuid4()
    vu.is_active = True
    vu.hashed_password = "$2b$12$fake"
    vu.must_change_password = False
    vu.mfa_enabled = mfa_enabled
    vu.mfa_secret = sealed_vendor_seed(vu.id, mfa_secret) if mfa_secret else None
    return vu


def _portal_db(vu):
    db = MagicMock()
    result = MagicMock()
    result.scalar_one_or_none.return_value = vu
    db.execute = AsyncMock(return_value=result)
    db.commit = AsyncMock()
    return db


@pytest.mark.asyncio
async def test_portal_login_throttles_per_account(fake_redis, monkeypatch):
    from app.api import portal_auth
    from app.schemas.portal import PortalLoginRequest
    from app.services.rate_limit import LOGIN_FAILURE_LIMIT

    monkeypatch.setattr(portal_auth, "dispatch_auth_audit", AsyncMock())
    monkeypatch.setattr("app.utils.passwords.pwd_context.verify", lambda *_a, **_k: False)

    vu = _vendor_user()
    body = PortalLoginRequest(email=vu.email, password="wrong-password")

    for i in range(LOGIN_FAILURE_LIMIT):
        with pytest.raises(HTTPException) as exc:
            await portal_auth.portal_login(
                body=body,
                request=_fake_request(ip=f"198.51.100.{i}"),
                slug="acme",
                db=_portal_db(vu),
            )
        assert exc.value.status_code == 401

    with pytest.raises(HTTPException) as exc:
        await portal_auth.portal_login(
            body=body,
            request=_fake_request(ip="198.51.100.250"),
            slug="acme",
            db=_portal_db(vu),
        )
    assert exc.value.status_code == 429


@pytest.mark.asyncio
async def test_portal_login_budget_is_tenant_scoped(fake_redis, monkeypatch):
    """A vendor address is unique only WITHIN a tenant DB. Keyed on the address
    alone, one tenant's traffic would throttle another tenant's supplier."""
    from app.api import portal_auth
    from app.schemas.portal import PortalLoginRequest
    from app.services.rate_limit import LOGIN_FAILURE_LIMIT

    monkeypatch.setattr(portal_auth, "dispatch_auth_audit", AsyncMock())
    monkeypatch.setattr("app.utils.passwords.pwd_context.verify", lambda *_a, **_k: False)

    vu = _vendor_user()
    body = PortalLoginRequest(email=vu.email, password="wrong-password")

    for i in range(LOGIN_FAILURE_LIMIT):
        with pytest.raises(HTTPException):
            await portal_auth.portal_login(
                body=body,
                request=_fake_request(ip=f"198.51.100.{i}"),
                slug="acme",
                db=_portal_db(vu),
            )

    # Same address, different tenant — untouched budget, so still a 401.
    with pytest.raises(HTTPException) as exc:
        await portal_auth.portal_login(
            body=body,
            request=_fake_request(),
            slug="techflow",
            db=_portal_db(vu),
        )
    assert exc.value.status_code == 401


@pytest.mark.asyncio
async def test_portal_login_records_a_failure_audit_row(fake_redis, monkeypatch):
    """A supplier brute-force used to leave no trace at all."""
    from app.api import portal_auth
    from app.schemas.portal import PortalLoginRequest

    # The failure row is QUEUED off the response path, not awaited — otherwise
    # a known supplier address costs a tenant-DB round trip an unknown one does
    # not (`tests/test_login_audit_off_response_path.py`). Same payload.
    audit = MagicMock()
    monkeypatch.setattr(portal_auth, "queue_auth_audit", audit)
    monkeypatch.setattr("app.utils.passwords.pwd_context.verify", lambda *_a, **_k: False)

    vu = _vendor_user()
    with pytest.raises(HTTPException):
        await portal_auth.portal_login(
            body=PortalLoginRequest(email=vu.email, password="wrong-password"),
            request=_fake_request(),
            slug="acme",
            db=_portal_db(vu),
        )

    audit.assert_called_once()
    kwargs = audit.call_args.kwargs
    assert kwargs["action"] == "portal.login.failure"
    assert kwargs["entity_id"] == vu.id
    assert kwargs["details"]["reason"] == "bad_password"
    # PII-lean: the supplier contact's address is not restated on every guess.
    assert vu.email not in str(kwargs["details"])


@pytest.mark.asyncio
async def test_portal_login_audits_a_deactivated_account_too(fake_redis, monkeypatch):
    """Someone hammering a deactivated supplier login is exactly what an admin
    wants to see. The rejection branch is merged (missing / no password /
    inactive), so it's easy to audit only the wrong-password case and leave
    this one silent."""
    from app.api import portal_auth
    from app.schemas.portal import PortalLoginRequest

    audit = MagicMock()
    monkeypatch.setattr(portal_auth, "queue_auth_audit", audit)

    vu = _vendor_user()
    vu.is_active = False

    with pytest.raises(HTTPException) as exc:
        await portal_auth.portal_login(
            body=PortalLoginRequest(email=vu.email, password="whatever-123"),
            request=_fake_request(),
            slug="acme",
            db=_portal_db(vu),
        )
    assert exc.value.status_code == 401

    audit.assert_called_once()
    assert audit.call_args.kwargs["details"]["reason"] == "inactive"


@pytest.mark.asyncio
async def test_portal_login_stays_silent_for_an_unknown_address(fake_redis, monkeypatch):
    """No account means no org, so there is no tenant trail to write into —
    and writing one would be the enumeration signal the 401 avoids.

    The queue is still *called*, with `organization_id=None`: both rejection
    branches reach it identically, which is what keeps them indistinguishable
    by response time. Only the row is dropped."""
    from app.api import portal_auth
    from app.schemas.portal import PortalLoginRequest

    audit = MagicMock()
    monkeypatch.setattr(portal_auth, "queue_auth_audit", audit)
    written = AsyncMock()
    monkeypatch.setattr("app.services.audit_dispatch._write_auth_audit", written)

    with pytest.raises(HTTPException):
        await portal_auth.portal_login(
            body=PortalLoginRequest(email="nobody@example.com", password="whatever-123"),
            request=_fake_request(),
            slug="acme",
            db=_portal_db(None),
        )

    audit.assert_called_once()
    assert audit.call_args.kwargs["organization_id"] is None
    written.assert_not_awaited()


@pytest.mark.asyncio
async def test_portal_mfa_verify_throttles_totp_guessing(fake_redis, monkeypatch):
    from app.api import portal_auth
    from app.schemas.portal import PortalMFAChallengeVerifyRequest
    from app.services.rate_limit import MFA_FAILURE_LIMIT

    monkeypatch.setattr(portal_auth, "dispatch_auth_audit", AsyncMock())
    monkeypatch.setattr(portal_auth.settings, "mfa_enabled", True)

    vu = _vendor_user(mfa_enabled=True, mfa_secret="SECRET")

    claims = MagicMock()
    claims.subject_id = vu.id
    claims.jti = "challenge-jti"
    monkeypatch.setattr(
        portal_auth.mfa, "decode_vendor_challenge_token", AsyncMock(return_value=claims)
    )
    monkeypatch.setattr(portal_auth.mfa, "verify_totp", AsyncMock(return_value=False))

    body = PortalMFAChallengeVerifyRequest(challenge_token="tok", code="000000")

    for i in range(MFA_FAILURE_LIMIT):
        with pytest.raises(HTTPException) as exc:
            await portal_auth.portal_mfa_challenge(
                body=body,
                request=_fake_request(ip=f"198.51.100.{i}"),
                slug="acme",
                db=_portal_db(vu),
            )
        assert exc.value.status_code == 401

    with pytest.raises(HTTPException) as exc:
        await portal_auth.portal_mfa_challenge(
            body=body,
            request=_fake_request(ip="198.51.100.250"),
            slug="acme",
            db=_portal_db(vu),
        )
    assert exc.value.status_code == 429


@pytest.mark.asyncio
async def test_portal_known_client_signs_in_while_the_address_budget_is_spent(
    fake_redis, monkeypatch
):
    """The supplier portal shares the shape, so it shares the fix (decisions §892)."""
    from app.api import portal_auth
    from app.schemas.portal import PortalLoginRequest
    from app.services.rate_limit import LOGIN_FAILURE_LIMIT, auth_identity_key, known_client_id

    monkeypatch.setattr(portal_auth, "dispatch_auth_audit", AsyncMock())
    monkeypatch.setattr(portal_auth, "upgrade_password_hash", AsyncMock())
    monkeypatch.setattr(portal_auth, "_audit_portal_login_success", AsyncMock())
    monkeypatch.setattr(portal_auth.settings, "mfa_enabled", False)

    async def _mint(vu, request, *, method):  # noqa: ARG001
        return portal_auth.PortalTokenResponse(access_token="tok")

    monkeypatch.setattr(portal_auth, "_mint_portal_session", _mint)
    vu = _vendor_user()

    monkeypatch.setattr("app.utils.passwords.pwd_context.verify", lambda *_a, **_k: True)
    first = await portal_auth.portal_login(
        body=PortalLoginRequest(email=vu.email, password="right"),
        request=_fake_request(),
        slug="acme",
        db=_portal_db(vu),
    )
    proof = first.known_client
    acme, techflow = auth_identity_key("acme", vu.email), auth_identity_key("techflow", vu.email)
    assert known_client_id("portal_login", acme, proof, HASH)
    assert known_client_id("portal_login", techflow, proof, HASH) is None

    monkeypatch.setattr("app.utils.passwords.pwd_context.verify", lambda *_a, **_k: False)
    wrong = PortalLoginRequest(email=vu.email, password="wrong-password")
    for i in range(LOGIN_FAILURE_LIMIT):
        with pytest.raises(HTTPException):
            await portal_auth.portal_login(
                body=wrong,
                request=_fake_request(ip=f"198.51.100.{i}"),
                slug="acme",
                db=_portal_db(vu),
            )
    with pytest.raises(HTTPException) as exc:
        await portal_auth.portal_login(
            body=wrong, request=_fake_request(), slug="acme", db=_portal_db(vu)
        )
    assert exc.value.status_code == 429

    monkeypatch.setattr("app.utils.passwords.pwd_context.verify", lambda *_a, **_k: True)
    session = await portal_auth.portal_login(
        body=PortalLoginRequest(email=vu.email, password="right", known_client=proof),
        request=_fake_request(),
        slug="acme",
        db=_portal_db(vu),
    )
    assert session.access_token == "tok"

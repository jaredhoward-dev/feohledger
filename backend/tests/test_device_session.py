"""The phone's device session (`POST /api/auth/session/device`, decisions §796).

A password sign-in from the phone app that asks for a device session gets a
device credential beside its 30-minute access token. The phone trades the
credential for a fresh access token after the idle window, for weeks, without
the password. These tests pin that the long life weakens nothing that ends a
session:

  - only a password sign-in that asks gets one; an SSO sign-in never does;
  - every trade rotates the credential; the one the latest trade replaced is
    a retry of a lost answer, and one retired before that is a copy, which
    ends the session;
  - a renewal and a trade never overwrite each other's record;
  - a session logged out, revoked, evicted, past its idle or absolute
    deadline, of a deactivated account or an ended membership is not traded;
  - a trade grants no more than a sign-in would grant now (another client
    class, password sign-in closed, a second factor now required);
  - the session's record outlives its access tokens: a web sign-in on the same
    account never shortens it, and the session list shows it until its idle
    deadline.

DB-free, on the harness `test_session_renewal.py` uses: the real resolver and
session store against the in-memory `FakeRedis`, and a mock control plane.
"""

from __future__ import annotations

import json
import time
import uuid
from unittest.mock import patch

import pytest
from fastapi import HTTPException

from app.api import auth as auth_api
from app.config import settings
from app.schemas.auth import DeviceSessionRequest
from app.services import session_management
from app.utils import jwt_hs256
from tests import test_session_renewal as renewal
from tests.test_session_renewal import (
    UA,
    _account,
    _db_returning,
    _fake_db,
    _refusal,
    _request,
    _resolve,
)

# The renewal tests' fixtures, shared: the in-memory Redis and the org policy.
fake_redis = renewal.fake_redis
policy = renewal.policy

pytestmark = pytest.mark.usefixtures("no_auth_audit_write")

DAY = 86400
ANDROID_UA = "Dart/3.14 (dart:io) Android"


async def _phone_sign_in(account, *, method="password", device_session=True, user_agent=UA):
    """Sign in as login / MFA verify do, through the shared session start."""
    return await auth_api._start_session(
        _request(user_agent),
        _db_returning(account),
        account,
        account.home_membership,
        method=method,
        device_session=device_session,
    )


async def _trade(device_token, account, *, user_agent=UA, db=None):
    return await auth_api.trade_device_session(
        DeviceSessionRequest(device_token=device_token),
        _request(user_agent),
        db=db or _db_returning(account),
    )


def _record(fake_redis, account, jti) -> dict:
    raw = fake_redis.hashes[f"session_meta:{account.id}"][jti]
    return json.loads(raw)


def _write_record(fake_redis, account, jti, record) -> None:
    fake_redis.hashes[f"session_meta:{account.id}"][jti] = json.dumps(record).encode()


# ---------------------------------------------------------------------------
# What a sign-in grants
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_a_password_sign_in_that_asks_gets_a_device_session(fake_redis, policy):
    account = _account()
    before = int(time.time())
    token, device_token = await _phone_sign_in(account)
    assert device_token is not None
    user_id, jti, secret = session_management.parse_device_token(device_token)
    claims = jwt_hs256.decode(token)
    assert user_id == account.id and jti == claims["jti"]
    # The access token is still one idle window; only the session is long.
    assert claims["exp"] == claims["rat"] + settings.access_token_expire_minutes * 60
    assert claims["sxp"] >= before + settings.device_session_absolute_days * DAY
    record = _record(fake_redis, account, jti)
    assert record["dev"] == "1"
    assert record["mid"] == str(account.home_membership.id)
    # Only a digest of the secret is stored, never the secret.
    assert secret not in json.dumps(record)
    assert record["dsh"] == session_management.device_secret_digest(secret)
    sessions = await session_management.list_sessions(account.id)
    assert [s.device_session for s in sessions] == [True]
    assert sessions[0].expires_at.timestamp() >= before + settings.device_session_idle_days * DAY
    # Kept in Redis for the idle window, not one token lifetime.
    assert fake_redis.ttls[f"active_jtis:{account.id}"] >= settings.device_session_idle_days * DAY


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("method", "device_session"),
    [("password", False), ("sso:okta", True), ("saml:entra", True)],
)
async def test_no_device_session_unless_asked_by_a_password_sign_in(
    fake_redis, policy, method, device_session
):
    account = _account()
    token, device_token = await _phone_sign_in(
        account, method=method, device_session=device_session
    )
    assert device_token is None
    claims = jwt_hs256.decode(token)
    assert claims["sxp"] <= claims["rat"] + settings.session_absolute_max_minutes * 60
    sessions = await session_management.list_sessions(account.id)
    assert [s.device_session for s in sessions] == [False]


@pytest.mark.asyncio
async def test_a_second_factor_sign_in_gets_one_too(fake_redis, policy):
    _, device_token = await _phone_sign_in(_account(), method="password+mfa:totp")
    assert device_token is not None


@pytest.mark.asyncio
async def test_a_web_sign_in_never_shortens_the_phone_record(fake_redis, policy):
    account = _account()
    await _phone_sign_in(account)
    # A browser sign-in on the same account re-arms the shared keys.
    await _phone_sign_in(account, device_session=False)
    assert fake_redis.ttls[f"active_jtis:{account.id}"] >= settings.device_session_idle_days * DAY
    assert fake_redis.ttls[f"session_meta:{account.id}"] >= settings.device_session_idle_days * DAY


# ---------------------------------------------------------------------------
# The trade
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_a_trade_renews_the_same_session_and_rotates_the_credential(fake_redis, policy):
    account = _account()
    token, device_token = await _phone_sign_in(account)
    first = jwt_hs256.decode(token)
    answer = await _trade(device_token, account)
    renewed = jwt_hs256.decode(answer.access_token)
    assert renewed["jti"] == first["jti"]
    assert renewed["sxp"] == first["sxp"]
    assert renewed["org"] == str(account.home_membership.organization_id)
    assert renewed["mid"] == str(account.home_membership.id)
    assert answer.device_token != device_token
    # The new access token is a working one.
    principal = await _resolve(answer.access_token, account)
    assert principal.id == account.id
    # And the rotated credential trades again.
    again = await _trade(answer.device_token, account)
    assert jwt_hs256.decode(again.access_token)["jti"] == first["jti"]


@pytest.mark.asyncio
async def test_a_trade_moves_the_idle_deadline(fake_redis, policy):
    account = _account()
    _, device_token = await _phone_sign_in(account)
    _, jti, _ = session_management.parse_device_token(device_token)
    record = _record(fake_redis, account, jti)
    record["dlx"] = str(int(time.time()) + 60)
    _write_record(fake_redis, account, jti, record)
    await _trade(device_token, account)
    moved = int(_record(fake_redis, account, jti)["dlx"])
    assert moved >= int(time.time()) + settings.device_session_idle_days * DAY - 5


def _revocations(audit_stub) -> list[dict]:
    return [
        c.kwargs
        for c in audit_stub.await_args_list
        if c.kwargs.get("action") == "auth.session.revoked"
    ]


@pytest.mark.asyncio
async def test_a_lost_answer_is_retried_however_late(fake_redis, policy, no_auth_audit_write):
    account = _account()
    _, first = await _phone_sign_in(account)
    # The trade rotated the credential, but its answer never reached the phone.
    lost = (await _trade(first, account)).device_token
    # A day later the phone sends the credential it still holds: a retry, not
    # a copy, since nothing has ever presented the secret that was lost.
    _, jti, _ = session_management.parse_device_token(first)
    record = _record(fake_redis, account, jti)
    record["drt"] = str(int(time.time()) - DAY)
    _write_record(fake_redis, account, jti, record)
    answer = await _trade(first, account)
    assert answer.device_token not in (first, lost)
    assert _revocations(no_auth_audit_write) == []
    # The phone carries on from the new credential.
    assert (await _trade(answer.device_token, account)).access_token
    # The undelivered secret was retired: whoever presents it holds a copy.
    with pytest.raises(HTTPException) as exc:
        await _trade(lost, account)
    assert exc.value.status_code == 401
    assert await session_management.list_sessions(account.id) == []
    assert _revocations(no_auth_audit_write)[0]["details"]["reason"] == "device_token_reused"


@pytest.mark.asyncio
async def test_a_retired_credential_ends_the_session(fake_redis, policy, no_auth_audit_write):
    account = _account()
    _, first = await _phone_sign_in(account)
    second = (await _trade(first, account)).device_token
    third = (await _trade(second, account)).device_token
    # `first` was retired when `second` was presented: a copy.
    with pytest.raises(HTTPException) as exc:
        await _trade(first, account)
    assert exc.value.status_code == 401
    # The session is over for the copy and for the phone.
    assert await session_management.list_sessions(account.id) == []
    with pytest.raises(HTTPException) as exc:
        await _trade(third, account)
    assert exc.value.status_code == 401
    revoked = _revocations(no_auth_audit_write)
    assert len(revoked) == 1
    assert revoked[0]["details"]["reason"] == "device_token_reused"


@pytest.mark.asyncio
async def test_a_copy_used_first_is_caught_when_the_phone_returns(
    fake_redis, policy, no_auth_audit_write
):
    account = _account()
    _, credential = await _phone_sign_in(account)
    # A copy of the phone's credential is traded first.
    thief = (await _trade(credential, account)).device_token
    # The phone presents the same credential: read as a lost answer, so it
    # gets in, and the thief's secret is retired.
    phone = (await _trade(credential, account)).device_token
    # The thief's next trade presents a retired secret and ends the session.
    with pytest.raises(HTTPException) as exc:
        await _trade(thief, account)
    assert exc.value.status_code == 401
    with pytest.raises(HTTPException):
        await _trade(phone, account)
    assert _revocations(no_auth_audit_write)


@pytest.mark.asyncio
async def test_the_history_is_bounded(fake_redis, policy):
    account = _account()
    _, credential = await _phone_sign_in(account)
    # Under the per-account trade budget (12 a minute).
    for _ in range(session_management.DEVICE_SECRET_HISTORY + 3):
        credential = (await _trade(credential, account)).device_token
    _, jti, _ = session_management.parse_device_token(credential)
    history = _record(fake_redis, account, jti)["dhx"].split(",")
    assert len(history) == session_management.DEVICE_SECRET_HISTORY


@pytest.mark.asyncio
async def test_a_trade_while_the_record_is_being_written_asks_to_try_again(fake_redis, policy):
    from app.redis import claim_lock, release_lock

    account = _account()
    token, device_token = await _phone_sign_in(account)
    _, jti, _ = session_management.parse_device_token(device_token)
    key = f"session_lock:{account.id}:{jti}"
    owner = await claim_lock(key, 10)
    try:
        with pytest.raises(HTTPException) as exc:
            await _trade(device_token, account)
        assert exc.value.status_code == 503
        # The renewal waits its turn the same way, rather than writing over a
        # rotation it read before (decisions §796).
        principal = await _resolve(token, account)
        with pytest.raises(HTTPException) as exc:
            await auth_api.renew_session(
                request=_request(), user=principal, db=_fake_db(account=account)
            )
        assert exc.value.status_code == 503
    finally:
        await release_lock(key, owner)
    # Nothing changed: the same credential still trades, and the lock is free.
    assert (await _trade(device_token, account)).access_token
    assert key not in fake_redis.strings


@pytest.mark.asyncio
async def test_a_renewal_keeps_the_rotated_credential(fake_redis, policy):
    account = _account()
    token, first = await _phone_sign_in(account)
    second = (await _trade(first, account)).device_token
    _, jti, _ = session_management.parse_device_token(first)
    digest = _record(fake_redis, account, jti)["dsh"]
    principal = await _resolve(token, account)
    await auth_api.renew_session(request=_request(), user=principal, db=_fake_db(account=account))
    assert _record(fake_redis, account, jti)["dsh"] == digest
    assert (await _trade(second, account)).access_token


@pytest.mark.asyncio
async def test_trades_are_metered_per_account(fake_redis, policy):
    account = _account()
    _, device_token = await _phone_sign_in(account)
    user_id, jti, _ = session_management.parse_device_token(device_token)
    guess = session_management.device_token(user_id, jti, "guessed")
    for _ in range(auth_api.DEVICE_SESSION_ACCOUNT_RATE_LIMIT_PER_MINUTE):
        with pytest.raises(HTTPException) as exc:
            await _trade(guess, account)
        assert exc.value.status_code == 401
    with pytest.raises(HTTPException) as exc:
        await _trade(device_token, account)
    assert exc.value.status_code == 429


@pytest.mark.asyncio
async def test_a_session_with_no_recorded_client_is_not_traded(fake_redis, policy):
    account = _account()
    _, device_token = await _phone_sign_in(account)
    _, jti, _ = session_management.parse_device_token(device_token)
    record = _record(fake_redis, account, jti)
    del record["uah"]
    _write_record(fake_redis, account, jti, record)
    with pytest.raises(HTTPException) as exc:
        await _trade(device_token, account)
    assert _refusal(exc) == "client_unverifiable"


@pytest.mark.asyncio
async def test_a_sign_in_drops_the_records_of_ended_sessions(fake_redis, policy):
    account = _account()
    token, _ = await _phone_sign_in(account, device_session=False)
    ended = jwt_hs256.decode(token)["jti"]
    record = _record(fake_redis, account, ended)
    record["exp"] = str(int(time.time()) - 1)
    _write_record(fake_redis, account, ended, record)
    await _phone_sign_in(account)
    assert ended not in fake_redis.hashes[f"session_meta:{account.id}"]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "credential",
    [
        "",
        "not-a-credential",
        "fdv1.not-a-uuid.jti.secret",
        f"fdv2.{uuid.uuid4()}.jti.secret",
        f"fdv1.{uuid.uuid4()}.jti.secret.extra",
        "fdv1." + "x" * 300,
    ],
)
async def test_a_malformed_credential_is_the_ended_session(fake_redis, policy, credential):
    account = _account()
    with pytest.raises((HTTPException, ValueError)) as exc:
        await _trade(credential, account)
    if isinstance(exc.value, HTTPException):
        assert exc.value.status_code == 401


@pytest.mark.asyncio
async def test_a_wrong_secret_is_refused(fake_redis, policy):
    account = _account()
    _, device_token = await _phone_sign_in(account)
    user_id, jti, _ = session_management.parse_device_token(device_token)
    forged = session_management.device_token(user_id, jti, "guessed")
    with pytest.raises(HTTPException) as exc:
        await _trade(forged, account)
    assert exc.value.status_code == 401
    # A guess is not a reuse: the real phone keeps its session.
    assert (await _trade(device_token, account)).access_token


@pytest.mark.asyncio
async def test_an_ordinary_session_has_no_credential_to_trade(fake_redis, policy):
    account = _account()
    token, _ = await _phone_sign_in(account, device_session=False)
    jti = jwt_hs256.decode(token)["jti"]
    secret, digest = session_management.new_device_secret()
    # Even a record carrying a digest is not a device session without the flag.
    record = _record(fake_redis, account, jti)
    record["dsh"] = digest
    _write_record(fake_redis, account, jti, record)
    with pytest.raises(HTTPException) as exc:
        await _trade(session_management.device_token(account.id, jti, secret), account)
    assert exc.value.status_code == 401


@pytest.mark.asyncio
async def test_a_logged_out_session_is_not_traded(fake_redis, policy):
    account = _account()
    token, device_token = await _phone_sign_in(account)
    await auth_api.logout(_request(), authorization=f"Bearer {token}")
    with pytest.raises(HTTPException) as exc:
        await _trade(device_token, account)
    assert exc.value.status_code == 401


@pytest.mark.asyncio
async def test_a_revoked_session_is_not_traded(fake_redis, policy):
    account = _account()
    _, device_token = await _phone_sign_in(account)
    # A password change, an admin, SCIM and erasure all end sessions this way.
    await session_management.revoke_user_sessions(account.id)
    with pytest.raises(HTTPException) as exc:
        await _trade(device_token, account)
    assert exc.value.status_code == 401


@pytest.mark.asyncio
@pytest.mark.parametrize("deadline", ["dlx", "sxp"])
async def test_a_session_past_either_deadline_is_not_traded(fake_redis, policy, deadline):
    account = _account()
    _, device_token = await _phone_sign_in(account)
    _, jti, _ = session_management.parse_device_token(device_token)
    record = _record(fake_redis, account, jti)
    record[deadline] = str(int(time.time()) - 1)
    _write_record(fake_redis, account, jti, record)
    with pytest.raises(HTTPException) as exc:
        await _trade(device_token, account)
    assert exc.value.status_code == 401


@pytest.mark.asyncio
async def test_lowering_the_device_limit_shortens_live_sessions(fake_redis, policy):
    account = _account()
    _, device_token = await _phone_sign_in(account)
    _, jti, _ = session_management.parse_device_token(device_token)
    record = _record(fake_redis, account, jti)
    issued = int(time.time()) - 10 * DAY
    fake_redis.zsets[f"active_jtis:{account.id}"] = [(float(issued), jti)]
    _write_record(fake_redis, account, jti, record)
    with patch.object(settings, "device_session_absolute_days", 5):
        with pytest.raises(HTTPException) as exc:
            await _trade(device_token, account)
    assert exc.value.status_code == 401


@pytest.mark.asyncio
async def test_a_deactivated_account_is_not_traded(fake_redis, policy):
    account = _account()
    _, device_token = await _phone_sign_in(account)
    account.is_active = False
    with pytest.raises(HTTPException) as exc:
        await _trade(device_token, account)
    assert exc.value.status_code == 401


@pytest.mark.asyncio
async def test_an_ended_membership_is_not_traded(fake_redis, policy):
    account = _account()
    _, device_token = await _phone_sign_in(account)
    account.home_membership.is_active = False
    with pytest.raises(HTTPException) as exc:
        await _trade(device_token, account)
    assert exc.value.status_code == 401


@pytest.mark.asyncio
async def test_a_trade_from_another_client_class_is_refused(fake_redis, policy):
    account = _account()
    _, device_token = await _phone_sign_in(account, user_agent=ANDROID_UA)
    with pytest.raises(HTTPException) as exc:
        await _trade(device_token, account, user_agent=UA)
    assert _refusal(exc) == "client_changed"


@pytest.mark.asyncio
async def test_a_trade_is_refused_once_password_sign_in_is_closed(fake_redis, policy):
    account = _account()
    _, device_token = await _phone_sign_in(account)
    policy.sso_only = True
    with pytest.raises(HTTPException) as exc:
        await _trade(device_token, account)
    assert _refusal(exc) == "password_sign_in_closed"


@pytest.mark.asyncio
async def test_a_password_only_trade_is_refused_once_a_second_factor_is_required(
    fake_redis, policy
):
    account = _account()
    _, device_token = await _phone_sign_in(account)
    with patch.object(settings, "mfa_enabled", True):
        policy.org_settings = {"mfa": {"required": True}}
        with pytest.raises(HTTPException) as exc:
            await _trade(device_token, account)
    assert _refusal(exc) == "second_factor_required"


@pytest.mark.asyncio
async def test_in_app_renewal_moves_the_idle_deadline_too(fake_redis, policy):
    account = _account()
    token, device_token = await _phone_sign_in(account)
    _, jti, _ = session_management.parse_device_token(device_token)
    record = _record(fake_redis, account, jti)
    record["dlx"] = str(int(time.time()) + 60)
    _write_record(fake_redis, account, jti, record)
    principal = await _resolve(token, account)
    await auth_api.renew_session(request=_request(), user=principal, db=_fake_db(account=account))
    moved = int(_record(fake_redis, account, jti)["dlx"])
    assert moved >= int(time.time()) + settings.device_session_idle_days * DAY - 5
    # And the renewal keeps the device session's deadline, not the web's.
    assert int(_record(fake_redis, account, jti)["sxp"]) > (
        int(time.time()) + settings.session_absolute_max_minutes * 60
    )


@pytest.mark.asyncio
async def test_a_revocation_blocklists_for_the_device_deadline(fake_redis, policy):
    account = _account()
    _, device_token = await _phone_sign_in(account)
    _, jti, _ = session_management.parse_device_token(device_token)
    await session_management.revoke_user_sessions(account.id)
    # A trade or renewal racing the revocation re-mints the same JTI, up to
    # the device deadline, so the entry lasts that long.
    assert (
        fake_redis.ttls[f"token:blocked:{jti}"] >= settings.device_session_absolute_days * DAY - 5
    )


# ---------------------------------------------------------------------------
# The push registration follows the device session (decisions §807)
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_a_device_sessions_push_registration_outlives_its_access_tokens(fake_redis, policy):
    """A push registration is stamped with the session's JTI and sent to
    while `session_is_live`. A device session's access tokens expire every
    half hour and each trade keeps the JTI, so the registration stays live
    through an idle phone and through every trade, up to the idle deadline."""
    from app.services import notification_dispatch as nd

    account = _account()
    token, device_token = await _phone_sign_in(account)
    jti = jwt_hs256.decode(token)["jti"]
    assert await nd._push_session_state(account.id, jti) == "live"

    # The access token has run out on a phone left on a desk.
    record = _record(fake_redis, account, jti)
    record["exp"] = str(int(time.time()) - 60)
    _write_record(fake_redis, account, jti, record)
    assert await session_management.session_is_live(account.id, jti) is True

    answer = await _trade(device_token, account)
    assert jwt_hs256.decode(answer.access_token)["jti"] == jti
    assert await nd._push_session_state(account.id, jti) == "live"
    again = await _trade(answer.device_token, account)
    assert jwt_hs256.decode(again.access_token)["jti"] == jti
    assert await nd._push_session_state(account.id, jti) == "live"


@pytest.mark.asyncio
@pytest.mark.parametrize("ending", ["logout", "revoked", "idle", "absolute", "lowered"])
async def test_a_device_sessions_push_registration_ends_with_it(fake_redis, policy, ending):
    from app.services import notification_dispatch as nd

    account = _account()
    token, _device_token = await _phone_sign_in(account)
    jti = jwt_hs256.decode(token)["jti"]
    lowered = None
    if ending == "logout":
        await auth_api.logout(_request(), authorization=f"Bearer {token}")
    elif ending == "revoked":
        await session_management.revoke_user_sessions(account.id)
    elif ending in ("idle", "absolute"):
        record = _record(fake_redis, account, jti)
        record["dlx" if ending == "idle" else "sxp"] = str(int(time.time()) - 1)
        _write_record(fake_redis, account, jti, record)
    else:
        fake_redis.zsets[f"active_jtis:{account.id}"] = [(float(time.time() - 10 * DAY), jti)]
        lowered = patch.object(settings, "device_session_absolute_days", 5)
        lowered.start()
    try:
        assert await session_management.session_is_live(account.id, jti) is False
        assert await nd._push_session_state(account.id, jti) == "ended"
    finally:
        if lowered is not None:
            lowered.stop()


# ---------------------------------------------------------------------------
# A workspace's own device-session policy (decisions §818)
# ---------------------------------------------------------------------------


def _ws_policy(**block) -> dict:
    return {"security": {"device_sessions": block}}


@pytest.mark.asyncio
async def test_a_workspace_that_turned_device_sessions_off_gets_none(fake_redis, policy):
    policy.org_settings = _ws_policy(enabled=False)
    account = _account()
    token, device_token = await _phone_sign_in(account)
    assert device_token is None
    claims = jwt_hs256.decode(token)
    # An ordinary session: the web's absolute limit, no device record.
    assert claims["sxp"] <= int(time.time()) + settings.session_absolute_max_minutes * 60 + 5
    assert "dev" not in _record(fake_redis, account, claims["jti"])


@pytest.mark.asyncio
async def test_an_unreadable_policy_block_reads_as_off(fake_redis, policy):
    policy.org_settings = _ws_policy(enabled="yes")
    _, device_token = await _phone_sign_in(_account())
    assert device_token is None


@pytest.mark.asyncio
async def test_shortened_limits_bind_at_sign_in(fake_redis, policy):
    policy.org_settings = _ws_policy(enabled=True, idle_days=2, absolute_days=7)
    account = _account()
    before = int(time.time())
    token, device_token = await _phone_sign_in(account)
    assert device_token is not None
    claims = jwt_hs256.decode(token)
    assert before + 7 * DAY <= claims["sxp"] <= before + 7 * DAY + 5
    record = _record(fake_redis, account, claims["jti"])
    assert int(record["sxp"]) <= before + 7 * DAY + 5
    assert before + 2 * DAY <= int(record["dlx"]) <= before + 2 * DAY + 5


@pytest.mark.asyncio
async def test_a_workspace_cannot_lengthen_the_platform_limits(fake_redis, policy):
    # A stored value above the platform's (saved before the operator lowered
    # it) reads as the platform's.
    policy.org_settings = _ws_policy(enabled=True, idle_days=500, absolute_days=500)
    account = _account()
    before = int(time.time())
    token, _ = await _phone_sign_in(account)
    claims = jwt_hs256.decode(token)
    assert claims["sxp"] <= before + settings.device_session_absolute_days * DAY + 5
    record = _record(fake_redis, account, claims["jti"])
    assert int(record["dlx"]) <= before + settings.device_session_idle_days * DAY + 5


@pytest.mark.asyncio
async def test_turning_device_sessions_off_refuses_an_open_one_at_its_next_trade(
    fake_redis, policy
):
    account = _account()
    _, device_token = await _phone_sign_in(account)
    policy.org_settings = _ws_policy(enabled=False)
    with pytest.raises(HTTPException) as exc:
        await _trade(device_token, account)
    assert _refusal(exc) == "device_sessions_off"


@pytest.mark.asyncio
async def test_turning_device_sessions_off_refuses_an_in_app_renewal(fake_redis, policy):
    account = _account()
    token, _ = await _phone_sign_in(account)
    principal = await _resolve(token, account)
    policy.org_settings = _ws_policy(enabled=False)
    with pytest.raises(HTTPException) as exc:
        await auth_api.renew_session(
            request=_request(), user=principal, db=_fake_db(account=account)
        )
    assert _refusal(exc) == "device_sessions_off"


@pytest.mark.asyncio
async def test_a_shorter_absolute_limit_ends_an_older_session_at_its_next_trade(fake_redis, policy):
    account = _account()
    _, device_token = await _phone_sign_in(account)
    _, jti, _ = session_management.parse_device_token(device_token)
    # Signed in ten days ago; the workspace now allows seven.
    fake_redis.zsets[f"active_jtis:{account.id}"] = [(float(int(time.time()) - 10 * DAY), jti)]
    policy.org_settings = _ws_policy(enabled=True, absolute_days=7)
    with pytest.raises(HTTPException) as exc:
        await _trade(device_token, account)
    assert _refusal(exc) == "device_session_expired"


@pytest.mark.asyncio
async def test_a_shorter_idle_limit_is_measured_from_the_last_use(fake_redis, policy):
    account = _account()
    _, device_token = await _phone_sign_in(account)
    _, jti, _ = session_management.parse_device_token(device_token)
    issued = int(time.time()) - 5 * DAY
    fake_redis.zsets[f"active_jtis:{account.id}"] = [(float(issued), jti)]
    record = _record(fake_redis, account, jti)
    # Last used three days ago; the workspace now signs out after two idle.
    record["rnw"] = str(int(time.time()) - 3 * DAY)
    _write_record(fake_redis, account, jti, record)
    policy.org_settings = _ws_policy(enabled=True, idle_days=2)
    with pytest.raises(HTTPException) as exc:
        await _trade(device_token, account)
    assert _refusal(exc) == "device_session_expired"


@pytest.mark.asyncio
async def test_a_shortened_policy_still_trades_within_it_and_caps_the_deadline(fake_redis, policy):
    account = _account()
    _, device_token = await _phone_sign_in(account)
    _, jti, _ = session_management.parse_device_token(device_token)
    issued = int(time.time()) - DAY
    fake_redis.zsets[f"active_jtis:{account.id}"] = [(float(issued), jti)]
    policy.org_settings = _ws_policy(enabled=True, idle_days=2, absolute_days=7)
    answer = await _trade(device_token, account)
    assert jwt_hs256.decode(answer.access_token)["sxp"] <= issued + 7 * DAY
    record = _record(fake_redis, account, jti)
    assert int(record["sxp"]) <= issued + 7 * DAY
    assert int(record["dlx"]) <= int(time.time()) + 2 * DAY + 5


@pytest.mark.asyncio
async def test_push_liveness_reads_the_workspace_policy(fake_redis, policy):
    from app.services.device_session_policy import device_session_policy

    account = _account()
    _, device_token = await _phone_sign_in(account)
    _, jti, _ = session_management.parse_device_token(device_token)
    assert await session_management.session_is_live(account.id, jti, device_session_policy({}))
    off = device_session_policy(_ws_policy(enabled=False))
    assert not await session_management.session_is_live(account.id, jti, off)

# ruff: noqa: F811 -- shared fixtures imported from test_membership_preferences
"""Signing out removes the device's push registration from the workspace it
signs out of, in the sign-out request itself (#614, ``docs/decisions.md``
§751).

The phone sends ``DELETE /api/notifications/device-token`` before
``POST /api/auth/logout``, best effort. When that call is lost the workspace
kept the registration, and went on sending notification text to a phone
nobody was signed in on. So the sign-out names its own device, and:

* the workspace left stops pushing to it; the person's other workspace, where
  the same phone may be registered too, is untouched;
* another phone of the same person, registered since on the same platform,
  keeps its registration (a membership stores one device per platform, and
  the device id is what tells them apart);
* nothing a sign-out carries can stop it signing out.

Each case is read off what the dispatcher then sends, not off the column.
"""

from __future__ import annotations

import pytest

from app.api.deps import create_access_token_with_jti
from app.models.membership import Membership
from app.redis import block_token, is_token_blocked
from app.services import mfa
from app.services import notification_dispatch as nd
from tests.test_membership_preferences import bookkeeper, dispatch  # noqa: F401
from tests.test_membership_sessions import session_redis  # noqa: F401

pytestmark = pytest.mark.asyncio

PHONE = {"token": "fid-this-phone", "platform": "ios"}


@pytest.fixture(autouse=True)
def _ended_sessions_are_not_live(dispatch, monkeypatch):
    """The dispatcher's session check, as far as a sign-out moves it: every
    ending blocklists the JTI (decisions §807). Patched after `dispatch`,
    whose stand-in treats every stamped session as live."""

    async def _live(_user_id, jti, _device_policy=None):
        return bool(jti) and not await is_token_blocked(jti)

    monkeypatch.setattr("app.services.session_management.session_is_live", _live)


@pytest.fixture
def signed_in_to_b(realdb, bookkeeper, session_redis, dispatch):
    """``(client, jti)``: the bookkeeper's session in workspace `b`, the
    workspace the phone is about to sign out of. `dispatch` points the
    out-of-request control sessions at the test database."""
    user_id, _a, membership_b = bookkeeper
    token, jti = create_access_token_with_jti(
        user_id, realdb.info("b").org_id, membership_id=membership_b
    )
    client = realdb.client(key="b", role=None)
    client.headers["Authorization"] = f"Bearer {token}"
    return client, jti


async def _store(realdb, membership_id, device_tokens: dict) -> None:
    """Write a membership's registrations directly."""
    async with realdb.control_sessionmaker()() as s:
        (await s.get(Membership, membership_id)).device_tokens = device_tokens
        await s.commit()


async def _register(client, body=PHONE) -> None:
    r = await client.post("/api/notifications/device-token", json=body)
    assert r.status_code == 200, r.text


async def test_signing_out_stops_that_workspaces_pushes_to_the_phone(
    realdb, bookkeeper, signed_in_to_b, dispatch
):
    """The unregister call never arrived; the sign-out did."""
    user_id, membership_a, _b = bookkeeper
    client, jti = signed_in_to_b
    async with client as c:
        await _register(c)
        # The person's tablet is registered in their other workspace.
        await _store(realdb, membership_a, {"ios": {"token": "fid-tablet", "jti": "tablet"}})
        assert (await dispatch("b", user_id))[2] == ["fid-this-phone"]

        r = await c.post("/api/auth/logout", json={"device": PHONE})
        assert r.status_code == 204, r.text

    assert await is_token_blocked(jti)
    # `b` writes the bell row and pushes nothing; `a` still reaches the tablet.
    rows, _emails, pushes = await dispatch("b", user_id)
    assert (rows, pushes) == (1, [])
    assert (await dispatch("a", user_id))[2] == ["fid-tablet"]


async def test_a_revoked_session_replayed_to_sign_out_still_takes_the_device(
    realdb, bookkeeper, signed_in_to_b, dispatch
):
    """The session was ended elsewhere (its jti blocklisted, as every
    revocation does) and the phone replays its refused token with the device.
    The sign-out records nothing new (decisions §786) but still removes the
    registration (decisions §752)."""
    user_id, _a, _b = bookkeeper
    client, jti = signed_in_to_b
    async with client as c:
        await _register(c)
        await block_token(jti, 600)
        r = await c.post("/api/auth/logout", json={"device": PHONE})
        assert r.status_code == 204, r.text

    assert await is_token_blocked(jti)
    assert (await dispatch("b", user_id))[2] == []


async def test_another_phone_registered_since_keeps_its_registration(
    realdb, bookkeeper, signed_in_to_b, dispatch
):
    """Two phones on one platform in one workspace: the membership holds the
    one that registered last, under its own session. The first phone signing
    out names its own id, which is no longer the one stored, and its session
    is not the one that registered it, so the second phone is still pushed."""
    user_id, _a, membership_b = bookkeeper
    client, jti = signed_in_to_b
    first_auth = client.headers["Authorization"]
    other_token, _other_jti = create_access_token_with_jti(
        user_id, realdb.info("b").org_id, membership_id=membership_b
    )
    async with client as c:
        await _register(c)
        # The second phone registers under its own session.
        c.headers["Authorization"] = f"Bearer {other_token}"
        await _register(c, {"token": "fid-other-phone", "platform": "ios"})
        c.headers["Authorization"] = first_auth
        r = await c.post("/api/auth/logout", json={"device": PHONE})
        assert r.status_code == 204, r.text

    assert await is_token_blocked(jti)
    assert (await dispatch("b", user_id))[2] == ["fid-other-phone"]


async def test_a_platform_alone_still_takes_the_sessions_own_device(
    realdb, bookkeeper, signed_in_to_b, dispatch
):
    """A bare platform names no device, so the sign-out removes nothing from
    the row; the registration records its session, and the dispatcher drops
    it instead of sending once that session has ended (decisions §807)."""
    user_id, _a, _b = bookkeeper
    client, jti = signed_in_to_b
    async with client as c:
        await _register(c)
        r = await c.post("/api/auth/logout", json={"device": {"platform": "ios"}})
        assert r.status_code == 204, r.text

    assert await is_token_blocked(jti)
    assert (await dispatch("b", user_id))[2] == []


@pytest.mark.parametrize(
    "request_kwargs",
    [
        {},
        {"json": {}},
        {"json": {"device": None}},
        {"json": {"device": {"token": "fid-this-phone", "platform": "web"}}},
        {"json": {"device": "fid-this-phone"}},
        {"json": ["fid-this-phone"]},
        {"content": b"{not json", "headers": {"Content-Type": "application/json"}},
        {"content": b" " * (64 * 1024), "headers": {"Content-Type": "application/json"}},
    ],
    ids=["no-body", "empty", "null", "bad-platform", "not-an-object", "a-list", "not-json", "huge"],
)
async def test_nothing_in_the_body_stops_the_sign_out(
    realdb, bookkeeper, signed_in_to_b, dispatch, request_kwargs
):
    """The web app sends `{}` and older clients send nothing. A body this
    route cannot read is a sign-out that names no device: the session ends
    all the same, and the workspace stops pushing to the phone because the
    registration's session has ended (decisions §807), not because the
    sign-out touched it."""
    user_id, _a, _b = bookkeeper
    client, jti = signed_in_to_b
    async with client as c:
        await _register(c)
        r = await c.post("/api/auth/logout", **request_kwargs)
        assert r.status_code == 204, r.text

    assert await is_token_blocked(jti)
    assert (await dispatch("b", user_id))[2] == []


async def test_a_failure_to_unregister_does_not_stop_the_sign_out(
    realdb, bookkeeper, signed_in_to_b, dispatch, monkeypatch, caplog
):
    user_id, _a, _b = bookkeeper
    client, jti = signed_in_to_b

    async def _down(*_a, **_kw):
        raise RuntimeError("fid-this-phone")

    async with client as c:
        await _register(c)
        monkeypatch.setattr(nd, "drop_stale_device_token", _down)
        r = await c.post("/api/auth/logout", json={"device": PHONE})
        assert r.status_code == 204, r.text

    assert await is_token_blocked(jti)
    # The failure was logged by its class, and the device id never reaches
    # the log, even inside an error's text.
    assert "unregistering the push device failed err=RuntimeError" in caplog.text
    assert "fid-this-phone" not in caplog.text


async def test_a_second_factor_challenge_unregisters_nothing(
    realdb, bookkeeper, signed_in_to_b, dispatch
):
    """A challenge token names the membership too, and is issued on the
    password alone. It is not a session, so it removes no device."""
    user_id, _a, membership_b = bookkeeper
    client, _jti = signed_in_to_b
    async with client as c:
        await _register(c)
        c.headers["Authorization"] = f"Bearer {mfa.create_challenge_token(user_id, membership_b)}"
        r = await c.post("/api/auth/logout", json={"device": PHONE})
        assert r.status_code == 204, r.text

    assert (await dispatch("b", user_id))[2] == ["fid-this-phone"]


async def test_a_sign_out_reaches_only_its_own_membership(
    realdb, bookkeeper, signed_in_to_b, dispatch
):
    """Signing out of `a` with the phone's id leaves `b`'s registration of
    that same phone alone: the membership is the token's, not the body's.
    (A registration removes the device from every other membership, so the
    two copies are stored directly: rows from before that rule.)"""
    user_id, membership_a, membership_b = bookkeeper
    client, _jti = signed_in_to_b
    async with client as c:
        await _register(c)
    await _store(realdb, membership_a, {"ios": {"token": PHONE["token"]}})
    token, _ = create_access_token_with_jti(
        user_id, realdb.info("a").org_id, membership_id=membership_a
    )
    async with realdb.client(key="a", role=None) as in_a:
        in_a.headers["Authorization"] = f"Bearer {token}"
        r = await in_a.post("/api/auth/logout", json={"device": PHONE})
        assert r.status_code == 204, r.text

    async with realdb.control_sessionmaker()() as s:
        assert (await s.get(Membership, membership_a)).device_tokens == {}
    assert (await dispatch("a", user_id))[2] == []
    assert (await dispatch("b", user_id))[2] == ["fid-this-phone"]

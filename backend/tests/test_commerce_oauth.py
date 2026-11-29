"""A commerce platform connected by OAuth consent (decisions §596).

`services/erp_oauth` is parameterised by settings block: a spec with
`settings_block="commerce"` lands in the commerce registry, its state names the
block (signed), the ONE callback route completes it in `settings.commerce`, and
the refresher's compare-and-swap writes the commerce block and sealed row. No
commerce platform in this build connects by OAuth, so these tests register a
spec for the `mock` platform; a platform with no spec still answers 501
(`test_commerce_sync.py`).

The provider's token endpoint is scripted by swapping `erp_oauth.httpx`, as in
`test_erp_oauth.py`.
"""

from __future__ import annotations

import hashlib
import json
import types
import uuid
from datetime import UTC, datetime, timedelta
from unittest.mock import MagicMock
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest
from sqlalchemy import select

from app.config import settings
from app.models.organization import Organization
from app.models.workflow import AuditLog
from app.services import erp_oauth, provider_credentials
from app.services.commerce_adapters import catalog as commerce_catalog
from app.services.erp_adapters.oauth_base import OAuthProviderSpec
from app.services.erp_adapters.quickbooks_online import QBO_OAUTH

PROVIDER = "mock"
STORE = "store-42"

SPEC = OAuthProviderSpec(
    key=PROVIDER,
    display_name="Mock OAuth commerce platform",
    authorize_url="https://commerce.example.test/oauth/authorize",
    token_url="https://commerce.example.test/oauth/token",
    revoke_url="https://commerce.example.test/oauth/revoke",
    scopes=("inventory.write",),
    # Any FEOH_ settings pair names the platform app; the test borrows the
    # QuickBooks pair and sets it below.
    client_id_setting="erp_qbo_client_id",
    client_secret_setting="erp_qbo_client_secret",
    external_tenant_id_param="store_id",
    settings_block="commerce",
)


def _resp(status: int, body: dict | None = None) -> MagicMock:
    r = MagicMock()
    r.status_code = status
    r.json = MagicMock(return_value=body or {})
    return r


class _ScriptedProvider:
    def __init__(self):
        self.calls: list[dict] = []
        self.handler = None

    def install(self, monkeypatch):
        provider = self

        class _Client:
            def __init__(self, *a, **kw):
                pass

            async def __aenter__(self):
                return self

            async def __aexit__(self, *exc):
                return False

            async def post(self, url, data=None, headers=None, auth=None, json=None):
                provider.calls.append({"url": url, "data": dict(data or {}), "json": json})
                return provider.handler(url, dict(data or {}))

        monkeypatch.setattr(
            erp_oauth,
            "httpx",
            types.SimpleNamespace(
                AsyncClient=_Client, BasicAuth=httpx.BasicAuth, HTTPError=httpx.HTTPError
            ),
        )
        return self


def _token_body(n: int = 1, *, expires_in: int = 3600) -> dict:
    return {
        "access_token": f"ACCESS-SECRET-{n}",
        "refresh_token": f"REFRESH-SECRET-{n}",
        "expires_in": expires_in,
    }


@pytest.fixture(autouse=True)
def _api_on_the_test_host(monkeypatch):
    monkeypatch.setattr(settings, "api_public_url", "http://test")


@pytest.fixture
def commerce_spec(monkeypatch):
    """Register SPEC for the mock platform, with a platform app configured."""
    monkeypatch.setattr(settings, "erp_qbo_client_id", "platform-client")
    monkeypatch.setattr(settings, "erp_qbo_client_secret", "platform-secret")
    erp_oauth.load_providers(erp_oauth.COMMERCE_BLOCK)
    monkeypatch.setitem(erp_oauth.COMMERCE_OAUTH_PROVIDERS, PROVIDER, SPEC)
    return SPEC


@pytest.fixture
def provider(monkeypatch):
    return _ScriptedProvider().install(monkeypatch)


_COOKIES: dict[str, str] = {}


def _state_of(url: str) -> str:
    return parse_qs(urlsplit(url).query)["state"][0]


async def _authorize(realdb, key: str = "a") -> str:
    async with realdb.client(key=key, role="admin") as c:
        resp = await c.get(f"/api/commerce/oauth/{PROVIDER}/authorize")
    assert resp.status_code == 200, resp.text
    url = resp.json()["authorize_url"]
    _COOKIES[_state_of(url)] = resp.cookies[erp_oauth.BROWSER_COOKIE]
    return url


async def _callback(realdb, params: dict, key: str = "a") -> httpx.Response:
    cookie = _COOKIES.get(params.get("state", ""))
    headers = {"Cookie": f"{erp_oauth.BROWSER_COOKIE}={cookie}"} if cookie else {}
    async with realdb.client(key=key, role=None) as c:
        return await c.get("/api/erp/oauth/callback", params=params, headers=headers)


async def _raw_settings(realdb, key: str = "a") -> dict:
    async with realdb.control_sessionmaker()() as s:
        org = (
            await s.execute(select(Organization).where(Organization.id == realdb.info(key).org_id))
        ).scalar_one()
        return dict(org.settings or {})


async def _sealed(realdb, block: str, key: str = "a") -> dict:
    async with realdb.control_sessionmaker()() as s:
        return await provider_credentials.load_secrets(realdb.info(key).org_id, block, db=s)


async def _audit(realdb, key: str = "a") -> list[AuditLog]:
    async with realdb.sessionmaker(key)() as s:
        return list(
            (await s.execute(select(AuditLog).where(AuditLog.action.like("organization.%"))))
            .scalars()
            .all()
        )


async def _connect(realdb, provider, *, key: str = "a"):
    provider.handler = lambda url, data: _resp(200, _token_body())
    state = _state_of(await _authorize(realdb, key))
    return await _callback(realdb, {"code": "AUTH-CODE-SECRET", "state": state, "store_id": STORE})


# ---------------------------------------------------------------------------
# state and spec (no database)
# ---------------------------------------------------------------------------


async def _mint(**overrides) -> str:
    kwargs = dict(
        org_id=uuid.uuid4(),
        org_slug="acme",
        user_id=uuid.uuid4(),
        provider=PROVIDER,
        client_source="platform",
        browser_nonce="browser-nonce",
        block=erp_oauth.COMMERCE_BLOCK,
    )
    kwargs.update(overrides)
    return await erp_oauth.create_state(**kwargs)


async def test_state_carries_its_settings_block():
    assert (await erp_oauth.consume_state(await _mint()))["block"] == "commerce"
    assert (await erp_oauth.consume_state(await _mint(block="erp")))["block"] == "erp"


async def test_a_state_minted_before_the_block_existed_is_an_erp_one():
    """In-flight ERP states from before §596 carry no `k`: still ERP."""
    state = await _mint(block="erp")
    body, _ = state.split(".")
    payload = json.loads(erp_oauth._unb64(body))
    payload.pop("k")
    legacy = erp_oauth._b64(json.dumps(payload, separators=(",", ":"), sort_keys=True).encode())
    r = await erp_oauth.app_redis.get_redis()
    await r.setex(
        f"{erp_oauth._STATE_PREFIX}{payload['n']}", 600, hashlib.sha256(legacy.encode()).hexdigest()
    )
    bound = await erp_oauth.consume_state(f"{legacy}.{erp_oauth._state_mac(legacy)}")
    assert bound["block"] == "erp"


async def test_re_pointing_a_state_at_another_block_breaks_the_signature():
    state = await _mint()
    body, mac = state.split(".")
    payload = json.loads(erp_oauth._unb64(body))
    payload["k"] = "erp"
    forged = erp_oauth._b64(json.dumps(payload, separators=(",", ":"), sort_keys=True).encode())
    with pytest.raises(erp_oauth.OAuthStateError) as exc:
        await erp_oauth.consume_state(f"{forged}.{mac}")
    assert exc.value.code == "invalid_state"


async def test_a_state_for_an_unknown_block_cannot_be_minted():
    with pytest.raises(ValueError):
        await _mint(block="payments")


def test_a_spec_names_a_known_block():
    with pytest.raises(ValueError):
        OAuthProviderSpec(
            key="x",
            display_name="x",
            authorize_url="https://x.test/a",
            token_url="https://x.test/t",
            revoke_url="https://x.test/r",
            scopes=(),
            client_id_setting="x",
            client_secret_setting="y",
            settings_block="payments",
        )


def test_registries_are_separate_per_block(commerce_spec):
    assert erp_oauth.load_providers(erp_oauth.COMMERCE_BLOCK)[PROVIDER] is SPEC
    assert PROVIDER not in erp_oauth.load_providers()
    assert QBO_OAUTH.key not in erp_oauth.load_providers(erp_oauth.COMMERCE_BLOCK)


def test_a_commerce_spec_never_uses_a_tenant_app(commerce_spec):
    """The commerce block has no tenant client-id slot: platform app only."""
    creds = erp_oauth.resolve_client_credentials(
        SPEC, {"type": PROVIDER, "client_id": "tenant", "client_secret": "s"}
    )
    assert creds is not None and creds.source == "platform"


def test_refresh_locks_are_per_block(commerce_spec):
    org_id = uuid.uuid4()
    assert erp_oauth.refresh_lock_key(SPEC, org_id) != erp_oauth.refresh_lock_key(QBO_OAUTH, org_id)
    assert erp_oauth.refresh_lock_key(QBO_OAUTH, org_id).endswith(f"{org_id}:{QBO_OAUTH.key}")


def test_a_save_cannot_write_the_consent_and_keeps_it_only_on_the_same_connection():
    stored = {"provider": "mock", "oauth": {"provider": "mock", "connection_id": "c"}}
    forged = commerce_catalog.merge_commerce_update({}, {"provider": "mock", "oauth": {"x": 1}})
    assert "oauth" not in forged
    kept = commerce_catalog.merge_commerce_update(stored, {"provider": "mock"})
    assert kept["oauth"] == stored["oauth"]
    moved = commerce_catalog.merge_commerce_update(
        stored, {"provider": "mock", "shop_domain": "other.example"}
    )
    assert "oauth" not in moved
    assert commerce_catalog.OAUTH_TOKEN_PATHS <= commerce_catalog.secrets_to_drop(stored, moved)
    assert not commerce_catalog.secrets_to_drop(stored, kept)


# ---------------------------------------------------------------------------
# authorize → callback → refresh (real control plane)
# ---------------------------------------------------------------------------


async def test_a_platform_without_an_oauth_spec_still_answers_501(realdb):
    async with realdb.client(key="a", role="admin") as c:
        resp = await c.get(f"/api/commerce/oauth/{PROVIDER}/authorize")
    assert resp.status_code == 501
    assert resp.json()["detail"]["code"] == "commerce_oauth_not_available"


async def test_authorize_is_admin_only(realdb, commerce_spec):
    async with realdb.client(key="a", role="ap_manager") as c:
        resp = await c.get(f"/api/commerce/oauth/{PROVIDER}/authorize")
    assert resp.status_code == 403


async def test_authorize_returns_the_consent_url_with_a_commerce_state(realdb, commerce_spec):
    url = await _authorize(realdb)
    parts = urlsplit(url)
    assert f"{parts.scheme}://{parts.netloc}{parts.path}" == SPEC.authorize_url
    q = parse_qs(parts.query)
    assert q["client_id"] == ["platform-client"]
    assert q["redirect_uri"] == ["http://test/api/erp/oauth/callback"]
    assert "platform-secret" not in url
    bound = await erp_oauth.consume_state(q["state"][0])
    assert bound["block"] == "commerce"
    assert bound["provider"] == PROVIDER
    assert bound["org_id"] == str(realdb.info("a").org_id)


async def test_callback_connects_the_commerce_block_and_seals_the_tokens(
    realdb, commerce_spec, provider
):
    resp = await _connect(realdb, provider)

    assert resp.status_code == 302
    location = resp.headers["location"]
    assert location.endswith(f"/organization?section=commerce&commerce_connected={PROVIDER}")
    for secret in ("ACCESS-SECRET", "REFRESH-SECRET", "AUTH-CODE-SECRET", "platform-secret"):
        assert secret not in location
    (call,) = provider.calls
    assert call["url"] == SPEC.token_url
    assert call["data"]["grant_type"] == "authorization_code"

    raw = await _raw_settings(realdb)
    assert "erp" not in raw or "oauth" not in (raw.get("erp") or {})
    commerce = raw["commerce"]
    assert commerce["provider"] == PROVIDER
    assert "SECRET" not in json.dumps(commerce)
    oauth = commerce["oauth"]
    assert oauth["provider"] == PROVIDER
    assert oauth["external_tenant_id"] == STORE
    assert oauth["org_id"] == str(realdb.info("a").org_id)
    assert oauth["client_source"] == "platform"
    sealed = await _sealed(realdb, "commerce")
    assert sealed == {
        "oauth.access_token": "ACCESS-SECRET-1",
        "oauth.refresh_token": "REFRESH-SECRET-1",
    }
    assert await _sealed(realdb, "erp") == {}

    rows = [r for r in await _audit(realdb) if r.action == "organization.commerce_connected"]
    assert len(rows) == 1
    assert rows[0].details["provider"] == PROVIDER
    assert "SECRET" not in json.dumps(rows[0].details)

    # The admin's settings read shows the consent, never a token, and does not
    # list the service-only token paths as admin-managed secrets.
    async with realdb.client(key="a", role="admin") as c:
        view = (await c.get("/api/commerce/settings")).json()
    # The consent reads as a flag: `connection_id` is the refresher's capability.
    assert view["settings"]["oauth"] == {"connected": True, "needs_reconnect": False}
    assert oauth["connection_id"] not in json.dumps(view)
    async with realdb.client(key="a", role="admin") as c:
        org_view = (await c.get("/api/organization")).json()
    assert oauth["connection_id"] not in json.dumps(org_view)
    assert view["secrets_set"] == []
    assert "SECRET" not in json.dumps(view)


async def test_a_commerce_state_cannot_complete_an_erp_connection(realdb, commerce_spec, provider):
    """A commerce-block state naming an ERP provider finds no spec in the
    commerce registry: nothing is exchanged and settings.erp is untouched."""
    async with realdb.client(key="a", role="admin") as c:
        resp = await c.get(f"/api/commerce/oauth/{PROVIDER}/authorize")
    cookie = resp.cookies[erp_oauth.BROWSER_COOKIE]
    state = await erp_oauth.create_state(
        org_id=realdb.info("a").org_id,
        org_slug=realdb.info("a").slug,
        user_id=realdb.info("a").users["admin"],
        provider=QBO_OAUTH.key,
        client_source="platform",
        browser_nonce=cookie,
        block=erp_oauth.COMMERCE_BLOCK,
    )
    _COOKIES[state] = cookie
    provider.handler = lambda url, data: _resp(200, _token_body())
    before = await _raw_settings(realdb)

    resp = await _callback(realdb, {"code": "c", "state": state, "realmId": "r", "store_id": STORE})

    assert resp.headers["location"].endswith(
        "/organization?section=commerce&commerce_error=unknown_provider"
    )
    assert provider.calls == []
    after = await _raw_settings(realdb)
    assert after.get("erp") == before.get("erp")
    assert after.get("commerce") == before.get("commerce")


async def test_an_erp_state_cannot_complete_a_commerce_connection(realdb, commerce_spec, provider):
    """The reverse: an ERP-block state naming the commerce-only key is refused
    by the ERP branch (no ERP spec) and writes nothing to settings.commerce."""
    async with realdb.client(key="a", role="admin") as c:
        resp = await c.get(f"/api/commerce/oauth/{PROVIDER}/authorize")
    cookie = resp.cookies[erp_oauth.BROWSER_COOKIE]
    state = await erp_oauth.create_state(
        org_id=realdb.info("a").org_id,
        org_slug=realdb.info("a").slug,
        user_id=realdb.info("a").users["admin"],
        provider=PROVIDER,
        client_source="platform",
        browser_nonce=cookie,
    )
    _COOKIES[state] = cookie
    provider.handler = lambda url, data: _resp(200, _token_body())

    resp = await _callback(realdb, {"code": "c", "state": state, "store_id": STORE})

    assert "section=erp" in resp.headers["location"]
    assert "erp_error=unknown_provider" in resp.headers["location"]
    assert provider.calls == []
    assert "commerce" not in await _raw_settings(realdb)
    assert await _sealed(realdb, "commerce") == {}


async def test_an_expired_token_is_refreshed_and_rotated_in_the_commerce_block(
    realdb, commerce_spec, provider
):
    await _connect(realdb, provider)
    raw = await _raw_settings(realdb)
    # Age the stored consent so the next call must refresh.
    oauth = raw["commerce"]["oauth"]
    past = (datetime.now(UTC) - timedelta(minutes=5)).isoformat()
    async with realdb.control_sessionmaker()() as s:
        org = (
            await s.execute(select(Organization).where(Organization.id == realdb.info("a").org_id))
        ).scalar_one()
        org.settings = {
            **raw,
            "commerce": {**raw["commerce"], "oauth": {**oauth, "expires_at": past}},
        }
        await s.commit()
    provider.calls.clear()
    provider.handler = lambda url, data: _resp(200, _token_body(2))

    # What an OAuth commerce adapter holds: its resolved settings.commerce.
    config = {"provider": PROVIDER, "oauth": {**oauth, "expires_at": past}}
    token = await erp_oauth.get_access_token(SPEC, config)

    assert token == "ACCESS-SECRET-2"
    (call,) = provider.calls
    assert call["data"] == {"grant_type": "refresh_token", "refresh_token": "REFRESH-SECRET-1"}
    assert await _sealed(realdb, "commerce") == {
        "oauth.access_token": "ACCESS-SECRET-2",
        "oauth.refresh_token": "REFRESH-SECRET-2",
    }
    stored = (await _raw_settings(realdb))["commerce"]["oauth"]
    assert datetime.fromisoformat(stored["expires_at"]) > datetime.now(UTC)
    assert stored["connection_id"] == oauth["connection_id"]
    assert "SECRET" not in json.dumps(await _raw_settings(realdb))
    # Fresh now: a second call does not refresh again.
    assert await erp_oauth.get_access_token(SPEC, config) == "ACCESS-SECRET-2"
    assert len(provider.calls) == 1


async def test_a_refused_refresh_marks_the_commerce_connection_for_reconnect(
    realdb, commerce_spec, provider
):
    await _connect(realdb, provider)
    oauth = (await _raw_settings(realdb))["commerce"]["oauth"]
    provider.handler = lambda url, data: _resp(400, {"error": "invalid_grant"})

    with pytest.raises(erp_oauth.ErpNotConnectedError) as exc:
        await erp_oauth.get_access_token(
            SPEC, {"provider": PROVIDER, "oauth": oauth}, force_refresh=True
        )

    assert exc.value.block == "commerce"
    assert "Commerce" in str(exc.value)
    stored = (await _raw_settings(realdb))["commerce"]["oauth"]
    assert stored["needs_reconnect"] is True


async def test_a_save_to_another_destination_drops_the_consent_and_its_tokens(
    realdb, commerce_spec, provider
):
    await _connect(realdb, provider)
    async with realdb.client(key="a", role="admin") as c:
        shaped = await c.put(
            "/api/commerce/settings",
            json={"settings": {"provider": PROVIDER, "oauth": {"provider": "forged"}}},
        )
        assert shaped.status_code == 422  # the schema takes scalars only
        same = await c.put(
            "/api/commerce/settings",
            json={"settings": {"provider": PROVIDER, "oauth": "forged"}},
        )
        assert same.status_code == 200, same.text
        kept = (await _raw_settings(realdb))["commerce"]["oauth"]
        assert kept["provider"] == PROVIDER  # the forged value was not written
        assert set(await _sealed(realdb, "commerce")) == set(commerce_catalog.OAUTH_TOKEN_PATHS)

        moved = await c.put(
            "/api/commerce/settings",
            json={"settings": {"provider": PROVIDER, "shop_domain": "other.example"}},
        )
        assert moved.status_code == 200, moved.text
    assert "oauth" not in (await _raw_settings(realdb))["commerce"]
    assert await _sealed(realdb, "commerce") == {}


async def test_disconnect_revokes_the_grant_and_clears_the_tokens(realdb, commerce_spec, provider):
    await _connect(realdb, provider)
    provider.calls.clear()
    provider.handler = lambda url, data: _resp(200, {})
    async with realdb.client(key="a", role="admin") as c:
        resp = await c.delete("/api/commerce/settings")
    assert resp.status_code == 204
    (call,) = provider.calls
    assert call["url"] == SPEC.revoke_url
    assert call["data"]["token"] == "REFRESH-SECRET-1"
    assert "commerce" not in await _raw_settings(realdb)
    assert await _sealed(realdb, "commerce") == {}


# ---------------------------------------------------------------------------
# A refused state lands on the section it was minted for (decisions §605)
# ---------------------------------------------------------------------------


async def test_a_refused_state_carries_its_signed_block():
    """The block rides on the error only where the signature verified."""
    state = await _mint()
    await erp_oauth.consume_state(state)
    with pytest.raises(erp_oauth.OAuthStateError) as exc:
        await erp_oauth.consume_state(state)
    assert (exc.value.code, exc.value.org_slug, exc.value.block) == (
        "state_expired",
        "acme",
        "commerce",
    )

    body, mac = (await _mint()).split(".")
    payload = json.loads(erp_oauth._unb64(body))
    payload["k"] = "erp"
    forged = erp_oauth._b64(json.dumps(payload, separators=(",", ":")).encode())
    with pytest.raises(erp_oauth.OAuthStateError) as exc:
        await erp_oauth.consume_state(f"{forged}.{mac}")
    assert (exc.value.org_slug, exc.value.block) == (None, "erp")


async def test_a_replayed_commerce_state_lands_on_the_commerce_section(
    realdb, commerce_spec, provider
):
    provider.handler = lambda url, data: _resp(200, _token_body())
    state = _state_of(await _authorize(realdb))
    params = {"code": "AUTH-CODE-SECRET", "state": state, "store_id": STORE}
    assert (await _callback(realdb, params)).status_code == 302

    replay = await _callback(realdb, params)

    assert replay.status_code == 302
    assert replay.headers["location"].endswith(
        "/organization?section=commerce&commerce_error=state_expired"
    )
    assert len(provider.calls) == 1  # the replay never reached the provider


# ---------------------------------------------------------------------------
# One store, one tenant (decisions §605)
# ---------------------------------------------------------------------------


async def test_a_store_connected_to_another_tenant_is_refused(realdb, commerce_spec, provider):
    first = await _connect(realdb, provider, key="a")
    assert first.headers["location"].endswith(f"commerce_connected={PROVIDER}")

    provider.handler = lambda url, data: _resp(200, _token_body(2))
    state = _state_of(await _authorize(realdb, "b"))
    resp = await _callback(
        realdb, {"code": "AUTH-CODE-SECRET", "state": state, "store_id": STORE}, key="b"
    )

    assert resp.status_code == 302
    assert resp.headers["location"].endswith(
        "/organization?section=commerce&commerce_error=already_linked"
    )
    assert "oauth" not in ((await _raw_settings(realdb, "b")).get("commerce") or {})
    assert await _sealed(realdb, "commerce", key="b") == {}
    assert not [
        r for r in await _audit(realdb, "b") if r.action == "organization.commerce_connected"
    ]
    # The first tenant keeps its store.
    assert (await _raw_settings(realdb, "a"))["commerce"]["oauth"]["external_tenant_id"] == STORE


async def test_the_same_tenant_may_reconnect_its_own_store(realdb, commerce_spec, provider):
    await _connect(realdb, provider)
    provider.handler = lambda url, data: _resp(200, _token_body(2))
    state = _state_of(await _authorize(realdb))
    resp = await _callback(realdb, {"code": "c2", "state": state, "store_id": STORE})
    assert resp.headers["location"].endswith(f"commerce_connected={PROVIDER}")
    assert (await _sealed(realdb, "commerce"))["oauth.access_token"] == "ACCESS-SECRET-2"


async def test_a_store_claim_in_flight_elsewhere_is_refused(realdb, commerce_spec, provider):
    """Another tenant's connect holding the store's claim lock: refused rather
    than racing it past the check."""
    provider.handler = lambda url, data: _resp(200, _token_body())
    state = _state_of(await _authorize(realdb))
    async with erp_oauth.realm_claim(PROVIDER, STORE, block=erp_oauth.COMMERCE_BLOCK) as held:
        assert held
        resp = await _callback(realdb, {"code": "c", "state": state, "store_id": STORE})
    assert resp.headers["location"].endswith("commerce_error=already_linked")
    assert "commerce" not in await _raw_settings(realdb)


async def test_the_store_index_refuses_what_the_claim_check_missed(
    realdb, commerce_spec, provider, monkeypatch
):
    """The race the Redis claim cannot close (Redis restarted mid-connect, the
    lock's TTL lapsing on a slow commit): the check under the row lock sees
    no other tenant, and the control-plane unique index (migration 0154,
    decisions §613) refuses the write instead. Nothing is saved, sealed or
    audited for the second tenant."""
    import app.api.erp_oauth as erp_oauth_api

    await _connect(realdb, provider, key="a")

    async def _missed(*args, **kwargs):
        return False

    monkeypatch.setattr(erp_oauth_api, "_realm_claimed_elsewhere", _missed)
    provider.handler = lambda url, data: _resp(200, _token_body(2))
    state = _state_of(await _authorize(realdb, "b"))
    resp = await _callback(
        realdb, {"code": "AUTH-CODE-SECRET", "state": state, "store_id": STORE}, key="b"
    )

    assert resp.status_code == 302
    assert resp.headers["location"].endswith(
        "/organization?section=commerce&commerce_error=already_linked"
    )
    assert "oauth" not in ((await _raw_settings(realdb, "b")).get("commerce") or {})
    assert await _sealed(realdb, "commerce", key="b") == {}
    assert not [
        r for r in await _audit(realdb, "b") if r.action == "organization.commerce_connected"
    ]
    assert (await _raw_settings(realdb, "a"))["commerce"]["oauth"]["external_tenant_id"] == STORE


async def test_an_erp_claim_on_the_same_key_does_not_block_a_store():
    """The commerce claim locks in its own namespace."""
    async with erp_oauth.realm_claim(PROVIDER, STORE) as erp_held:
        assert erp_held
        async with erp_oauth.realm_claim(
            PROVIDER, STORE, block=erp_oauth.COMMERCE_BLOCK
        ) as commerce_held:
            assert commerce_held

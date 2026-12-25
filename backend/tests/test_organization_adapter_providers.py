"""`api/organization_adapter_providers` — which provider an enrichment / FX /
PEPPOL / punch-out block uses, and its host (decisions §936).

Covers: admin-only; a save changes only its own keys; changing the provider or
the host drops the sealed key, readable or not; the audit rows; the host and
sender rules; and the provider in force with and without a process default.
"""

from __future__ import annotations

import json
from urllib.parse import urlsplit

import pytest
from sqlalchemy import select
from sqlalchemy.orm.attributes import flag_modified

from app.api import organization_adapter_providers as adapter_providers_api
from app.config import settings
from app.models.organization import Organization
from app.models.provider_credential import ProviderCredential
from app.models.workflow import AuditLog
from app.services import provider_credentials
from app.utils import url_safety

URL = "/api/organization/adapter-providers"
KEYS = "/api/organization/credentials"
SECRET = "fake-adapter-key-0001"
CONFIG_ACTION = "organization.provider_config_updated"
SECRET_ACTION = "organization.credentials_updated"

pytestmark = pytest.mark.asyncio


@pytest.fixture(autouse=True)
def _hermetic_dns(monkeypatch):
    """`internal.example.com` resolves inside, everything else outside."""

    async def check(url: str) -> None:
        if urlsplit(url).hostname in {"internal.example.com", "127.0.0.1", "localhost"}:
            raise url_safety.UnsafeUrlError("URL resolves to a non-public address")

    monkeypatch.setattr("app.api.organization_adapter_providers.assert_public_url_async", check)


@pytest.fixture(autouse=True)
def _mock_defaults(monkeypatch):
    for name in ("vendor_enrichment_provider", "peppol_provider", "punchout_provider"):
        monkeypatch.setattr(settings, name, "mock")
    monkeypatch.setattr(settings, "peppol_gateway_url", "")


async def _org(s, realdb) -> Organization:
    return (
        await s.execute(select(Organization).where(Organization.id == realdb.info("a").org_id))
    ).scalar_one()


async def _settings(realdb) -> dict:
    async with realdb.control_sessionmaker()() as s:
        return dict((await _org(s, realdb)).settings or {})


async def _seed(realdb, extra: dict) -> None:
    async with realdb.control_sessionmaker()() as s:
        org = await _org(s, realdb)
        org.settings = {**(org.settings or {}), **extra}
        flag_modified(org, "settings")
        await s.commit()


async def _seal(realdb, block: str, secrets: dict) -> None:
    async with realdb.control_sessionmaker()() as s:
        await provider_credentials.update_secrets(s, realdb.info("a").org_id, block, secrets, [])
        await s.commit()


async def _sealed(realdb, block: str) -> frozenset[str]:
    async with realdb.control_sessionmaker()() as s:
        return await provider_credentials.sealed_paths(s, realdb.info("a").org_id, block)


async def _audit(realdb, action: str) -> list[dict]:
    async with realdb.sessionmaker("a")() as s:
        rows = await s.execute(select(AuditLog).where(AuditLog.action == action))
        return [r.details for r in rows.scalars()]


@pytest.mark.parametrize("role", ["ap_manager", "ap_clerk", "cfo"])
async def test_admin_only(realdb, role):
    before = await _settings(realdb)
    async with realdb.client(key="a", role=role) as c:
        assert (await c.get(URL)).status_code == 403
        put = await c.put(f"{URL}/fx", json={"provider": "openexchangerates"})
        assert put.status_code == 403
    assert await _settings(realdb) == before


async def test_a_save_keeps_the_blocks_other_keys_and_audits_both_providers(realdb):
    siblings = {"drift_amount_pct": 40, "timeout_seconds": 5}
    await _seed(realdb, {"enrichment": {"provider": "clearbit", **siblings}, "fx": {"x": 1}})
    async with realdb.client(key="a", role="admin") as c:
        resp = await c.put(
            f"{URL}/enrichment",
            json={"provider": " Dun_Bradstreet ", "base_url": "https://data.example.com/v2"},
        )
        assert resp.status_code == 200, resp.text
        # The same save again changes nothing and records nothing.
        again = await c.put(f"{URL}/enrichment", json={"provider": "dun_bradstreet"})
        assert again.status_code == 200
    assert resp.json()["blocks"]["enrichment"] == again.json()["blocks"]["enrichment"]
    after = await _settings(realdb)
    assert after["enrichment"] == {
        "provider": "dun_bradstreet",
        "base_url": "https://data.example.com/v2",
        **siblings,
    }
    assert after["fx"] == {"x": 1}
    assert await _audit(realdb, CONFIG_ACTION) == [
        {
            "block": "enrichment",
            "changed": ["base_url", "provider"],
            "old_provider": "clearbit",
            "new_provider": "dun_bradstreet",
            "host": {"from": None, "to": "data.example.com"},
        }
    ]


async def test_a_field_change_beside_the_provider_keeps_the_key(realdb):
    await _seed(
        realdb, {"peppol": {"provider": "as4_gateway", "gateway_url": "https://ap.example.com"}}
    )
    await _seal(realdb, "peppol", {"api_key": SECRET})
    async with realdb.client(key="a", role="admin") as c:
        resp = await c.put(
            f"{URL}/peppol", json={"sender_scheme": "9930", "sender_value": "DE111222333"}
        )
    assert resp.status_code == 200, resp.text
    assert await _sealed(realdb, "peppol") == {"api_key"}
    [row] = await _audit(realdb, CONFIG_ACTION)
    assert row["changed"] == ["sender_scheme", "sender_value"]
    # The id can be a tax id: the row names the key, never the value.
    assert "DE111222333" not in json.dumps(row)
    assert await _audit(realdb, SECRET_ACTION) == []


@pytest.mark.parametrize(
    ("block", "stored", "body", "secrets"),
    [
        ("fx", {"provider": "openexchangerates"}, {"provider": "mock"}, {"api_key": SECRET}),
        ("fx", {"provider": "openexchangerates"}, {"provider": None}, {"api_key": SECRET}),
        (
            "peppol",
            {"provider": "as4_gateway", "gateway_url": "https://a.example.com"},
            {"gateway_url": "https://b.example.com"},
            {"api_key": SECRET},
        ),
        (
            "punchout",
            {"provider": "cxml", "buyer_identity": "b"},
            {"provider": "mock"},
            {"shared_secret": SECRET, "shared_secret_host": "shop.example.com"},
        ),
    ],
)
async def test_a_new_destination_drops_the_key(realdb, block, stored, body, secrets):
    await _seed(realdb, {block: stored})
    await _seal(realdb, block, secrets)
    async with realdb.client(key="a", role="admin") as c:
        resp = await c.put(f"{URL}/{block}", json=body)
        assert resp.status_code == 200, resp.text
        assert (await c.get(KEYS)).json()[block] == []
    names = sorted(secrets)
    assert await _audit(realdb, SECRET_ACTION) == [
        {
            "block": block,
            "changed": names,
            "cleared": names,
            "reason": f"{block}_destination_changed",
        }
    ]
    assert SECRET not in json.dumps(await _audit(realdb, CONFIG_ACTION)) + resp.text


async def test_a_key_that_no_longer_opens_does_not_block_the_change(realdb):
    await _seed(realdb, {"fx": {"provider": "openexchangerates"}})
    await _seal(realdb, "fx", {"api_key": SECRET})
    async with realdb.control_sessionmaker()() as s:
        row = (await s.execute(select(ProviderCredential))).scalar_one()
        row.ciphertext = b"\x00" * len(row.ciphertext)
        await s.commit()
    async with realdb.client(key="a", role="admin") as c:
        assert (await c.put(f"{URL}/fx", json={"provider": "mock"})).status_code == 200
    assert await _sealed(realdb, "fx") == frozenset()


async def test_a_new_provider_does_not_inherit_the_old_ones_host(realdb):
    await _seed(
        realdb, {"enrichment": {"provider": "clearbit", "base_url": "https://old.example.com"}}
    )
    async with realdb.client(key="a", role="admin") as c:
        resp = await c.put(f"{URL}/enrichment", json={"provider": "dun_bradstreet"})
    assert resp.status_code == 200, resp.text
    assert (await _settings(realdb))["enrichment"] == {"provider": "dun_bradstreet"}


@pytest.mark.parametrize("failing", [CONFIG_ACTION, SECRET_ACTION])
async def test_no_audit_row_means_no_save(realdb, monkeypatch, failing):
    stored = {"provider": "openexchangerates"}
    await _seed(realdb, {"fx": stored})
    await _seal(realdb, "fx", {"api_key": SECRET})

    async def refuse(**kwargs):
        if kwargs["action"] == failing:
            raise RuntimeError("no audit")

    monkeypatch.setattr("app.api.organization_adapter_providers.record_auth_audit_or_raise", refuse)
    async with realdb.client(key="a", role="admin") as c:
        assert (await c.put(f"{URL}/fx", json={"provider": "mock"})).status_code == 503
    assert (await _settings(realdb))["fx"] == stored
    assert await _sealed(realdb, "fx") == {"api_key"}


@pytest.mark.parametrize(
    "url",
    [
        "http://data.example.com",
        "https://internal.example.com",
        "https://127.0.0.1",
        "https://user:pw@data.example.com",
        "https://data.example.com/v2?key=1",
        "https://data.example.com/#x",
        "https://data.example.com\\@evil.example",
        "data.example.com",
        "file:///etc/passwd",
    ],
)
@pytest.mark.parametrize(
    ("block", "provider", "key"),
    [("enrichment", "clearbit", "base_url"), ("peppol", "as4_gateway", "gateway_url")],
)
async def test_an_unsafe_host_is_refused(realdb, monkeypatch, block, provider, key, url):
    monkeypatch.setattr(type(settings), "is_deployed", property(lambda self: True))
    async with realdb.client(key="a", role="admin") as c:
        resp = await c.put(f"{URL}/{block}", json={"provider": provider, key: url})
    assert resp.status_code == 422, resp.text
    detail = resp.json()["detail"]
    assert (detail["code"], detail["params"]) == ("adapter_host_invalid", {"field": key})
    assert not (await _settings(realdb)).get(block)


async def test_a_host_is_judged_again_when_another_save_got_in_first(realdb, monkeypatch):
    """A stored host re-sent as it was is not judged. If another save replaced it
    before the lock, sending it is a change after all."""
    old = {"provider": "clearbit", "base_url": "https://internal.example.com"}
    new = {**old, "base_url": "https://data.example.com"}
    await _seed(realdb, {"enrichment": old})
    async with realdb.client(key="a", role="admin") as c:
        unchanged = await c.put(f"{URL}/enrichment", json=old)
        assert unchanged.status_code == 200, unchanged.text

        lock = adapter_providers_api.lock_organization

        async def _lock(db, org):
            await _seed(realdb, {"enrichment": new})
            return await lock(db, org)

        monkeypatch.setattr(adapter_providers_api, "lock_organization", _lock)
        raced = await c.put(f"{URL}/enrichment", json=old)
    assert raced.status_code == 422, raced.text
    assert raced.json()["detail"]["code"] == "adapter_host_invalid"
    assert (await _settings(realdb))["enrichment"] == new


async def test_a_local_gateway_is_for_peppol_outside_a_deployment_only(realdb):
    local = "http://localhost:8181"
    async with realdb.client(key="a", role="admin") as c:
        peppol = await c.put(
            f"{URL}/peppol", json={"provider": "as4_gateway", "gateway_url": local}
        )
        enrichment = await c.put(
            f"{URL}/enrichment", json={"provider": "clearbit", "base_url": local}
        )
    assert peppol.status_code == 200, peppol.text
    assert enrichment.status_code == 422


async def test_peppol_needs_a_gateway_unless_the_deployment_has_one(realdb, monkeypatch):
    async with realdb.client(key="a", role="admin") as c:
        refused = await c.put(f"{URL}/peppol", json={"provider": "as4_gateway"})
        assert refused.status_code == 422
        assert refused.json()["detail"]["code"] == "adapter_host_required"
        monkeypatch.setattr(settings, "peppol_gateway_url", "https://ap.example.com")
        assert (await c.put(f"{URL}/peppol", json={"provider": "as4_gateway"})).status_code == 200


@pytest.mark.parametrize(
    "sender",
    [
        {"sender_scheme": "9930"},
        {"sender_value": "DE111222333"},
        {"sender_scheme": "GLN", "sender_value": "DE111222333"},
        {"sender_scheme": "99:30", "sender_value": "DE111222333"},
    ],
)
async def test_a_partial_or_malformed_sender_is_refused_without_its_value(realdb, sender):
    async with realdb.client(key="a", role="admin") as c:
        resp = await c.put(f"{URL}/peppol", json=sender)
    assert resp.status_code == 422
    assert resp.json()["detail"]["code"] == "adapter_sender_invalid"
    assert "DE111222333" not in resp.text


async def test_an_unknown_provider_is_refused(realdb):
    async with realdb.client(key="a", role="admin") as c:
        resp = await c.put(f"{URL}/fx", json={"provider": "fixer"})
    assert resp.status_code == 422
    detail = resp.json()["detail"]
    assert (detail["code"], detail["params"]) == ("adapter_provider_unknown", {"provider": "fixer"})


@pytest.mark.parametrize(
    "body",
    [{"api_key": SECRET}, {"provider": 7}, {"provider": "x" * 51}, {"base_url": "https://a"}],
)
async def test_a_bad_body_is_refused_without_echoing_a_value(realdb, body):
    async with realdb.client(key="a", role="admin") as c:
        resp = await c.put(f"{URL}/fx", json=body)
    assert resp.status_code == 422
    assert SECRET not in resp.text


@pytest.mark.parametrize("block", ["sanctions", "financing", "qms", "erp", "nope"])
async def test_only_the_four_blocks_have_a_writer(realdb, block):
    async with realdb.client(key="a", role="admin") as c:
        assert (await c.put(f"{URL}/{block}", json={"provider": "mock"})).status_code == 404


async def test_get_tells_the_workspaces_choice_from_the_deployments(realdb, monkeypatch):
    async with realdb.client(key="a", role="admin") as c:
        built_in = (await c.get(URL)).json()["blocks"]
        monkeypatch.setattr(settings, "peppol_provider", "as4_gateway")
        deployment = (await c.get(URL)).json()["blocks"]["peppol"]
        await _seed(realdb, {"peppol": {"provider": "mock", "sender_scheme": 9930}})
        workspace = (await c.get(URL)).json()["blocks"]["peppol"]
    assert set(built_in) == {"enrichment", "fx", "peppol", "punchout"}
    assert built_in["peppol"] == {
        "provider": None,
        "in_force": "mock",
        "source": "built_in",
        "available": ["as4_gateway", "mock"],
        "fields": {"gateway_url": None, "sender_scheme": None, "sender_value": None},
    }
    assert (deployment["provider"], deployment["in_force"], deployment["source"]) == (
        None,
        "as4_gateway",
        "deployment",
    )
    assert (workspace["provider"], workspace["in_force"], workspace["source"]) == (
        "mock",
        "mock",
        "workspace",
    )
    assert workspace["fields"]["sender_scheme"] == "9930"

"""Reviewing a suspended setting (#614 Phase 3, decisions §703, admin review R2-R6).

* The list names each item's target, who last wrote it (as the roster shows
  them) and the owner, who can always confirm.
* Discard deletes the item instead of re-enabling it, for each kind: the
  owner or an independent admin only, with the step-up, audited
  ``config.discarded``.
* A dependent admin's save of a paused item answers that it stays paused,
  and each settings read marks the paused items.
* A paused custom domain's host answers its workspace's platform address.
"""

from __future__ import annotations

import uuid

import pytest
from sqlalchemy import select

from app.models.organization import Organization
from app.models.provider_credential import ProviderCredential
from app.models.user import User
from app.models.webhook import WebhookSubscription
from app.models.workspace_config_write import WorkspaceConfigWrite
from app.services import admin_independence, config_suspension
from tests.test_admin_independence import (  # noqa: F401 — fixtures and helpers
    _as_admin,
    _staffer_in_b,
    independence,
)
from tests.test_config_suspension import _mfa_off, _write_settings, _written_by  # noqa: F401
from tests.test_membership_invitations import (  # noqa: F401 — fixtures
    PASSWORD,
    _b_child_of_a,
    cleanup,
    links,
    session_redis,
)
from tests.test_plan_feature_gates import OIDC_READY
from tests.test_workspace_owner import _code, _last_audit, _set_owner, owners  # noqa: F401

pytestmark = pytest.mark.asyncio


async def _suspend(realdb, org_id, staffer) -> None:
    async with realdb.control_sessionmaker()() as s:
        await config_suspension.suspend_written_by(
            s, org_id=org_id, user_ids=[staffer], reason="partner_staff_removed"
        )
        await s.commit()


async def _setup_every_kind(realdb, org_id, staffer):
    """One item of each kind, last written by ``staffer``, then suspended.
    Returns ``(host, sub_id)``."""
    from app.services import provider_credentials
    from app.services.email_intake import provision_intake_token

    host = f"ap-{uuid.uuid4().hex[:6]}.client.test"
    sub_id = uuid.uuid4()
    async with realdb.control_sessionmaker()() as s:
        await provider_credentials.update_secrets(s, org_id, "erp", {"api_key": "k-123"}, [])
        await provider_credentials.update_secrets(s, org_id, "sso", {"client_secret": "cs"}, [])
        org = await s.get(Organization, org_id)
        provision_intake_token(org)
        org.settings = {
            **org.settings,
            "sso": dict(OIDC_READY),
            "brand": {"custom_domains": [host]},
        }
        s.add(
            WebhookSubscription(
                id=sub_id,
                organization_id=org_id,
                name="hook",
                target_url="https://hooks.example.com/in",
                event_types=["invoice.approved"],
                signing_secret="sealed-placeholder",
                secret_prefix="whsec_x",
                active=True,
            )
        )
        await s.commit()
    for kind, key in (
        (config_suspension.KIND_SSO, config_suspension.SSO_KEY),
        (config_suspension.KIND_CREDENTIAL, "erp"),
        (config_suspension.KIND_CUSTOM_DOMAIN, host),
        (config_suspension.KIND_EMAIL_INTAKE, config_suspension.EMAIL_INTAKE_KEY),
        (config_suspension.KIND_WEBHOOK, str(sub_id)),
    ):
        await _written_by(realdb, org_id, kind, key, staffer)
    await _suspend(realdb, org_id, staffer)
    return host, sub_id


async def _drop_webhook(realdb, sub_id) -> None:
    async with realdb.control_sessionmaker()() as s:
        sub = await s.get(WebhookSubscription, sub_id)
        if sub is not None:
            await s.delete(sub)
        await s.commit()


@pytest.mark.usefixtures("cleanup", "independence", "owners", "links", "session_redis")
async def test_the_list_names_target_writer_and_owner(realdb):
    a, b = realdb.info("a"), realdb.info("b")
    staffer, owner = a.users["ap_clerk"], b.users["cfo"]
    async with _b_child_of_a(realdb, provisioned=True):
        await _staffer_in_b(realdb, staffer)
        await _set_owner(realdb, b.org_id, owner)
        host, sub_id = await _setup_every_kind(realdb, b.org_id, staffer)
        try:
            async with realdb.control_sessionmaker()() as s:
                writer = await s.get(User, staffer)
                owner_row = await s.get(User, owner)
                org = await s.get(Organization, b.org_id)
            async with realdb.client(key="b", role="admin") as c:
                listing = (await c.get("/api/organization/suspended-config")).json()
            assert listing["owner_name"] == owner_row.full_name
            assert listing["owner_email"] == owner_row.email
            targets = {i["kind"]: i["target"] for i in listing["items"]}
            assert targets == {
                "sso": OIDC_READY["discovery_url"],
                "credential": None,  # the block names no provider in this fixture
                "custom_domain": host,
                "email_intake": targets["email_intake"],
                "webhook": "https://hooks.example.com/in",
            }
            from app.services.email_intake import intake_address_for

            assert targets["email_intake"] == intake_address_for(org)
            for item in listing["items"]:
                assert item["written_by_name"] == writer.full_name
                assert item["written_by_email"] == writer.email
                assert item["reason"] == "partner_staff_removed"
        finally:
            await _drop_webhook(realdb, sub_id)


@pytest.mark.usefixtures("cleanup", "independence", "owners", "links", "session_redis")
async def test_discard_deletes_each_kind_and_only_the_owner_or_independent_may(realdb):
    from app.services import provider_credentials
    from app.services.sso_settings import (
        SCIM_GROUP_ROLE_MAP_KEY,
        SCIM_GROUPS_KEY,
        stored_sso_block,
    )

    a, b = realdb.info("a"), realdb.info("b")
    staffer, owner, client = a.users["ap_clerk"], b.users["cfo"], b.users["ap_manager"]
    async with _b_child_of_a(realdb, provisioned=True):
        await _staffer_in_b(realdb, staffer)
        await _set_owner(realdb, b.org_id, owner)
        host, sub_id = await _setup_every_kind(realdb, b.org_id, staffer)
        try:
            async with realdb.control_sessionmaker()() as s:
                org = await s.get(Organization, b.org_id)
                before_token = org.settings["email_intake"]["token"]
                # SCIM's own state, and the group-to-role map the SSO item's
                # writer chose (security L3).
                org.settings = {
                    **org.settings,
                    "sso": {
                        **org.settings["sso"],
                        SCIM_GROUPS_KEY: {"g-1": "Finance"},
                        SCIM_GROUP_ROLE_MAP_KEY: {"Finance": ["cfo"]},
                    },
                }
                await s.commit()
            async with realdb.client(key="b", role="admin") as c:
                items = (await c.get("/api/organization/suspended-config")).json()["items"]
            assert len(items) == 5

            # A dependent admin cannot discard.
            async with _as_admin(
                realdb,
                client,
                b.org_id,
                granted_by=staffer,
                via=admin_independence.GRANT_VIA_MEMBER,
            ):
                async with realdb.client(key="b", role="ap_manager") as c:
                    r = await c.post(
                        f"/api/organization/suspended-config/{items[0]['id']}/discard",
                        json={"step_up": {"password": PASSWORD}},
                    )
                    assert r.status_code == 403, r.text
                    assert _code(r) == config_suspension.RECONFIRM_REQUIRES_INDEPENDENT

            async with realdb.client(key="b", role="cfo") as c:
                for item in items:
                    r = await c.post(
                        f"/api/organization/suspended-config/{item['id']}/discard",
                        json={"step_up": {"password": PASSWORD}},
                    )
                    assert r.status_code == 200, r.text
                assert r.json()["items"] == []
                # Gone: a second discard of the same item is a 404.
                r = await c.post(
                    f"/api/organization/suspended-config/{items[0]['id']}/discard",
                    json={"step_up": {"password": PASSWORD}},
                )
                assert r.status_code == 404

            async with realdb.control_sessionmaker()() as s:
                org = await s.get(Organization, b.org_id)
                sso = stored_sso_block(org.settings)
                assert sso.get("enabled") is False and sso.get("sso_only") is False
                assert "discovery_url" not in sso
                # The directory's groups stay; what they grant does not.
                assert sso.get(SCIM_GROUPS_KEY) == {"g-1": "Finance"}
                assert SCIM_GROUP_ROLE_MAP_KEY not in sso
                creds = (
                    (
                        await s.execute(
                            select(ProviderCredential.block).where(
                                ProviderCredential.organization_id == b.org_id
                            )
                        )
                    )
                    .scalars()
                    .all()
                )
                assert "erp" not in creds and "sso" not in creds
                assert await provider_credentials.load_secrets(b.org_id, "erp", db=s) == {}
                assert await s.get(WebhookSubscription, sub_id) is None
                assert host not in org.settings["brand"]["custom_domains"]
                intake = org.settings["email_intake"]
                assert intake["enabled"] is False and intake["token"] != before_token
                rows = (
                    (
                        await s.execute(
                            select(WorkspaceConfigWrite).where(
                                WorkspaceConfigWrite.organization_id == b.org_id
                            )
                        )
                    )
                    .scalars()
                    .all()
                )
                assert rows == []
            audit = await _last_audit(realdb, "b", "config.discarded")
            assert audit is not None and audit.actor_id == owner
            # The trail names no host.
            assert host not in str(audit.details)
        finally:
            await _drop_webhook(realdb, sub_id)


@pytest.mark.usefixtures("cleanup", "independence", "owners", "links", "session_redis")
async def test_a_save_answers_that_it_stays_paused(realdb):
    a, b = realdb.info("a"), realdb.info("b")
    staffer, client = a.users["ap_clerk"], b.users["ap_manager"]
    await realdb.subscribe("b", "scale")
    async with _b_child_of_a(realdb, provisioned=True):
        await _staffer_in_b(realdb, staffer)
        host, sub_id = await _setup_every_kind(realdb, b.org_id, staffer)
        try:
            async with _as_admin(
                realdb,
                client,
                b.org_id,
                granted_by=staffer,
                via=admin_independence.GRANT_VIA_MEMBER,
            ):
                async with realdb.client(key="b", role="ap_manager") as c:
                    r = await c.patch(f"/api/webhooks/{sub_id}", json={"name": "renamed"})
                    assert r.status_code == 200, r.text
                    assert r.json()["paused"] is True
                    hooks = (await c.get("/api/webhooks")).json()
                    assert [h["paused"] for h in hooks if h["id"] == str(sub_id)] == [True]
                    r = await c.post("/api/organization/email-intake/rotate-token")
                    assert r.status_code == 200, r.text
                    assert r.json()["paused"] is True
                    intake = (await c.get("/api/organization/email-intake")).json()
                    assert intake["paused"] is True
                    creds = (await c.get("/api/organization/credentials")).json()
                    assert creds["paused_blocks"] == ["erp"]
                    domains = (await c.get("/api/organization/branding/custom-domains")).json()
                    assert domains["paused_domains"] == [host]
                    sso = (await c.get("/api/organization/sso")).json()
                    assert sso["paused"] is True
            async with realdb.control_sessionmaker()() as s:
                assert await config_suspension.is_suspended(
                    s, b.org_id, config_suspension.KIND_WEBHOOK, str(sub_id)
                )
            # Nor does the owner-root's save lift it (M-C, §703): only the
            # confirm route does.
            await _set_owner(realdb, b.org_id, b.users["admin"])
            async with realdb.client(key="b", role="admin") as c:
                r = await c.patch(f"/api/webhooks/{sub_id}", json={"name": "mine"})
                assert r.status_code == 200, r.text
                assert r.json()["paused"] is True
        finally:
            await _drop_webhook(realdb, sub_id)


@pytest.mark.usefixtures("cleanup", "independence", "owners")
async def test_a_paused_custom_domain_answers_its_platform_address(realdb):
    from app.utils.tenant_urls import tenant_base_url

    a, b = realdb.info("a"), realdb.info("b")
    staffer = a.users["ap_clerk"]
    host = f"ap-{uuid.uuid4().hex[:6]}.client.test"
    async with _b_child_of_a(realdb, provisioned=True):
        await _staffer_in_b(realdb, staffer)
        await _write_settings(realdb, b.org_id, brand={"custom_domains": [host]})
        await _written_by(realdb, b.org_id, config_suspension.KIND_CUSTOM_DOMAIN, host, staffer)
        async with realdb.client(key="b", role=None) as c:
            r = await c.get("/api/custom-domain-status", headers={"host": host})
            assert r.json() == {"paused": False, "platform_url": None}
        await _suspend(realdb, b.org_id, staffer)
        async with realdb.client(key="b", role=None) as c:
            r = await c.get("/api/custom-domain-status", headers={"host": host.upper()})
            assert r.status_code == 200, r.text
            assert r.json() == {"paused": True, "platform_url": tenant_base_url(b.slug, None)}
            r = await c.get("/api/custom-domain-status", headers={"host": "unknown.example.test"})
            assert r.json()["paused"] is False


@pytest.mark.usefixtures("session_redis")
async def test_the_custom_domain_status_read_is_rate_limited(realdb, monkeypatch):
    """Security L2 (§703): the public read has a per-address budget."""
    from app.config import settings

    monkeypatch.setattr(settings, "rate_limit_enabled", True)
    async with realdb.client(key="b", role=None) as c:
        codes = [
            (
                await c.get("/api/custom-domain-status", headers={"host": "unknown.example.test"})
            ).status_code
            for _ in range(61)
        ]
    assert codes[:60] == [200] * 60 and codes[60] == 429

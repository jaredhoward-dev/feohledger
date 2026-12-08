"""Suspending what a partner's leaver last configured (#614 Phase 3, decisions §703).

When a partner's staffer is offboarded, or the partner detaches the client,
every item the staffer last wrote in the client is suspended in the same
transaction, and its one reader treats it as absent until the client's owner
or an independent admin re-confirms it:

* SSO: no sign-in through the IdP, and ``sso_only`` closes nothing, so the
  owner's password works; the owner's re-confirmation restores it; a
  dependent admin cannot re-confirm;
* a provider credential reads as absent;
* a webhook subscription delivers nothing;
* a custom domain does not resolve;
* email intake takes no mail;
* detach suspends too, and an item an independent admin wrote is untouched;
* a dependent admin's new write keeps the suspension, an independent one's
  clears it.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime

import pytest
from sqlalchemy import select, update

from app.models.membership import Membership
from app.models.organization import Organization
from app.models.webhook import WebhookDelivery, WebhookSubscription
from app.models.workspace_config_write import WorkspaceConfigWrite
from app.services import admin_independence, config_suspension
from tests.test_admin_independence import (  # noqa: F401 — fixtures and helpers
    _as_admin,
    _staffer_in_b,
    independence,
)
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


@pytest.fixture(autouse=True)
def _mfa_off(monkeypatch):
    from app.config import settings

    monkeypatch.setattr(settings, "mfa_enabled", False)


async def _write_settings(realdb, org_id, **values) -> None:
    async with realdb.control_sessionmaker()() as s:
        org = await s.get(Organization, org_id)
        org.settings = {**(org.settings or {}), **values}
        await s.commit()


async def _written_by(realdb, org_id, kind, key, writer_id, label=None, independent=None) -> None:
    """Record ``writer_id`` as the item's last writer (as its endpoint does),
    ``independent`` or not at the write (§703; None: not known)."""
    async with realdb.control_sessionmaker()() as s:
        row = await config_suspension.record_write(
            s, org_id=org_id, kind=kind, item_key=key, writer=None, label=label
        )
        row.written_by_id = writer_id
        row.written_by_independent = independent
        await s.commit()


async def _suspended(realdb, org_id, kind, key) -> bool:
    async with realdb.control_sessionmaker()() as s:
        return await config_suspension.is_suspended(s, org_id, kind, key)


async def _offboard(realdb, staffer) -> None:
    async with realdb.client(key="a", role="admin") as c:
        r = await c.patch(f"/api/admin/users/{staffer}", json={"is_active": False})
        assert r.status_code == 200, r.text


async def _restore(realdb, *user_ids) -> None:
    async with realdb.control_sessionmaker()() as s:
        await s.execute(
            update(Membership).where(Membership.user_id.in_(user_ids)).values(is_active=True)
        )
        await s.commit()


# ---------------------------------------------------------------------------
# SSO
# ---------------------------------------------------------------------------


@pytest.mark.usefixtures("cleanup", "independence", "owners", "links", "session_redis")
async def test_sso_written_by_a_leaver_is_suspended_and_the_owner_restores_it(realdb):
    a, b = realdb.info("a"), realdb.info("b")
    staffer, owner, client = a.users["ap_clerk"], b.users["cfo"], b.users["ap_manager"]
    await realdb.subscribe("b", "scale")
    async with _b_child_of_a(realdb, provisioned=True):
        await _staffer_in_b(realdb, staffer)
        await _set_owner(realdb, b.org_id, owner)
        await _write_settings(realdb, b.org_id, sso=dict(OIDC_READY))
        sso = (config_suspension.KIND_SSO, config_suspension.SSO_KEY)
        await _written_by(realdb, b.org_id, *sso, staffer, label="oidc")
        login = {"email": realdb.email("b", "cfo"), "password": PASSWORD}
        async with realdb.client(key="b", role=None) as c:
            config = (await c.get(f"/api/auth/sso/config?slug={b.slug}")).json()
            assert config["enabled"] is True and config["sso_only"] is True
            assert (await c.post("/api/auth/login", json=login)).status_code == 403

        try:
            await _offboard(realdb, staffer)
            assert await _suspended(realdb, b.org_id, *sso)
            row = await _last_audit(realdb, "b", "partner.members_ended")
            assert [(i["kind"], i["item_key"]) for i in row.details["suspended"]] == [sso]

            async with realdb.client(key="b", role=None) as c:
                config = (await c.get(f"/api/auth/sso/config?slug={b.slug}")).json()
                assert config["enabled"] is False and config["sso_only"] is False
                authorize = await c.get(
                    f"/api/auth/sso/authorize?slug={b.slug}", follow_redirects=False
                )
                assert authorize.status_code == 400
                assert authorize.json()["detail"] == "SSO is not configured for this tenant."
                # SSO-only closes nothing now: the owner's password works.
                r = await c.post("/api/auth/login", json=login)
                assert r.status_code == 200, r.text

            async with realdb.client(key="b", role="admin") as c:
                me = (await c.get("/api/auth/me")).json()
                assert me["suspended_config_count"] == 1
                listing = (await c.get("/api/organization/suspended-config")).json()
                (item,) = listing["items"]
                assert item["kind"] == "sso" and item["written_by_id"] == str(staffer)

            # A dependent admin (granted by the staffer) cannot re-confirm.
            async with _as_admin(
                realdb,
                client,
                b.org_id,
                granted_by=staffer,
                via=admin_independence.GRANT_VIA_MEMBER,
            ):
                async with realdb.client(key="b", role="ap_manager") as c:
                    r = await c.post(
                        f"/api/organization/suspended-config/{item['id']}/confirm",
                        json={"step_up": {"password": PASSWORD}},
                    )
                    assert r.status_code == 403, r.text
                    assert _code(r) == config_suspension.RECONFIRM_REQUIRES_INDEPENDENT
            assert await _suspended(realdb, b.org_id, *sso)

            # The owner (no admin role needed) re-confirms it.
            async with realdb.client(key="b", role="cfo") as c:
                r = await c.post(
                    f"/api/organization/suspended-config/{item['id']}/confirm",
                    json={"step_up": {"password": PASSWORD}},
                )
                assert r.status_code == 200, r.text
                assert r.json()["items"] == []
            assert not await _suspended(realdb, b.org_id, *sso)
            audit = await _last_audit(realdb, "b", "config.reconfirmed")
            assert audit is not None and audit.details["kind"] == "sso"
            async with realdb.client(key="b", role=None) as c:
                config = (await c.get(f"/api/auth/sso/config?slug={b.slug}")).json()
                assert config["enabled"] is True and config["sso_only"] is True
        finally:
            await _restore(realdb, staffer)


# ---------------------------------------------------------------------------
# The other kinds, at their one reader
# ---------------------------------------------------------------------------


@pytest.mark.usefixtures("cleanup", "independence", "owners", "links", "session_redis")
async def test_credential_webhook_domain_and_intake_written_by_a_leaver_are_suspended(
    realdb, monkeypatch
):
    from app.services import provider_credentials
    from app.services.email_intake import provision_intake_token, resolve_tenants_from_recipient
    from app.services.webhooks import dispatch
    from app.tenant import resolve_tenant_slug_by_custom_domain

    a, b = realdb.info("a"), realdb.info("b")
    staffer = a.users["ap_clerk"]
    await realdb.subscribe("b", "scale")
    host = f"ap-{uuid.uuid4().hex[:6]}.client.test"
    sub_id = uuid.uuid4()
    async with _b_child_of_a(realdb, provisioned=True):
        await _staffer_in_b(realdb, staffer)
        async with realdb.control_sessionmaker()() as s:
            await provider_credentials.update_secrets(s, b.org_id, "erp", {"api_key": "k-123"}, [])
            org = await s.get(Organization, b.org_id)
            token = provision_intake_token(org)
            org.settings = {**org.settings, "brand": {"custom_domains": [host]}}
            s.add(
                WebhookSubscription(
                    id=sub_id,
                    organization_id=b.org_id,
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
            (config_suspension.KIND_CREDENTIAL, "erp"),
            (config_suspension.KIND_CUSTOM_DOMAIN, host),
            (config_suspension.KIND_EMAIL_INTAKE, config_suspension.EMAIL_INTAKE_KEY),
            (config_suspension.KIND_WEBHOOK, str(sub_id)),
        ):
            await _written_by(realdb, b.org_id, kind, key, staffer)
        to = f"invoices+{token}@intake.example.com"

        async def _readers():
            async with realdb.control_sessionmaker()() as s:
                return (
                    await provider_credentials.load_secrets(b.org_id, "erp", db=s),
                    await resolve_tenant_slug_by_custom_domain(s, host),
                    [o.id for o in await resolve_tenants_from_recipient(s, to)],
                )

        assert await _readers() == ({"api_key": "k-123"}, b.slug, [b.org_id])
        from app.config import settings as cfg

        monkeypatch.setattr(cfg, "webhooks_enabled", True)
        monkeypatch.setattr(dispatch, "_spawn_immediate_attempt", lambda _id: None)
        try:
            await _offboard(realdb, staffer)
            assert await _readers() == ({}, None, [])
            await dispatch.emit_event(
                organization_id=b.org_id,
                event_type="invoice.approved",
                event_key=str(uuid.uuid4()),
                data={"id": "x"},
            )
            async with realdb.control_sessionmaker()() as s:
                queued = (
                    (
                        await s.execute(
                            select(WebhookDelivery).where(WebhookDelivery.subscription_id == sub_id)
                        )
                    )
                    .scalars()
                    .all()
                )
            assert queued == []
            row = await _last_audit(realdb, "b", "partner.members_ended")
            kinds = sorted(i["kind"] for i in row.details["suspended"])
            assert kinds == ["credential", "custom_domain", "email_intake", "webhook"]
            # The trail names no host.
            assert host not in str(row.details)
        finally:
            await _restore(realdb, staffer)
            async with realdb.control_sessionmaker()() as s:
                sub = await s.get(WebhookSubscription, sub_id)
                if sub is not None:
                    await s.delete(sub)
                await s.commit()


@pytest.mark.usefixtures("cleanup", "independence", "owners", "links", "session_redis")
async def test_detach_suspends_and_an_independent_admins_item_is_untouched(realdb):
    a, b = realdb.info("a"), realdb.info("b")
    staffer, b_admin = a.users["ap_clerk"], b.users["admin"]
    host = f"ap-{uuid.uuid4().hex[:6]}.client.test"
    async with _b_child_of_a(realdb, provisioned=True):
        await _staffer_in_b(realdb, staffer)
        sso = (config_suspension.KIND_SSO, config_suspension.SSO_KEY)
        domain = (config_suspension.KIND_CUSTOM_DOMAIN, host)
        intake = (config_suspension.KIND_EMAIL_INTAKE, config_suspension.EMAIL_INTAKE_KEY)
        await _written_by(realdb, b.org_id, *sso, staffer)
        await _written_by(realdb, b.org_id, *domain, b_admin, independent=True)
        # F3 (§703): what a DEPENDENT admin wrote is suspended too, though
        # they are not the one leaving.
        await _written_by(realdb, b.org_id, *intake, b.users["ap_manager"], independent=False)
        async with realdb.client(key="a", role="admin") as c:
            r = await c.delete(f"/api/partner/children/{b.org_id}")
            assert r.status_code == 200, r.text
        assert await _suspended(realdb, b.org_id, *sso)
        assert await _suspended(realdb, b.org_id, *intake)
        assert not await _suspended(realdb, b.org_id, *domain)
        row = await _last_audit(realdb, "b", "partner.members_ended")
        assert sorted(i["kind"] for i in row.details["suspended"]) == ["email_intake", "sso"]


@pytest.mark.usefixtures("cleanup", "independence", "owners", "session_redis")
async def test_no_write_lifts_a_suspension_only_the_confirm_route_does(realdb):
    """M-C (§703): a save is not a review of the whole item, so neither a
    dependent admin's write nor the owner-root's lifts the suspension; the
    confirm route does, and its confirmer becomes the independent writer."""
    a, b = realdb.info("a"), realdb.info("b")
    staffer, client, b_admin = a.users["ap_clerk"], b.users["ap_manager"], b.users["admin"]
    sso = (config_suspension.KIND_SSO, config_suspension.SSO_KEY)
    async with _b_child_of_a(realdb, provisioned=True):
        await _staffer_in_b(realdb, staffer)
        await _set_owner(realdb, b.org_id, b_admin)
        await _written_by(realdb, b.org_id, *sso, staffer)
        async with realdb.control_sessionmaker()() as s:
            await config_suspension.suspend_written_by(
                s, org_id=b.org_id, user_ids=[staffer], reason="partner_staff_removed"
            )
            await s.commit()

        async def _write_as(user_id):
            async with realdb.control_sessionmaker()() as s:
                m = (
                    await s.execute(
                        select(Membership).where(
                            Membership.user_id == user_id, Membership.organization_id == b.org_id
                        )
                    )
                ).scalar_one()
                writer = type("W", (), {"id": user_id, "membership": m})()
                await config_suspension.record_write(
                    s, org_id=b.org_id, kind=sso[0], item_key=sso[1], writer=writer
                )
                await s.commit()

        async def _row():
            async with realdb.control_sessionmaker()() as s:
                return (
                    await s.execute(
                        select(WorkspaceConfigWrite).where(
                            WorkspaceConfigWrite.organization_id == b.org_id
                        )
                    )
                ).scalar_one()

        async with _as_admin(
            realdb, client, b.org_id, granted_by=staffer, via=admin_independence.GRANT_VIA_MEMBER
        ):
            await _write_as(client)
            assert await _suspended(realdb, b.org_id, *sso)
            assert (await _row()).written_by_independent is False
        await _write_as(b_admin)
        assert await _suspended(realdb, b.org_id, *sso)
        row = await _row()
        # A partial save over a dependent person's values does not adopt
        # them (security M1): the owner-root is the writer, not independent.
        assert row.written_by_id == b_admin and row.written_by_independent is False
        async with realdb.client(key="b", role="admin") as c:
            r = await c.post(
                f"/api/organization/suspended-config/{row.id}/confirm",
                json={"step_up": {"password": PASSWORD}},
            )
            assert r.status_code == 200, r.text
        assert not await _suspended(realdb, b.org_id, *sso)
        row = await _row()
        assert row.confirmed_by_id == b_admin and row.written_by_independent is True


@pytest.mark.usefixtures("cleanup", "independence", "owners", "session_redis")
async def test_an_independent_save_does_not_adopt_a_dependents_live_item(realdb):
    """Security M1 (§703): an item is independent only while every value in
    it was written independently. A save that changes nothing leaves the
    writer alone; a partial save by the owner-root over a dependent person's
    values leaves the item dependent; a save that replaces every value, or
    the confirm route, makes it the workspace's own. A live item is never
    discarded from the review page."""
    a, b = realdb.info("a"), realdb.info("b")
    staffer, b_admin = a.users["ap_clerk"], b.users["admin"]
    sso = (config_suspension.KIND_SSO, config_suspension.SSO_KEY)
    hook = (config_suspension.KIND_WEBHOOK, str(uuid.uuid4()))

    async def _write_as_owner(item, **flags):
        async with realdb.control_sessionmaker()() as s:
            m = (
                await s.execute(
                    select(Membership).where(
                        Membership.user_id == b_admin, Membership.organization_id == b.org_id
                    )
                )
            ).scalar_one()
            writer = type("W", (), {"id": b_admin, "membership": m})()
            await config_suspension.record_write(
                s, org_id=b.org_id, kind=item[0], item_key=item[1], writer=writer, **flags
            )
            await s.commit()

    async def _row(item):
        async with realdb.control_sessionmaker()() as s:
            return (
                await s.execute(
                    select(WorkspaceConfigWrite).where(
                        WorkspaceConfigWrite.organization_id == b.org_id,
                        WorkspaceConfigWrite.kind == item[0],
                        WorkspaceConfigWrite.item_key == item[1],
                    )
                )
            ).scalar_one()

    async with _b_child_of_a(realdb, provisioned=True):
        await _staffer_in_b(realdb, staffer)
        await _set_owner(realdb, b.org_id, b_admin)
        for item in (sso, hook):
            await _written_by(realdb, b.org_id, *item, staffer, independent=False)

        # A save that changed nothing: the staffer is still the writer.
        await _write_as_owner(sso, changed=False)
        row = await _row(sso)
        assert row.written_by_id == staffer and row.written_by_independent is False

        # A partial save: the owner is the writer, the item stays dependent.
        await _write_as_owner(sso)
        row = await _row(sso)
        assert row.written_by_id == b_admin and row.written_by_independent is False
        assert config_suspension.needs_confirmation(row) and row.suspended_at is None

        # A save that replaces every value is the owner's own item.
        await _write_as_owner(hook, replaces_all=True)
        assert (await _row(hook)).written_by_independent is True

        async with realdb.client(key="b", role="admin") as c:
            listed = (await c.get("/api/organization/suspended-config")).json()
            assert [(i["kind"], i["suspended"], i["suspended_at"]) for i in listed["items"]] == [
                ("sso", False, None)
            ]
            r = await c.post(
                f"/api/organization/suspended-config/{row.id}/discard",
                json={"step_up": {"password": PASSWORD}},
            )
            assert r.status_code == 404
            r = await c.post(
                f"/api/organization/suspended-config/{row.id}/confirm",
                json={"step_up": {"password": PASSWORD}},
            )
            assert r.status_code == 200, r.text
            assert r.json()["items"] == []
        row = await _row(sso)
        assert row.written_by_independent is True and row.confirmed_by_id == b_admin
        # Once independent, the owner's partial saves keep it so.
        await _write_as_owner(sso)
        assert (await _row(sso)).written_by_independent is True


@pytest.mark.usefixtures("cleanup", "independence", "owners", "links", "session_redis")
async def test_an_owner_the_partner_named_confirms_ownership_then_the_paused_credential(realdb):
    """Fraud round-4 N4 (§703): a partner's detach pauses the credentials it
    wrote. The way out is the client's owner: one a partner named is not the
    workspace's own until they confirm ownership (their own step-up), and
    from then they confirm the paused credential."""
    a, b = realdb.info("a"), realdb.info("b")
    staffer, b_admin = a.users["ap_clerk"], b.users["admin"]
    cred = (config_suspension.KIND_CREDENTIAL, "payments")
    async with _b_child_of_a(realdb, provisioned=True):
        await _staffer_in_b(realdb, staffer)
        await _set_owner(realdb, b.org_id, b_admin, confirmed=False)
        await _written_by(realdb, b.org_id, *cred, staffer)
        async with realdb.control_sessionmaker()() as s:
            await config_suspension.suspend_written_by(
                s, org_id=b.org_id, user_ids=[staffer], reason="partner_detached"
            )
            await s.commit()
            (row,) = await config_suspension.list_suspended(s, b.org_id)
        confirm = f"/api/organization/suspended-config/{row.id}/confirm"
        step_up = {"step_up": {"password": PASSWORD}}
        async with realdb.client(key="b", role="admin") as c:
            r = await c.post(confirm, json=step_up)
            assert r.status_code == 403
            assert _code(r) == "config_reconfirm_requires_independent"
            assert await _suspended(realdb, b.org_id, *cred)
            r = await c.post("/api/organization/owner/confirm", json=step_up)
            assert r.status_code == 200, r.text
            r = await c.post(confirm, json=step_up)
            assert r.status_code == 200, r.text
        assert not await _suspended(realdb, b.org_id, *cred)


@pytest.mark.usefixtures("cleanup", "independence", "owners", "session_redis")
async def test_the_client_removing_a_dependent_writer_suspends_their_settings(realdb):
    """F3 (§703): when the workspace itself ends a membership, what that
    person wrote while dependent is suspended and recorded
    ``config.suspended``; what an independent writer wrote is kept."""
    b = realdb.info("b")
    writer, keeper = b.users["ap_manager"], b.users["cfo"]
    hook = (config_suspension.KIND_WEBHOOK, str(uuid.uuid4()))
    domain = (config_suspension.KIND_CUSTOM_DOMAIN, f"x-{uuid.uuid4().hex[:6]}.client.test")
    await _written_by(realdb, b.org_id, *hook, writer, independent=False)
    await _written_by(realdb, b.org_id, *domain, writer, independent=True)
    other = (config_suspension.KIND_EMAIL_INTAKE, config_suspension.EMAIL_INTAKE_KEY)
    await _written_by(realdb, b.org_id, *other, keeper, independent=False)
    try:
        async with realdb.client(key="b", role="admin") as c:
            r = await c.patch(f"/api/admin/users/{writer}", json={"is_active": False})
            assert r.status_code == 200, r.text
        assert await _suspended(realdb, b.org_id, *hook)
        assert not await _suspended(realdb, b.org_id, *domain)
        # Only the person whose membership ended.
        assert not await _suspended(realdb, b.org_id, *other)
        row = await _last_audit(realdb, "b", "config.suspended")
        assert row.details["reason"] == config_suspension.REASON_MEMBER_ENDED
        assert row.details["user_ids"] == [str(writer)]
        assert [i["kind"] for i in row.details["suspended"]] == ["webhook"]
    finally:
        await _restore(realdb, writer)


@pytest.mark.usefixtures("cleanup", "independence", "owners", "links", "session_redis")
async def test_a_suspended_webhooks_queued_delivery_is_dead_lettered_and_replayable(
    realdb, monkeypatch
):
    """A delivery queued before the suspension is dead-lettered at its attempt,
    with nothing sent: an endpoint a leaver configured must not receive the
    workspace's events. It stays in the delivery log like any dead letter; a
    redelivery while suspended sends nothing, and once the owner re-confirms
    the subscription the admin's redelivery goes out."""
    from app.config import settings as cfg
    from app.models.webhook import DELIVERY_DEAD, DELIVERY_DELIVERED
    from app.services.webhooks import delivery as delivery_mod
    from tests.test_outbound_webhooks import _cleanup, _make_sub_and_delivery, _persist

    a, b = realdb.info("a"), realdb.info("b")
    staffer, owner = a.users["ap_clerk"], b.users["cfo"]
    await realdb.subscribe("b", "scale")
    # `example.test` targets and a stubbed HTTP layer, as test_outbound_webhooks.
    monkeypatch.setattr(cfg, "webhooks_allow_private_targets", True)
    posts: list[str] = []

    async def fake_post(target_url, *_a, **_k):
        posts.append(target_url)
        return 200

    monkeypatch.setattr(delivery_mod, "_post", fake_post)
    control_mk = realdb.control_sessionmaker()
    sub, dlv = _make_sub_and_delivery(b.org_id)
    async with _b_child_of_a(realdb, provisioned=True):
        await _staffer_in_b(realdb, staffer)
        await _set_owner(realdb, b.org_id, owner)
        await _persist(control_mk, sub, dlv)
        await _written_by(realdb, b.org_id, config_suspension.KIND_WEBHOOK, str(sub.id), staffer)
        try:
            await _offboard(realdb, staffer)
            assert await _suspended(realdb, b.org_id, config_suspension.KIND_WEBHOOK, str(sub.id))
            async with control_mk() as s:
                row = await s.get(WebhookDelivery, dlv.id)
                row = await delivery_mod.process_delivery(s, row)
                assert row.status == DELIVERY_DEAD
            assert posts == []

            async with realdb.client(key="b", role="admin") as c:
                dead = (await c.get("/api/webhooks/deliveries", params={"status": "dead"})).json()
                assert str(dlv.id) in {r["id"] for r in dead}
                r = await c.post(f"/api/webhooks/deliveries/{dlv.id}/redeliver")
                assert r.status_code == 200, r.text
                assert r.json()["status"] == DELIVERY_DEAD
                assert posts == []
                (item,) = (await c.get("/api/organization/suspended-config")).json()["items"]
                assert item["kind"] == config_suspension.KIND_WEBHOOK

            async with realdb.client(key="b", role="cfo") as c:
                r = await c.post(
                    f"/api/organization/suspended-config/{item['id']}/confirm",
                    json={"step_up": {"password": PASSWORD}},
                )
                assert r.status_code == 200, r.text

            async with realdb.client(key="b", role="admin") as c:
                r = await c.post(f"/api/webhooks/deliveries/{dlv.id}/redeliver")
                assert r.status_code == 200, r.text
                assert r.json()["status"] == DELIVERY_DELIVERED
            assert posts == [sub.target_url]
        finally:
            await _restore(realdb, staffer)
            await _cleanup(control_mk, sub.id)


@pytest.mark.usefixtures("independence")
async def test_a_suspended_credential_refuses_money_dispatch_until_confirmed(realdb):
    """M3 (§703): a payment run, a card and an ERP push are refused, before
    any adapter is built, while their provider credential is suspended; the
    same calls go through once it is confirmed."""
    from types import SimpleNamespace

    from fastapi import HTTPException

    from app.api.cards import _require_card_adapter
    from app.api.payments import _require_payment_adapter
    from app.services.erp_export_gate import erp_export_refusal

    b = realdb.info("b")
    blocks = ("payments", "cards", "erp")
    for block in blocks:
        await _written_by(realdb, b.org_id, config_suspension.KIND_CREDENTIAL, block, None)
    async with realdb.control_sessionmaker()() as s:
        await s.execute(
            update(WorkspaceConfigWrite)
            .where(
                WorkspaceConfigWrite.organization_id == b.org_id,
                WorkspaceConfigWrite.kind == config_suspension.KIND_CREDENTIAL,
            )
            .values(suspended_at=datetime.now(UTC), suspended_reason="partner_staff_removed")
        )
        await s.commit()
        org = await s.get(Organization, b.org_id)
    invoice = SimpleNamespace(id=uuid.uuid4(), organization_id=b.org_id)
    for require in (_require_payment_adapter, _require_card_adapter):
        with pytest.raises(HTTPException) as exc:
            await require(org)
        assert exc.value.status_code == 409
        assert exc.value.detail["code"] == config_suspension.CREDENTIAL_SUSPENDED
    refused = await erp_export_refusal(None, invoice, possibly_posted=False)
    assert refused.code == config_suspension.CREDENTIAL_SUSPENDED
    assert refused.params == {"block": "erp"}

    # Confirmed: the same calls resolve (the harness's mock providers).
    async with realdb.control_sessionmaker()() as s:
        for row in await config_suspension.list_suspended(s, b.org_id):
            config_suspension.reconfirm(row, confirmer_id=b.users["admin"])
        await s.commit()
    assert await _require_payment_adapter(org) is not None
    assert await _require_card_adapter(org) is not None
    async with realdb.control_sessionmaker()() as s:
        assert not await config_suspension.credential_suspended(b.org_id, "erp", db=s)


@pytest.mark.usefixtures("independence", "session_redis")
async def test_the_sso_callback_override_belongs_to_the_sso_item(realdb):
    """L-C (§703): changing where sign-ins return to makes its writer the SSO
    item's writer (so it is suspended with SSO), the review names it, and
    discarding SSO removes it."""
    b = realdb.info("b")
    callback = "https://sso.client.example"
    async with realdb.control_sessionmaker()() as s:
        saved = (await s.get(Organization, b.org_id)).settings
    try:
        async with realdb.client(key="b", role="admin") as c:
            r = await c.put("/api/organization/branding", json={"sso_callback_base_url": callback})
            assert r.status_code == 200, r.text
        async with realdb.control_sessionmaker()() as s:
            assert (
                await config_suspension.last_writer(
                    s, b.org_id, config_suspension.KIND_SSO, config_suspension.SSO_KEY
                )
                == b.users["admin"]
            )
            row = (
                await s.execute(
                    select(WorkspaceConfigWrite).where(
                        WorkspaceConfigWrite.organization_id == b.org_id,
                        WorkspaceConfigWrite.kind == config_suspension.KIND_SSO,
                    )
                )
            ).scalar_one()
            org = await s.get(Organization, b.org_id)
            assert callback in (await config_suspension.target_of(s, org, row) or "")
            await config_suspension.discard_item(s, org, row)
            await s.commit()
        async with realdb.control_sessionmaker()() as s:
            brand = (await s.get(Organization, b.org_id)).settings.get("brand") or {}
            assert "sso_callback_base_url" not in brand
    finally:
        async with realdb.control_sessionmaker()() as s:
            org = await s.get(Organization, b.org_id)
            org.settings = saved
            await s.commit()

"""The dashboard's first-run fields: org-wide emptiness and the setup checklist.

Two defects from #635, one decision (`docs/decisions.md` §315):

* **Emptiness is a property of the workspace, not of the selected entity.**
  The dashboard decided "brand-new workspace" from `total_invoices`, which is
  entity-scoped — so an established tenant that added a subsidiary was greeted
  with "upload your first invoice" on switching to it.
  `organization_has_invoices` answers the workspace question unscoped.
* **An admin on an empty workspace gets a setup checklist**, each step ticked
  only from a fact another feature already owns (`services/onboarding.py`).
  Nothing here is stored; each test flips the OWNING data and watches the flag
  follow it, because a flag that could be ticked any other way would be a tick
  that lies.

Runs against the `realdb` harness (skips without `pnpm db:up`).
"""

from __future__ import annotations

import uuid
from decimal import Decimal
from types import SimpleNamespace

import pytest
from sqlalchemy import update

from app.config import settings as app_settings
from app.models.invoice import Invoice, InvoiceStatus
from app.models.organization import Organization
from app.models.vendor import Vendor
from app.models.workflow import WorkflowDefinition
from app.services.erp_connection_check import (
    CONNECTION_CHECK_KEY,
    config_digest,
    credentials_written_at,
)
from app.services.onboarding import compute_onboarding

pytestmark = pytest.mark.asyncio

TENANT = "a"

ALL_FALSE_BUT_USERS = {
    "company": False,
    # The harness seeds one user per system role, so this tenant always has
    # more than one; the single-user case is pinned directly below.
    "users": True,
    "security": False,
    "erp": False,
    "vendors": False,
    "workflow": False,
    "email_intake": False,
}


async def _set_settings(realdb, value: dict) -> None:
    async with realdb.control_sessionmaker()() as s:
        await s.execute(
            update(Organization)
            .where(Organization.id == realdb.info(TENANT).org_id)
            .values(settings=value)
        )
        await s.commit()


NETSUITE = {
    "type": "netsuite",
    "integration_method": "direct",
    "account_id": "123",
    "consumer_key": "ck",
    "token_id": "tid",
}


async def _passed_check(realdb, erp: dict) -> dict:
    """The record a passed test of ``erp`` (as saved) leaves."""
    async with realdb.control_sessionmaker()() as s:
        stamp = await credentials_written_at(s, realdb.info(TENANT).org_id)
    return {"digest": config_digest(erp, stamp), "at": "2026-12-01T00:00:00+00:00"}


async def _erp_step(realdb) -> bool:
    async with realdb.client(key=TENANT, role="admin") as c:
        return (await c.get("/api/dashboard")).json()["onboarding"]["erp"]


async def _add_invoice(realdb, *, entity_id: uuid.UUID | None = None) -> None:
    async with realdb.sessionmaker(TENANT)() as s:
        s.add(
            Invoice(
                organization_id=realdb.info(TENANT).org_id,
                entity_id=entity_id,
                invoice_number=f"ONB-{uuid.uuid4().hex[:8]}",
                vendor_name="First Vendor",
                amount=Decimal("100.00"),
                currency="USD",
                status=InvoiceStatus.new,
            )
        )
        await s.commit()


async def test_admin_on_an_empty_workspace_gets_the_checklist(realdb):
    async with realdb.client(key=TENANT, role="admin") as c:
        body = (await c.get("/api/dashboard")).json()

    assert body["total_invoices"] == 0
    assert body["organization_has_invoices"] is False
    assert body["onboarding"] == ALL_FALSE_BUT_USERS


@pytest.mark.parametrize("role", ["ap_manager", "ap_clerk", "cfo"])
async def test_a_non_admin_gets_no_checklist(realdb, role):
    """Setup is the admin's job, and the checklist describes the tenant's
    configuration — another role reads the empty state, not the steps."""
    async with realdb.client(key=TENANT, role=role) as c:
        body = (await c.get("/api/dashboard")).json()

    assert body["organization_has_invoices"] is False
    assert body["onboarding"] is None


async def test_each_flag_follows_the_data_that_owns_it(realdb, monkeypatch):
    org_id = realdb.info(TENANT).org_id
    monkeypatch.setattr(app_settings, "email_intake_domain", "intake.example.test")

    await _set_settings(
        realdb,
        {
            # The organization NAME is set at signup, so a profile counts as
            # filled only when something beyond it is.
            "company": {"name": "Acme", "address": "1 Main St"},
            "mfa": {"required": True},
            "erp": NETSUITE,
            "email_intake": {"token": "abc123", "enabled": True},
            # A credentials ERP counts once its saved configuration passed a
            # connection test (pinned on its own below).
            CONNECTION_CHECK_KEY: await _passed_check(realdb, NETSUITE),
        },
    )
    mk = realdb.sessionmaker(TENANT)
    async with mk() as s:
        s.add(Vendor(organization_id=org_id, name="Paper Co"))
        defn = WorkflowDefinition(
            organization_id=org_id, name="Default Workflow", steps_config={}, is_default=True
        )
        s.add(defn)
        await s.commit()
        defn_id = defn.id

    async with realdb.client(key=TENANT, role="admin") as c:
        progress = (await c.get("/api/dashboard")).json()["onboarding"]
    # One definition, never saved since it was created: that is the default
    # every tenant is provisioned with, and not evidence anyone reviewed it.
    assert progress == {flag: flag != "workflow" for flag in ALL_FALSE_BUT_USERS}

    # Saving it — in a later transaction, as the builder does — is the signal.
    # `updated_at` is `onupdate=now()`, and Postgres `now()` is per transaction.
    async with mk() as s:
        saved = await s.get(WorkflowDefinition, defn_id)
        saved.name = "Two approvers over 5k"
        await s.commit()

    async with realdb.client(key=TENANT, role="admin") as c:
        dash = (await c.get("/api/dashboard")).json()["onboarding"]
        alone = (await c.get("/api/dashboard/onboarding")).json()

    assert all(dash.values()), dash
    # The settings page's endpoint is the same derivation, not a second one.
    assert alone == {**dash, "organization_has_invoices": False, "setup_guide_hidden": False}


async def test_blank_profile_fields_and_mock_erp_do_not_count(realdb):
    await _set_settings(
        realdb,
        {
            "company": {"name": "Acme", "address": "  ", "tax_id": "", "logo_url": "x.png"},
            "mfa": {"required": False},
            "sso": {"enabled": False},
            "erp": {"type": "mock", "integration_method": "direct"},
        },
    )
    async with realdb.client(key=TENANT, role="admin") as c:
        progress = (await c.get("/api/dashboard")).json()["onboarding"]

    assert progress == ALL_FALSE_BUT_USERS


async def test_sso_counts_as_securing_sign_in(realdb):
    await _set_settings(realdb, {"sso": {"enabled": True}})
    async with realdb.client(key=TENANT, role="admin") as c:
        progress = (await c.get("/api/dashboard")).json()["onboarding"]
    assert progress["security"] is True


async def test_a_lone_admin_has_not_invited_anyone(realdb):
    """Signup creates exactly one user. An org whose only member is its
    admin has invited nobody — computed against an org id with no other
    member, since the harness tenants carry one user per role."""
    async with realdb.sessionmaker(TENANT)() as db, realdb.control_sessionmaker()() as ctrl:
        progress = await compute_onboarding(
            db=db, control_db=ctrl, org=SimpleNamespace(id=uuid.uuid4(), settings={})
        )
    assert progress.users is False


async def test_the_checklist_outlives_the_first_invoice_while_steps_are_open(realdb):
    """The first invoice no longer retires the checklist: an admin still
    sees it while any setup step is open (decisions §672)."""
    await _add_invoice(realdb)
    async with realdb.client(key=TENANT, role="admin") as c:
        body = (await c.get("/api/dashboard")).json()

    assert body["organization_has_invoices"] is True
    assert body["onboarding"] == ALL_FALSE_BUT_USERS


async def test_the_checklist_retires_once_every_card_step_is_done_and_an_invoice_exists(
    realdb, monkeypatch
):
    """Only the steps the card LISTS keep it open. Email intake is a Getting
    started item the card never shows, so leaving it unset must not hold the
    card on screen for ever (decisions §672)."""
    from app.services.onboarding import OnboardingProgress

    async def _card_steps_done(**_kw):
        return OnboardingProgress(**{k: k != "email_intake" for k in ALL_FALSE_BUT_USERS})

    monkeypatch.setattr("app.api.dashboard.compute_onboarding", _card_steps_done)
    async with realdb.client(key=TENANT, role="admin") as c:
        empty = (await c.get("/api/dashboard")).json()
    # Every step done but no invoice yet: the first invoice is still open.
    assert empty["onboarding"] == {k: k != "email_intake" for k in ALL_FALSE_BUT_USERS}

    await _add_invoice(realdb)
    async with realdb.client(key=TENANT, role="admin") as c:
        body = (await c.get("/api/dashboard")).json()
    assert body["onboarding"] is None


async def test_a_hidden_setup_guide_is_neither_sent_nor_computed(realdb, monkeypatch):
    """An admin who hides the card for the workspace stops seeing it with
    steps still open, and the dashboard stops paying for the derivation; the
    settings panel can show it again."""
    computed = []
    real = compute_onboarding

    async def _counting(**kw):
        computed.append(1)
        return await real(**kw)

    monkeypatch.setattr("app.api.dashboard.compute_onboarding", _counting)
    await _set_settings(realdb, {"company": {"name": "Acme", "address": "1 Main St"}})
    await _add_invoice(realdb)

    async with realdb.client(key=TENANT, role="admin") as c:
        assert (await c.get("/api/dashboard")).json()["onboarding"] is not None
        assert len(computed) == 1

        r = await c.put("/api/dashboard/setup-guide", json={"hidden": True})
        assert r.status_code == 200, r.text
        assert r.json() == {"hidden": True}
        assert (await c.get("/api/dashboard")).json()["onboarding"] is None
        assert len(computed) == 1
        assert (await c.get("/api/dashboard/onboarding")).json()["setup_guide_hidden"] is True

        r = await c.put("/api/dashboard/setup-guide", json={"hidden": False})
        assert r.json() == {"hidden": False}
        assert (await c.get("/api/dashboard")).json()["onboarding"] is not None

    # Written beside the rest of `settings`, which it carried.
    async with realdb.control_sessionmaker()() as s:
        org = await s.get(Organization, realdb.info(TENANT).org_id)
        assert org.settings["company"] == {"name": "Acme", "address": "1 Main St"}
        assert org.settings["setup_guide"] == {"hidden": False}


@pytest.mark.parametrize("body", [{"hidden": "yes"}, {"hidden": 1}, {}, {"hidden": True, "x": 1}])
async def test_the_setup_guide_writer_takes_a_real_bool_only(realdb, body):
    async with realdb.client(key=TENANT, role="admin") as c:
        r = await c.put("/api/dashboard/setup-guide", json=body)
    assert r.status_code == 422, r.text


@pytest.mark.parametrize("role", ["ap_manager", "ap_clerk", "cfo"])
async def test_only_an_admin_hides_the_setup_guide(realdb, role):
    async with realdb.client(key=TENANT, role=role) as c:
        r = await c.put("/api/dashboard/setup-guide", json={"hidden": True})
    assert r.status_code == 403


async def test_the_card_steps_are_the_webs():
    """The server retires the card on the steps the web renders: one list,
    held equal across the two languages."""
    import re
    from pathlib import Path

    from app.services.onboarding import DASHBOARD_SETUP_STEPS

    ts = (Path(__file__).resolve().parents[2] / "frontend/src/lib/utils/onboarding.ts").read_text()
    block = re.search(r"export const DASHBOARD_SETUP_STEPS = \[(.*?)\]", ts, re.S)
    assert block, "DASHBOARD_SETUP_STEPS not found in onboarding.ts"
    assert tuple(re.findall(r"'([a-z_]+)'", block.group(1))) == DASHBOARD_SETUP_STEPS


@pytest.mark.parametrize(
    ("erp", "connected"),
    [
        # An OAuth ERP selected but never connected (consent abandoned).
        ({"type": "quickbooks_online", "integration_method": "direct"}, False),
        # A connection block left behind by another provider.
        (
            {
                "type": "quickbooks_online",
                "integration_method": "direct",
                "oauth": {"provider": "xero", "connection_id": "c1"},
            },
            False,
        ),
        # Consent lapsed: needs reconnecting.
        (
            {
                "type": "quickbooks_online",
                "integration_method": "direct",
                "oauth": {"provider": "quickbooks_online", "needs_reconnect": True},
            },
            False,
        ),
        (
            {
                "type": "quickbooks_online",
                "integration_method": "direct",
                "oauth": {"provider": "quickbooks_online", "connection_id": "c1"},
            },
            True,
        ),
    ],
)
async def test_an_oauth_erp_counts_only_once_connected(realdb, erp, connected):
    await _set_settings(realdb, {"erp": erp})
    async with realdb.client(key=TENANT, role="admin") as c:
        progress = (await c.get("/api/dashboard")).json()["onboarding"]
    assert progress["erp"] is connected


@pytest.mark.plan("scale")
async def test_a_credentials_erp_counts_only_once_its_saved_configuration_passes_a_test(
    realdb, monkeypatch
):
    """Merge.dev and the stored-credential ERPs have no consent block to read:
    saving the form proves nothing. A passed "Test connection" of the SAVED
    configuration is recorded and read back; the dashboard never calls the
    ERP, and a later change to the configuration reopens the step."""
    from app.services.erp_adapters import netsuite

    calls: list[dict] = []
    outcome = {"ok": False}

    async def fake_test_connection(self):
        calls.append(dict(self.config))
        return outcome["ok"]

    monkeypatch.setattr(netsuite.NetSuiteAdapter, "test_connection", fake_test_connection)
    await _set_settings(realdb, {"erp": dict(NETSUITE)})
    assert await _erp_step(realdb) is False

    async with realdb.client(key=TENANT, role="admin") as c:
        shown = (await c.get("/api/organization")).json()["settings"]["erp"]
        # A failed test records nothing.
        resp = await c.post("/api/organization/test-erp", json={**shown, "consumer_secret": ""})
        assert resp.json()["success"] is False
        assert await _erp_step(realdb) is False
        outcome["ok"] = True
        # A passing test of UNSAVED edits says nothing about the saved
        # connection: neither another account, nor a secret the form carries.
        await c.post("/api/organization/test-erp", json={**shown, "account_id": "999"})
        await c.post("/api/organization/test-erp", json={**shown, "consumer_secret": "typed"})
        assert await _erp_step(realdb) is False
        # The saved configuration, as the form shows it.
        resp = await c.post("/api/organization/test-erp", json={**shown, "consumer_secret": ""})
        assert resp.json()["success"] is True

    calls_before = len(calls)
    assert await _erp_step(realdb) is True
    assert len(calls) == calls_before  # read from the record, no ERP call

    # Re-pointing the saved configuration leaves the record behind it.
    async with realdb.control_sessionmaker()() as s:
        org = await s.get(Organization, realdb.info(TENANT).org_id)
        kept = dict(org.settings or {})
    assert CONNECTION_CHECK_KEY in kept
    await _set_settings(realdb, {**kept, "erp": {**NETSUITE, "account_id": "456"}})
    assert await _erp_step(realdb) is False


async def test_a_credentials_erp_counts_after_a_status_sync_pass_on_its_company(realdb):
    """A completed status-sync pass against the configured company is proof
    too; one recorded for another company is not."""
    from app.services.erp_link_realm import connection_realm
    from app.services.erp_status_sync import DIRECT_MARK_KEY

    realm = connection_realm(NETSUITE)
    mark = {"through": "2026-12-01T00:00:00+00:00"}
    await _set_settings(realdb, {"erp": NETSUITE, DIRECT_MARK_KEY: {**mark, "realm": "x:y"}})
    assert await _erp_step(realdb) is False
    await _set_settings(realdb, {"erp": NETSUITE, DIRECT_MARK_KEY: {**mark, "realm": realm}})
    assert await _erp_step(realdb) is True


@pytest.mark.plan("scale")
async def test_a_new_entity_on_an_established_workspace_is_not_a_new_workspace(realdb):
    """The #635 case: switching to a subsidiary with no invoices yet must not
    read as a brand-new workspace — the scoped count is zero, the org's is not."""
    async with realdb.client(key=TENANT, role="admin") as c:
        r = await c.post("/api/entities", json={"name": "New Sub", "slug": "new-sub"})
        assert r.status_code == 201, r.text
        sub_id = r.json()["id"]
        default_id = next(e["id"] for e in (await c.get("/api/entities")).json() if e["is_default"])

    await _add_invoice(realdb, entity_id=uuid.UUID(default_id))

    async with realdb.client(key=TENANT, role="admin") as c:
        scoped = (await c.get("/api/dashboard", headers={"X-Entity-ID": sub_id})).json()

    assert scoped["total_invoices"] == 0
    assert scoped["organization_has_invoices"] is True
    # The checklist still rides along while setup steps are open (§672); what
    # this pins is that the workspace is not read as empty.


@pytest.mark.parametrize("role", ["ap_manager", "ap_clerk", "cfo"])
async def test_the_onboarding_endpoint_is_admin_only(realdb, role):
    async with realdb.client(key=TENANT, role=role) as c:
        r = await c.get("/api/dashboard/onboarding")
    assert r.status_code == 403

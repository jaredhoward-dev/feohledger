"""Partner self-service — provision a brand-NEW child tenant (`/api/partner`).

Covers `POST /api/partner/children/provision`: a partner admin spins up a fresh
tenant already parented to its own org in one step (the new-tenant counterpart of
`attach_child`, which adopts an *existing* consenting org).

  * Happy path — provisioning creates the org + tenant DB, stamps
    `parent_org_id = caller org`, returns the child summary with NO credential
    (the child admin is emailed a set-password link instead, decisions §283),
    and shows up under the partner's overview.
  * Audit — `partner.child_provisioned` on the partner's trail (org id, slug
    and the owner address the partner named, decisions §703; never the link)
    + `partner.parent_linked` on the child's, naming that address too.
  * **The authorization headline** — there is no `parent_org_id` input; the new
    tenant is ALWAYS parented to the caller. A partner can't provision under a
    different parent.
  * RBAC — a non-admin is 403; unauth is 401.
  * Slug collision — provisioning a slug already in use is a clean 409 (no
    half-created tenant), and an invalid slug is a 422.

Each provisioning test creates a REAL tenant DB; a `finally` drops the DB and the
control-plane org/user rows so the suite stays order-independent and leaves no
orphan databases behind.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime

import asyncpg
import pytest
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.config import settings
from app.database import _make_tenant_url
from app.models.billing import Subscription
from app.models.organization import Organization
from app.models.user import User
from app.models.workflow import AuditLog
from app.services.tenant_provisioning import _parse_maintenance_dsn
from tests.partner_capability_helpers import granted_partner
from tests.set_password_mail import capture_outbox, link_mode, link_token, set_password_link


@pytest.fixture(autouse=True)
async def _a_is_partner(realdb):
    """Tenant "a" is the partner in this module: the operator granted it the
    capability every `/api/partner` route requires (decisions §574)."""
    async with granted_partner(realdb, "a"):
        yield


def _unique_slug(prefix: str = "pchild") -> str:
    # Slug must be lowercase letters/digits (+ internal hyphens) per validate_slug_format.
    return f"{prefix}{uuid.uuid4().hex[:10]}"


async def _drop_provisioned(realdb, slug: str) -> None:
    """Tear down a provisioned child: delete its control-plane org/user rows and
    drop the `feoh_<slug>` tenant DB. Idempotent — safe even if provisioning failed
    partway (provision_tenant already drops its own orphan DB on failure)."""
    async with realdb.control_sessionmaker()() as s:
        org = (
            await s.execute(select(Organization).where(Organization.slug == slug))
        ).scalar_one_or_none()
        if org is not None:
            user_ids = (
                (await s.execute(select(User.id).where(User.organization_id == org.id)))
                .scalars()
                .all()
            )
            if user_ids:
                # Their memberships and role grants cascade with the accounts.
                await s.execute(delete(User).where(User.id.in_(user_ids)))
            # provision_tenant now binds every org to a baseline "free"
            # Subscription (issue #180) — drop it before the org, or the FK
            # to organizations blocks the delete.
            await s.execute(delete(Subscription).where(Subscription.organization_id == org.id))
            await s.execute(delete(Organization).where(Organization.id == org.id))
            await s.commit()

    db_name = f"{settings.tenant_db_prefix}{slug}"
    conn = await asyncpg.connect(**_parse_maintenance_dsn())
    try:
        await conn.execute(f'DROP DATABASE IF EXISTS "{db_name}" WITH (FORCE)')
    finally:
        await conn.close()


async def _parent_of(realdb, slug: str):
    async with realdb.control_sessionmaker()() as s:
        return (
            await s.execute(select(Organization.parent_org_id).where(Organization.slug == slug))
        ).scalar_one_or_none()


async def _audit_rows(realdb, tenant_key: str, action: str) -> list:
    async with realdb.sessionmaker(tenant_key)() as s:
        return (await s.execute(select(AuditLog).where(AuditLog.action == action))).scalars().all()


# ---------------------------------------------------------------------------
# Happy path + audit
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_provision_creates_child_stamped_to_caller(realdb, monkeypatch):
    sent = capture_outbox(monkeypatch)
    slug = _unique_slug()
    try:
        async with realdb.client(key="a", role="admin") as c:
            resp = await c.post(
                "/api/partner/children/provision",
                json={
                    "name": "Provisioned Co",
                    "slug": slug,
                    "admin_email": f"admin@{slug}.test",
                },
            )
        assert resp.status_code == 201, resp.text
        body = resp.json()
        assert body["slug"] == slug
        assert body["name"] == "Provisioned Co"
        assert body["admin_email"] == f"admin@{slug}.test"
        # No credential reaches the partner: the child's admin is mailed a
        # set-password link to the child's own host, and has no password yet.
        assert "temp_password" not in body
        assert body["set_password_email_sent"] is True
        assert body["set_password_link_expires_at"]
        # The set-password link, then the notice naming the partner that now
        # manages the workspace (decisions §679) — both to the new admin.
        assert len(sent) == 2
        assert sent[0].to == f"admin@{slug}.test"
        assert sent[1].to == f"admin@{slug}.test"
        assert "now manages this workspace" in sent[1].subject
        assert f"//{slug}." in set_password_link(sent[0])
        assert link_mode(sent[0]) == "set"
        token = link_token(sent[0])
        assert token not in resp.text
        async with realdb.control_sessionmaker()() as s:
            admin = (
                await s.execute(select(User).where(User.email == f"admin@{slug}.test"))
            ).scalar_one()
        assert admin.hashed_password is None
        assert admin.must_change_password is False
        async with realdb.client(key="a", role=None) as anon:
            check = await anon.post("/api/auth/reset-password/check", json={"token": token})
        assert check.status_code == 200, check.text
        assert check.json()["email"] == f"admin@{slug}.test"

        # The new org is parented to the caller (org "a").
        assert await _parent_of(realdb, slug) == realdb.info("a").org_id

        # It now shows up under the partner's overview.
        async with realdb.client(key="a", role="admin") as c:
            overview = (await c.get("/api/partner")).json()
        assert overview["is_partner"] is True
        assert any(child["slug"] == slug for child in overview["children"])
    finally:
        await _drop_provisioned(realdb, slug)


@pytest.mark.asyncio
async def test_provision_audits_both_trails_pii_free(realdb, monkeypatch):
    sent = capture_outbox(monkeypatch)
    slug = _unique_slug()
    try:
        async with realdb.client(key="a", role="admin") as c:
            resp = await c.post(
                "/api/partner/children/provision",
                json={
                    "name": "Audited Co",
                    "slug": slug,
                    "admin_email": f"founder@{slug}.test",
                },
            )
        assert resp.status_code == 201, resp.text
        token = link_token(sent[0])

        # Partner trail: child_provisioned, with the child org id + slug and
        # the owner address the partner named (decisions §703), never the
        # set-password link.
        a_rows = await _audit_rows(realdb, "a", "partner.child_provisioned")
        assert a_rows
        details = a_rows[-1].details
        assert details.get("child_slug") == slug
        assert "child_org_id" in details
        assert details.get("owner_email") == f"founder@{slug}.test"
        assert details.get("partner_admins_notified") == 0
        blob = str(details)
        assert token not in blob
        assert details.get("set_password_email_sent") is True

        # Child trail: parent_linked points back at the partner.
        child_db = f"{settings.tenant_db_prefix}{slug}"
        engine = create_async_engine(_make_tenant_url(child_db))
        try:
            async with async_sessionmaker(engine, expire_on_commit=False)() as s:
                child_rows = (
                    (
                        await s.execute(
                            select(AuditLog).where(AuditLog.action == "partner.parent_linked")
                        )
                    )
                    .scalars()
                    .all()
                )
            assert child_rows
            assert child_rows[-1].details.get("partner_org_id") == str(realdb.info("a").org_id)
        finally:
            await engine.dispose()
    finally:
        await _drop_provisioned(realdb, slug)


# ---------------------------------------------------------------------------
# RBAC
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_provision_admin_only(realdb):
    slug = _unique_slug()
    try:
        async with realdb.client(key="a", role="ap_manager") as c:
            resp = await c.post(
                "/api/partner/children/provision",
                json={"name": "Nope Co", "slug": slug, "admin_email": f"x@{slug}.test"},
            )
        assert resp.status_code == 403
        # Nothing was created.
        assert await _parent_of(realdb, slug) is None
    finally:
        await _drop_provisioned(realdb, slug)


@pytest.mark.asyncio
async def test_provision_requires_auth(realdb):
    slug = _unique_slug()
    try:
        async with realdb.client(key="a", role=None) as c:
            resp = await c.post(
                "/api/partner/children/provision",
                json={"name": "Nope Co", "slug": slug, "admin_email": f"x@{slug}.test"},
            )
        assert resp.status_code == 401
        assert await _parent_of(realdb, slug) is None
    finally:
        await _drop_provisioned(realdb, slug)


# ---------------------------------------------------------------------------
# Slug collision + validation
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_provision_slug_collision_is_409(realdb):
    """Provisioning a slug already taken (an existing tenant) is a clean 409 —
    no half-created tenant, no 500."""
    # Tenant A is seeded by the harness — its slug is taken.
    taken = realdb.info("a").slug
    async with realdb.client(key="a", role="admin") as c:
        resp = await c.post(
            "/api/partner/children/provision",
            json={"name": "Clash Co", "slug": taken, "admin_email": "x@clash.test"},
        )
    assert resp.status_code == 409
    # The existing tenant was not re-parented or otherwise disturbed.
    assert await _parent_of(realdb, taken) is None


@pytest.mark.asyncio
async def test_provision_invalid_slug_is_422(realdb):
    async with realdb.client(key="a", role="admin") as c:
        resp = await c.post(
            "/api/partner/children/provision",
            json={"name": "Bad Slug Co", "slug": "Bad Slug!", "admin_email": "x@bad.test"},
        )
    assert resp.status_code == 422


@pytest.mark.asyncio
async def test_provision_refuses_a_reserved_erasure_owner_address(realdb):
    """A partner cannot name an owner on ``redacted.invalid``: only an
    erasure writes such an address (decisions §829)."""
    slug = _unique_slug()
    try:
        async with realdb.client(key="a", role="admin") as c:
            resp = await c.post(
                "/api/partner/children/provision",
                json={
                    "name": "Reserved Co",
                    "slug": slug,
                    "owner_email": f"erased+{uuid.uuid4()}@redacted.invalid",
                    "owner_name": "Not A Person",
                },
            )
        assert resp.status_code == 422, resp.text
        assert resp.json()["detail"] == "Enter a valid admin email address."
        assert await _parent_of(realdb, slug) is None
    finally:
        await _drop_provisioned(realdb, slug)


@pytest.mark.asyncio
async def test_provision_invalid_email_is_422(realdb):
    slug = _unique_slug()
    try:
        async with realdb.client(key="a", role="admin") as c:
            resp = await c.post(
                "/api/partner/children/provision",
                json={"name": "Bad Email Co", "slug": slug, "admin_email": "not-an-email"},
            )
        assert resp.status_code == 422
        # No tenant created.
        assert await _parent_of(realdb, slug) is None
    finally:
        await _drop_provisioned(realdb, slug)


# ---------------------------------------------------------------------------
# The child admin's set-password link
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_provision_reports_an_undelivered_link_instead_of_failing(realdb, monkeypatch):
    """The tenant already exists when the link is mailed and cannot be unwound
    here, so a failed send is reported (`set_password_email_sent: false`) — the
    admin's way in is then Forgot password — rather than a 5xx over a tenant
    that was in fact created."""
    capture_outbox(monkeypatch, fail=True)
    slug = _unique_slug()
    try:
        async with realdb.client(key="a", role="admin") as c:
            resp = await c.post(
                "/api/partner/children/provision",
                json={"name": "Mail Down Co", "slug": slug, "admin_email": f"a@{slug}.test"},
            )
        assert resp.status_code == 201, resp.text
        body = resp.json()
        assert body["set_password_email_sent"] is False
        assert body["set_password_link_expires_at"] is None
        assert await _parent_of(realdb, slug) == realdb.info("a").org_id
    finally:
        await _drop_provisioned(realdb, slug)


@pytest.mark.asyncio
async def test_provision_absorbs_the_502_send_failure_and_forgot_password_recovers(
    realdb, monkeypatch
):
    """The admin and portal invites surface a failed send as 502
    `set_password_email_failed` (`send_set_password_email`). Partner
    provisioning catches that same refusal (decisions §443): the response is
    the 201 with `set_password_email_sent: false`, the partner trail records
    the false, the admin is left with no password (no credential anywhere),
    and Forgot password — the documented way in — mails the admin a link on
    the child's own host."""
    from app.utils.detached_tasks import drain_detached

    capture_outbox(monkeypatch, fail=True)
    slug = _unique_slug()
    admin_email = f"founder@{slug}.test"
    try:
        async with realdb.client(key="a", role="admin") as c:
            resp = await c.post(
                "/api/partner/children/provision",
                json={"name": "Mail Down Co", "slug": slug, "admin_email": admin_email},
            )
        assert resp.status_code == 201, resp.text
        assert "set_password_email_failed" not in resp.text
        assert resp.json()["set_password_email_sent"] is False

        rows = await _audit_rows(realdb, "a", "partner.child_provisioned")
        mine = [r for r in rows if r.details.get("child_slug") == slug]
        assert len(mine) == 1
        assert mine[0].details.get("set_password_email_sent") is False

        async with realdb.control_sessionmaker()() as s:
            admin = (await s.execute(select(User).where(User.email == admin_email))).scalar_one()
        assert admin.hashed_password is None
        assert admin.is_active is True

        sent = capture_outbox(monkeypatch)  # mail is back
        async with realdb.client(key="a", role=None) as anon:
            forgot = await anon.post("/api/auth/forgot-password", json={"email": admin_email})
        assert forgot.status_code == 200, forgot.text
        await drain_detached()
        assert [m.to for m in sent] == [admin_email]
        assert f"//{slug}." in set_password_link(sent[0])
    finally:
        await _drop_provisioned(realdb, slug)


@pytest.mark.asyncio
async def test_provision_without_a_tenant_url_is_refused_before_creating(realdb, monkeypatch):
    """No base URL → neither the link nor forgot-password could reach the
    admin, so nothing is provisioned (no orphan database)."""
    monkeypatch.setattr(settings, "tenant_url_template", "", raising=True)
    slug = _unique_slug()
    try:
        async with realdb.client(key="a", role="admin") as c:
            resp = await c.post(
                "/api/partner/children/provision",
                json={"name": "Nowhere Co", "slug": slug, "admin_email": f"a@{slug}.test"},
            )
        assert resp.status_code == 503, resp.text
        assert resp.json()["detail"]["code"] == "set_password_link_unavailable"
        async with realdb.control_sessionmaker()() as s:
            created = (
                await s.execute(select(Organization).where(Organization.slug == slug))
            ).scalar_one_or_none()
        assert created is None
    finally:
        await _drop_provisioned(realdb, slug)


@pytest.mark.asyncio
async def test_provision_rechecks_the_capability_under_the_partner_lock(realdb, monkeypatch):
    """Decisions §578: an operator revoke that commits after the route's
    (unlocked) capability check but before the partner's row is locked is seen
    by the re-read under that lock — refused coded, nothing provisioned."""
    from app.api import partner as partner_api
    from tests.partner_capability_helpers import set_is_partner

    real_lock = partner_api.lock_organization

    async def _revoked_meanwhile(db, org):
        await set_is_partner(realdb, "a", False)  # the operator's revoke commits
        return await real_lock(db, org)

    monkeypatch.setattr(partner_api, "lock_organization", _revoked_meanwhile)
    provisioned = []

    async def _never(**kwargs):  # pragma: no cover - reaching it is the failure
        provisioned.append(kwargs)
        raise AssertionError("provisioned after the capability was revoked")

    monkeypatch.setattr(partner_api, "provision_tenant", _never)
    slug = _unique_slug()
    async with realdb.client(key="a", role="admin") as c:
        resp = await c.post(
            "/api/partner/children/provision",
            json={"name": "Late Co", "slug": slug, "admin_email": f"a@{slug}.test"},
        )
    assert resp.status_code == 403, resp.text
    assert resp.json()["detail"]["code"] == "partner_capability_required"
    assert provisioned == []


# ---------------------------------------------------------------------------
# The child-workspace cap (decisions §679)
# ---------------------------------------------------------------------------


async def _cap_state(realdb, key: str = "a") -> tuple[int | None, int]:
    async with realdb.control_sessionmaker()() as s:
        row = (
            await s.execute(
                select(
                    Organization.partner_child_limit, Organization.partner_children_provisioned
                ).where(Organization.id == realdb.info(key).org_id)
            )
        ).one()
    return row[0], row[1]


@pytest.mark.asyncio
async def test_provision_counts_toward_the_cap_and_detach_does_not_give_it_back(
    realdb, monkeypatch
):
    capture_outbox(monkeypatch)
    slug = _unique_slug()
    try:
        async with realdb.client(key="a", role="admin") as c:
            before = (await c.get("/api/partner")).json()
            assert before["children_provisioned"] == 0
            assert before["child_limit"] == settings.partner_child_limit_default
            resp = await c.post(
                "/api/partner/children/provision",
                json={"name": "Counted Co", "slug": slug, "admin_email": f"a@{slug}.test"},
            )
            assert resp.status_code == 201, resp.text
            assert (await c.get("/api/partner")).json()["children_provisioned"] == 1

            # Detaching leaves the workspace (and its database) in existence:
            # the slot it took stays spent.
            detach = await c.delete(f"/api/partner/children/{resp.json()['id']}")
            assert detach.status_code == 200
            assert (await c.get("/api/partner")).json()["children_provisioned"] == 1
        assert await _cap_state(realdb) == (None, 1)
    finally:
        await _drop_provisioned(realdb, slug)


@pytest.mark.asyncio
async def test_provision_at_the_operator_limit_is_refused_coded_before_any_work(
    realdb, monkeypatch
):
    from app.api import partner as partner_api
    from tests.partner_capability_helpers import set_child_cap

    async def _never(**kwargs):  # pragma: no cover - reaching it is the failure
        raise AssertionError("provisioned past the cap")

    monkeypatch.setattr(partner_api, "provision_tenant", _never)
    await set_child_cap(realdb, "a", limit=2, provisioned=2)
    slug = _unique_slug()
    async with realdb.client(key="a", role="admin") as c:
        # Refused before the slug is even validated: nothing else matters.
        resp = await c.post(
            "/api/partner/children/provision",
            json={"name": "Over Co", "slug": "Not A Slug!", "admin_email": f"a@{slug}.test"},
        )
    assert resp.status_code == 409, resp.text
    detail = resp.json()["detail"]
    assert detail["code"] == "partner_child_limit_reached"
    assert detail["params"] == {"limit": 2}
    assert await _cap_state(realdb) == (2, 2)
    assert await _parent_of(realdb, slug) is None


@pytest.mark.asyncio
async def test_the_platform_default_applies_when_no_limit_is_set(realdb, monkeypatch):
    from app.api import partner as partner_api

    async def _never(**kwargs):  # pragma: no cover - reaching it is the failure
        raise AssertionError("provisioned past the default cap")

    monkeypatch.setattr(partner_api, "provision_tenant", _never)
    monkeypatch.setattr(settings, "partner_child_limit_default", 0)
    slug = _unique_slug()
    async with realdb.client(key="a", role="admin") as c:
        resp = await c.post(
            "/api/partner/children/provision",
            json={"name": "None Co", "slug": slug, "admin_email": f"a@{slug}.test"},
        )
        assert resp.status_code == 409, resp.text
        assert resp.json()["detail"]["params"] == {"limit": 0}
        assert (await c.get("/api/partner")).json()["child_limit"] == 0


@pytest.mark.asyncio
async def test_the_cap_is_rechecked_under_the_partner_lock(realdb, monkeypatch):
    """Two provisions at the last slot: the one that locks second sees the
    first's increment (here, committed between the unlocked check and the
    lock) and is refused, with nothing created."""
    from app.api import partner as partner_api
    from tests.partner_capability_helpers import set_child_cap

    await set_child_cap(realdb, "a", limit=1, provisioned=0)
    real_lock = partner_api.lock_organization

    async def _other_provision_meanwhile(db, org):
        await set_child_cap(realdb, "a", limit=1, provisioned=1)
        return await real_lock(db, org)

    async def _never(**kwargs):  # pragma: no cover - reaching it is the failure
        raise AssertionError("provisioned past the cap")

    monkeypatch.setattr(partner_api, "lock_organization", _other_provision_meanwhile)
    monkeypatch.setattr(partner_api, "provision_tenant", _never)
    slug = _unique_slug()
    async with realdb.client(key="a", role="admin") as c:
        resp = await c.post(
            "/api/partner/children/provision",
            json={"name": "Race Co", "slug": slug, "admin_email": f"a@{slug}.test"},
        )
    assert resp.status_code == 409, resp.text
    assert resp.json()["detail"]["code"] == "partner_child_limit_reached"
    assert await _cap_state(realdb) == (1, 1)


# ---------------------------------------------------------------------------
# Decisions §679: the first provision asks for a second factor; provenance
# is recorded; the new workspace's admins are told who manages it.
# ---------------------------------------------------------------------------


def _step_up_spy(monkeypatch, *, refuse: bool) -> list[str]:
    from fastapi import HTTPException

    from app.api import partner as partner_api

    seen: list[str] = []

    async def _spy(caller, step_up, *, db, operation, host):
        seen.append(operation)
        if refuse:
            raise HTTPException(status_code=403, detail={"code": "sensitive_step_up_required"})
        return "totp"

    monkeypatch.setattr(partner_api, "require_sensitive_step_up", _spy)
    return seen


@pytest.mark.asyncio
async def test_the_first_provision_needs_a_second_factor(realdb, monkeypatch):
    from app.api import partner as partner_api

    async def _never(**kwargs):  # pragma: no cover - reaching it is the failure
        raise AssertionError("provisioned without a second factor")

    monkeypatch.setattr(partner_api, "provision_tenant", _never)
    seen = _step_up_spy(monkeypatch, refuse=True)
    slug = _unique_slug()
    async with realdb.client(key="a", role="admin") as c:
        resp = await c.post(
            "/api/partner/children/provision",
            json={"name": "First Co", "slug": slug, "admin_email": f"a@{slug}.test"},
        )
    assert resp.status_code == 403
    assert seen == ["partner_child_provision"]
    assert await _cap_state(realdb) == (None, 0)


@pytest.mark.asyncio
async def test_a_refused_name_is_refused_before_the_second_factor(realdb, monkeypatch):
    """A name the workspace-name rule refuses answers its coded 422 before
    the step-up is asked for, so it never spends the proof (decisions §809)."""
    seen = _step_up_spy(monkeypatch, refuse=False)
    slug = _unique_slug()
    async with realdb.client(key="a", role="admin") as c:
        resp = await c.post(
            "/api/partner/children/provision",
            json={"name": "Bad\u202eCo", "slug": slug, "admin_email": f"a@{slug}.test"},
        )
    assert resp.status_code == 422, resp.text
    assert resp.json()["detail"]["code"] == "workspace_name_invalid"
    assert seen == []
    assert await _cap_state(realdb) == (None, 0)


@pytest.mark.asyncio
async def test_later_provisions_ask_for_nothing(realdb, monkeypatch):
    from tests.partner_capability_helpers import set_child_cap

    capture_outbox(monkeypatch)
    seen = _step_up_spy(monkeypatch, refuse=True)
    await set_child_cap(realdb, "a", provisioned=1)
    slug = _unique_slug()
    try:
        async with realdb.client(key="a", role="admin") as c:
            resp = await c.post(
                "/api/partner/children/provision",
                json={"name": "Second Co", "slug": slug, "admin_email": f"a@{slug}.test"},
            )
        assert resp.status_code == 201, resp.text
        assert seen == []
    finally:
        await _drop_provisioned(realdb, slug)


@pytest.mark.asyncio
async def test_a_provisioned_child_records_its_creator_and_is_told(realdb, monkeypatch):
    from app.models.notification import EVENT_PARTNER_LINKED, Notification

    capture_outbox(monkeypatch)
    seen = _step_up_spy(monkeypatch, refuse=False)
    slug = _unique_slug()
    try:
        async with realdb.client(key="a", role="admin") as c:
            resp = await c.post(
                "/api/partner/children/provision",
                json={"name": "Told Co", "slug": slug, "admin_email": f"a@{slug}.test"},
            )
            assert resp.status_code == 201, resp.text
            # Detached, it keeps its provenance.
            assert (await c.delete(f"/api/partner/children/{resp.json()['id']}")).status_code == 200
        assert seen == ["partner_child_provision"]
        async with realdb.control_sessionmaker()() as s:
            child = (
                await s.execute(select(Organization).where(Organization.slug == slug))
            ).scalar_one()
            partner_name = (
                await s.execute(
                    select(Organization.name).where(Organization.id == realdb.info("a").org_id)
                )
            ).scalar_one()
        assert child.provisioned_by_org_id == realdb.info("a").org_id
        assert child.parent_org_id is None

        a_rows = await _audit_rows(realdb, "a", "partner.child_provisioned")
        assert a_rows[-1].details["step_up"] == "totp"

        engine = create_async_engine(_make_tenant_url(f"{settings.tenant_db_prefix}{slug}"))
        try:
            async with async_sessionmaker(engine, expire_on_commit=False)() as s:
                notices = (
                    (
                        await s.execute(
                            select(Notification).where(
                                Notification.event_type == EVENT_PARTNER_LINKED
                            )
                        )
                    )
                    .scalars()
                    .all()
                )
            assert len(notices) == 1
            assert partner_name in notices[0].title
        finally:
            await engine.dispose()
    finally:
        await _drop_provisioned(realdb, slug)


@pytest.mark.asyncio
async def test_a_staffer_erased_mid_provisioning_is_told_to_sign_in_and_nothing_is_created(
    realdb, monkeypatch
):
    """For a client whose address already has an account, the provisioning
    staffer becomes the child's interim owner (decisions §703). Their own
    account erased after the request was authenticated and before the
    membership is written: ``provision_tenant`` refuses it under the account
    lock (``AccountUnavailable``, decisions §737), the route answers 401, and
    no workspace, database or membership is left behind."""
    from sqlalchemy import update

    from app.api import partner as partner_api
    from app.models.membership import Membership

    staffer = realdb.info("a").users["admin"]
    async with realdb.control_sessionmaker()() as s:
        before = (await s.get(User, staffer)).email
    real_provision = partner_api.provision_tenant
    seen: list[uuid.UUID | None] = []

    async def erased_first(**kwargs):
        seen.append(kwargs.get("existing_user_id"))
        # The staffer's account is erased in another request, now.
        async with realdb.control_sessionmaker()() as s:
            await s.execute(
                update(User)
                .where(User.id == staffer)
                .values(
                    email=f"erased+{staffer}@redacted.invalid",
                    is_active=False,
                    erased_at=datetime.now(UTC),
                )
            )
            await s.commit()
        return await real_provision(**kwargs)

    monkeypatch.setattr(partner_api, "provision_tenant", erased_first)
    slug = _unique_slug()
    try:
        async with realdb.client(key="a", role="admin") as c:
            resp = await c.post(
                "/api/partner/children/provision",
                json={
                    "name": "Client Co",
                    "slug": slug,
                    "owner_email": realdb.email("b", "admin"),
                    "owner_name": "Client Owner",
                },
            )
        assert seen == [staffer], "the interim-owner path was not taken"
        assert resp.status_code == 401, resp.text
        assert await _parent_of(realdb, slug) is None
        async with realdb.control_sessionmaker()() as s:
            assert (
                await s.execute(select(Organization).where(Organization.slug == slug))
            ).scalar_one_or_none() is None
            assert (
                await s.execute(
                    select(Membership.organization_id).where(Membership.user_id == staffer)
                )
            ).scalars().all() == [realdb.info("a").org_id]
        conn = await asyncpg.connect(**_parse_maintenance_dsn())
        try:
            assert (
                await conn.fetchval(
                    "SELECT 1 FROM pg_database WHERE datname = $1",
                    f"{settings.tenant_db_prefix}{slug}",
                )
                is None
            )
        finally:
            await conn.close()
        assert await _cap_state(realdb) == (None, 0)
    finally:
        async with realdb.control_sessionmaker()() as s:
            await s.execute(
                update(User)
                .where(User.id == staffer)
                .values(email=before, is_active=True, erased_at=None)
            )
            await s.commit()
        await _drop_provisioned(realdb, slug)
